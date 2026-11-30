import os
import unittest
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import support
from app.services import rate_limit


class SupportFormTest(unittest.TestCase):
    def setUp(self):
        rate_limit.limiter.reset()
        for name, value in {"RESEND_API_KEY": "re_test", "SENDER_EMAIL": "no-reply@rootcaller.com",
                            "SUPPORT_EMAIL": "support@rootcaller.com"}.items():
            patcher = patch.object(support.settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        sent = patch.object(support.EmailService, "send_email", return_value={"status": 200})
        self.sent = sent.start()
        self.addCleanup(sent.stop)
        app = FastAPI()
        app.include_router(support.router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def post(self, **over):
        body = {"name": "Pat", "email": "pat@example.com", "topic": "billing",
                "message": "I was charged twice this month."}
        body.update(over)
        return self.client.post("/api/support", json=body, headers={"X-Forwarded-For": over.pop("_ip", "198.51.100.7")})

    def test_message_goes_to_support_with_the_customer_as_reply_to(self):
        response = self.post()
        self.assertEqual(response.status_code, 202)
        args, kwargs = self.sent.call_args
        self.assertEqual(args[0], "support@rootcaller.com")
        self.assertEqual(kwargs["reply_to"], "pat@example.com")
        self.assertIn("Billing", args[1])
        self.assertIn("I was charged twice", args[2])

    def test_customer_text_cannot_inject_html_or_headers(self):
        self.post(name="Pat\r\nBcc: x@evil.test", message="<script>alert(1)</script> please help me")
        args, _ = self.sent.call_args
        self.assertNotIn("\n", args[1])
        self.assertNotIn("<script>", args[2])
        self.assertIn("&lt;script&gt;", args[2])

    def test_bots_that_fill_the_hidden_field_are_ignored_quietly(self):
        response = self.post(website="http://spam.test")
        self.assertEqual(response.status_code, 202)
        self.sent.assert_not_called()

    def test_bad_input_is_rejected(self):
        self.assertEqual(self.post(email="not-an-email").status_code, 422)
        self.assertEqual(self.post(message="short").status_code, 422)
        self.assertEqual(self.post(message="x" * 4001).status_code, 422)
        self.sent.assert_not_called()

    def test_unknown_topic_falls_back_to_other(self):
        self.post(topic="hax")
        self.assertIn("Something else", self.sent.call_args.args[1])

    def test_flooding_is_limited_per_address_and_per_email(self):
        codes = [self.post(email=f"p{n}@example.com").status_code for n in range(6)]
        self.assertEqual(codes, [202] * 5 + [429])
        rate_limit.limiter.reset()
        codes = [self.client.post("/api/support", json={"email": "same@example.com", "message": "hello there friend"},
                                  headers={"X-Forwarded-For": f"203.0.113.{n}"}).status_code for n in range(4)]
        self.assertEqual(codes, [202, 202, 202, 429])

    def test_delivery_problems_tell_the_customer_to_use_email(self):
        self.sent.return_value = {"status": 500}
        response = self.post()
        self.assertEqual(response.status_code, 502)
        self.assertIn("support@rootcaller.com", response.json()["detail"])
        self.sent.side_effect = OSError("secret provider detail")
        response = self.post(email="other@example.com")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("secret", response.text)

    def test_unconfigured_email_is_reported_without_crashing(self):
        with patch.object(support.settings, "RESEND_API_KEY", ""), patch.object(support.settings, "SENDGRID_API_KEY", ""):
            response = self.post()
        self.assertEqual(response.status_code, 503)
        self.sent.assert_not_called()


if __name__ == "__main__":
    unittest.main()
