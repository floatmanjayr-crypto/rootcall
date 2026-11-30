import os
import unittest
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import User
from app.routers import auth
from app.services import rate_limit


def request_with(forwarded=None, host="10.0.0.1"):
    class Req:
        headers = {"x-forwarded-for": forwarded} if forwarded else {}
        client = type("C", (), {"host": host})()
    return Req()


class SlidingWindowTest(unittest.TestCase):
    def setUp(self):
        rate_limit.limiter.reset()

    def test_blocks_after_the_limit_and_reports_a_wait(self):
        for _ in range(3):
            rate_limit.enforce("t", "a", 3, 60)
        with self.assertRaises(rate_limit.HTTPException) as caught:
            rate_limit.enforce("t", "a", 3, 60)
        self.assertEqual(caught.exception.status_code, 429)
        self.assertGreaterEqual(int(caught.exception.headers["Retry-After"]), 1)
        rate_limit.enforce("t", "someone-else", 3, 60)

    def test_window_expires(self):
        with patch.object(rate_limit.time, "monotonic", return_value=1000.0):
            for _ in range(2):
                rate_limit.enforce("t", "a", 2, 60)
            with self.assertRaises(rate_limit.HTTPException):
                rate_limit.enforce("t", "a", 2, 60)
        with patch.object(rate_limit.time, "monotonic", return_value=1061.0):
            rate_limit.enforce("t", "a", 2, 60)

    def test_can_be_switched_off(self):
        with patch.dict(os.environ, {"RATE_LIMIT_ENABLED": "false"}):
            for _ in range(50):
                rate_limit.enforce("t", "a", 1, 60)

    def test_memory_stays_bounded(self):
        with patch.object(rate_limit, "MAX_TRACKED_KEYS", 50):
            for n in range(500):
                rate_limit.enforce("t", f"k{n}", 5, 60)
        self.assertLessEqual(len(rate_limit.limiter._hits), 50)

    def test_client_ip_uses_the_address_the_proxy_appended(self):
        spoofed = request_with("6.6.6.6, 203.0.113.9")
        self.assertEqual(rate_limit.client_ip(spoofed), "203.0.113.9")
        self.assertEqual(rate_limit.client_ip(request_with(None, "10.0.0.7")), "10.0.0.7")
        with patch.dict(os.environ, {"TRUSTED_PROXY_HOPS": "2"}):
            self.assertEqual(rate_limit.client_ip(request_with("1.1.1.1, 2.2.2.2, 3.3.3.3")), "2.2.2.2")

    def test_by_ip_dependency(self):
        app = FastAPI()

        @app.get("/x", dependencies=[Depends(rate_limit.by_ip("x", 2, 60))])
        def x():
            return {}
        client = TestClient(app)
        self.assertEqual([client.get("/x").status_code for _ in range(3)], [200, 200, 429])


class AuthLimitsTest(unittest.TestCase):
    def setUp(self):
        rate_limit.limiter.reset()
        for name, value in {"JWT_SECRET_KEY": "test-only-rate-limit-signing-key-0123456789",
                            "APP_BASE_URL": "https://rootcall.example",
                            "RESEND_API_KEY": "re_test", "SENDER_EMAIL": "no-reply@rootcall.example"}.items():
            patcher = patch.object(auth.settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        email = patch.object(auth.EmailService, "send_email", return_value={"status": 200})
        self.email = email.start()
        self.addCleanup(email.stop)
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()
        self.db.add(User(id=1, email="owner@example.com", hashed_password=auth.get_password_hash("right-password")))
        self.db.commit()
        app = FastAPI()
        app.include_router(auth.router)
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def login(self, password, email="owner@example.com", ip="198.51.100.1"):
        return self.client.post("/api/auth/login", data={"username": email, "password": password},
                                headers={"X-Forwarded-For": ip})

    def test_repeated_wrong_passwords_are_blocked_but_the_owner_elsewhere_is_not(self):
        codes = [self.login("wrong").status_code for _ in range(6)]
        self.assertEqual(codes, [401] * 5 + [429])
        self.assertEqual(self.login("right-password").status_code, 429)
        self.assertEqual(self.login("right-password", ip="198.51.100.2").status_code, 200)

    def test_a_successful_login_clears_earlier_mistakes(self):
        for _ in range(4):
            self.login("wrong")
        self.assertEqual(self.login("right-password").status_code, 200)
        self.assertEqual([self.login("wrong").status_code for _ in range(5)], [401] * 5)

    def test_login_blocked_message_is_readable(self):
        for _ in range(5):
            self.login("wrong")
        body = self.login("wrong").json()
        self.assertIn("Too many attempts", body["detail"])

    def test_one_address_cannot_spray_many_accounts(self):
        codes = [self.login("x", email=f"user{n}@example.com").status_code for n in range(32)]
        self.assertEqual(codes[:30], [401] * 30)
        self.assertEqual(codes[30:], [429, 429])

    def test_signup_is_limited_per_address(self):
        def signup(n):
            return self.client.post("/api/auth/signup", headers={"X-Forwarded-For": "198.51.100.5"},
                                    json={"email": f"new{n}@example.com", "password": "a-long-password-1", "full_name": "N"})
        with patch.object(auth, "next_url", return_value="/x"):
            codes = [signup(n).status_code for n in range(6)]
        self.assertEqual(codes[-1], 429)
        self.assertNotIn(429, codes[:5])

    def test_forgot_password_limits_do_not_reveal_whether_an_account_exists(self):
        def ask(email, ip):
            return self.client.post("/api/auth/forgot-password", json={"email": email},
                                    headers={"X-Forwarded-For": ip})
        known = [ask("owner@example.com", f"203.0.113.{n}") for n in range(4)]
        unknown = [ask("nobody@example.com", f"203.0.113.{n + 50}") for n in range(4)]
        self.assertEqual([r.status_code for r in known], [202, 202, 202, 429])
        self.assertEqual([r.status_code for r in unknown], [202, 202, 202, 429])
        self.assertEqual(known[3].json(), unknown[3].json())
        self.assertEqual(self.email.call_count, 3)

    def test_forgot_password_is_limited_per_address_across_emails(self):
        codes = [self.client.post("/api/auth/forgot-password", json={"email": f"p{n}@example.com"},
                                  headers={"X-Forwarded-For": "203.0.113.200"}).status_code for n in range(6)]
        self.assertEqual(codes, [202] * 5 + [429])


if __name__ == "__main__":
    unittest.main()
