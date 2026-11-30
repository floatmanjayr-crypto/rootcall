import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.deps import get_current_active_user
from app.database import Base, get_db
from app.models import CallbackRequest, Call, PhoneNumber, User
from app.routers import forwarding
from app.services import forwarding_guide as guide
from app.services import rate_limit


class GuideTest(unittest.TestCase):
    def codes(self, carrier, mode, key="codes"):
        return [c["code"] for c in guide.instructions(carrier, mode, "+14075550123")[key]]

    def test_codes_match_each_carriers_own_instructions(self):
        self.assertEqual(self.codes("verizon", "all"), ["*724075550123"])
        self.assertEqual(self.codes("verizon", "unanswered"), ["*714075550123"])
        self.assertEqual(self.codes("verizon", "all", "turn_off"), ["*73"])
        self.assertEqual(self.codes("att", "all"), ["*21*4075550123#"])
        self.assertEqual(self.codes("att", "all", "turn_off"), ["#21#"])
        self.assertEqual(self.codes("tmobile", "all"), ["**21*14075550123#"])
        self.assertEqual(self.codes("tmobile", "all", "turn_off"), ["##21#"])
        self.assertEqual(self.codes("tmobile", "unanswered"),
                         ["**61*14075550123#", "**67*14075550123#", "**62*14075550123#"])
        self.assertEqual(self.codes("tmobile", "unanswered", "turn_off"), ["##61#", "##67#", "##62#"])

    def test_dial_links_keep_star_and_pound(self):
        link = guide.instructions("att", "all", "+14075550123")["codes"][0]["dial_uri"]
        self.assertEqual(link, "tel:%2A21%2A4075550123%23")

    def test_menu_only_options_give_steps_with_the_shield_number(self):
        for carrier, mode in (("att", "unanswered"), ("other", "unanswered"), ("other", "all")):
            result = guide.instructions(carrier, mode, "+14075550123")
            self.assertEqual(result["codes"], [])
            self.assertTrue(any("(407) 555-0123" in step for step in result["steps"]), (carrier, mode))
            self.assertFalse(any("{" in step for step in result["steps"]))

    def test_every_option_names_a_source_or_is_generic_and_says_when_reviewed(self):
        for carrier in guide.CARRIERS:
            for mode in guide.MODES:
                result = guide.instructions(carrier, mode, "+14075550123")
                self.assertTrue(result["summary"] and result["reviewed"])
                if carrier != "other":
                    self.assertTrue(result["source"].startswith("https://"))

    def test_bad_input(self):
        with self.assertRaises(KeyError):
            guide.instructions("sprint", "all", "+14075550123")
        with self.assertRaises(KeyError):
            guide.instructions("att", "sometimes", "+14075550123")
        with self.assertRaises(ValueError):
            guide.instructions("att", "all", "+442071838750")


class RoutesTest(unittest.TestCase):
    def setUp(self):
        rate_limit.limiter.reset()
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()
        self.user = User(id=1, email="owner@example.com", hashed_password="x", is_active=True)
        self.db.add(self.user)
        self.db.add(PhoneNumber(id=5, user_id=1, phone_number="+14075550123", is_active=True))
        self.db.commit()
        app = FastAPI()
        app.include_router(forwarding.router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_active_user] = lambda: self.user
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        for name, value in {"RESEND_API_KEY": "re_test", "SENDER_EMAIL": "no-reply@rootcaller.com",
                            "SUPPORT_EMAIL": "support@rootcaller.com"}.items():
            patcher = patch.object(forwarding.settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        sent = patch.object(forwarding.EmailService, "send_email", return_value={"status": 200})
        self.sent = sent.start()
        self.addCleanup(sent.stop)

    def body(self, **over):
        today = datetime.now(ZoneInfo("America/New_York")).date()
        data = {"phone": "(407) 555-0100", "preferred_date": (today + timedelta(days=1)).isoformat(),
                "time_window": "afternoon", "timezone": "America/New_York", "topic": "forwarding", "notes": "Verizon, not sure which code"}
        data.update(over)
        return data

    def test_instructions_use_the_customers_own_shield_number(self):
        body = self.client.get("/api/rootcall/forwarding/instructions?carrier=verizon&mode=all").json()
        self.assertEqual(body["codes"][0]["code"], "*724075550123")
        self.assertEqual(self.client.get("/api/rootcall/forwarding/instructions?carrier=nope").status_code, 422)

    def test_instructions_need_a_number_first(self):
        self.db.query(PhoneNumber).delete()
        self.db.commit()
        self.assertEqual(self.client.get("/api/rootcall/forwarding/instructions?carrier=att&mode=all").status_code, 409)

    def test_check_sees_a_call_made_after_the_test_started(self):
        start = self.client.get("/api/rootcall/forwarding/check").json()
        self.assertFalse(start["received"])
        self.assertFalse(self.client.get("/api/rootcall/forwarding/check", params={"since": start["now"]}).json()["received"])
        self.db.add(Call(user_id=1, phone_number_id=5, call_control_id="c1", telnyx_call_id="t1", direction="inbound",
                         from_number="+13055559876", to_number="+14075550123", status="completed",
                         started_at=datetime.utcnow() + timedelta(seconds=2), screening_action="screened"))
        self.db.commit()
        result = self.client.get("/api/rootcall/forwarding/check", params={"since": start["now"]}).json()
        self.assertTrue(result["received"])
        self.assertEqual(result["call"]["from_last4"], "9876")
        self.assertNotIn("3055559876", str(result))

    def test_check_ignores_calls_from_before_the_test(self):
        self.db.add(Call(user_id=1, phone_number_id=5, call_control_id="c0", telnyx_call_id="t0", direction="inbound",
                         from_number="+13055550000", to_number="+14075550123", status="completed",
                         started_at=datetime.utcnow() - timedelta(hours=2)))
        self.db.commit()
        now = self.client.get("/api/rootcall/forwarding/check").json()["now"]
        self.assertFalse(self.client.get("/api/rootcall/forwarding/check", params={"since": now}).json()["received"])
        self.assertEqual(self.client.get("/api/rootcall/forwarding/check", params={"since": "garbage"}).status_code, 422)

    def test_callback_is_saved_and_both_emails_go_out(self):
        response = self.client.post("/api/rootcall/callback-request", json=self.body())
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["phone"], "+14075550100")
        self.assertEqual(self.db.query(CallbackRequest).count(), 1)
        recipients = [call.args[0] for call in self.sent.call_args_list]
        self.assertEqual(recipients, ["support@rootcaller.com", "owner@example.com"])
        self.assertIn("Verizon, not sure", self.sent.call_args_list[0].args[2])
        self.assertEqual(self.sent.call_args_list[0].kwargs["reply_to"], "owner@example.com")

    def test_callback_validation(self):
        past = (datetime.now() - timedelta(days=2)).date().isoformat()
        far = (datetime.now() + timedelta(days=90)).date().isoformat()
        for bad in ({"phone": "12345"}, {"time_window": "midnight"}, {"timezone": "Mars/Base"},
                    {"preferred_date": past}, {"preferred_date": far}, {"notes": "x" * 1001}):
            with self.subTest(bad=bad):
                self.assertIn(self.client.post("/api/rootcall/callback-request", json=self.body(**bad)).status_code, (409, 422))
        self.assertEqual(self.db.query(CallbackRequest).count(), 0)

    def test_notes_cannot_inject_html_into_the_email(self):
        self.client.post("/api/rootcall/callback-request", json=self.body(notes="<script>alert(1)</script>"))
        self.assertNotIn("<script>", self.sent.call_args_list[0].args[2])

    def test_customer_cannot_hold_more_than_three_open_callbacks(self):
        codes = [self.client.post("/api/rootcall/callback-request", json=self.body()).status_code for _ in range(4)]
        self.assertEqual(codes, [201, 201, 201, 409])

    def test_list_and_cancel(self):
        created = self.client.post("/api/rootcall/callback-request", json=self.body()).json()
        self.assertEqual(len(self.client.get("/api/rootcall/callback-request").json()["requests"]), 1)
        self.assertEqual(self.client.delete(f"/api/rootcall/callback-request/{created['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/rootcall/callback-request").json()["requests"], [])
        self.assertEqual(self.client.delete(f"/api/rootcall/callback-request/{created['id']}").status_code, 404)
        self.assertTrue(any("CANCELLED" in call.args[1] for call in self.sent.call_args_list))

    def test_another_customers_callback_cannot_be_cancelled(self):
        other = CallbackRequest(user_id=99, phone="+14075550111", preferred_date=datetime.now().date(), time_window="morning", timezone="UTC", topic="other")
        self.db.add(other)
        self.db.commit()
        self.assertEqual(self.client.delete(f"/api/rootcall/callback-request/{other.id}").status_code, 404)

    def test_email_problems_do_not_lose_the_request(self):
        self.sent.side_effect = OSError("provider down")
        response = self.client.post("/api/rootcall/callback-request", json=self.body())
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.db.query(CallbackRequest).count(), 1)


if __name__ == "__main__":
    unittest.main()
