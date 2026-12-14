import os
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from app.services import legal_documents as legal

STATIC = Path(__file__).resolve().parents[1] / "static"


class SmsComplianceTest(unittest.TestCase):
    def test_privacy_policy_covers_text_alerts(self):
        text = legal.document_text("privacy")
        for phrase in ("Text Message (SMS) Alerts", "Reply STOP", "do not sell it", "marketing"):
            self.assertIn(phrase, text)

    def test_public_opt_in_page_shows_consent_and_stop(self):
        page = (STATIC / "sms-opt-in.html").read_text()
        for phrase in ("SMS Alerts", "Message and data rates may apply", "Reply STOP",
                       "legal.html?doc=privacy", "legal.html?doc=terms"):
            self.assertIn(phrase, page)
        self.assertNotIn("<script", page)

    def test_settings_shows_the_same_consent_wording(self):
        page = (STATIC / "client-portal.html").read_text()
        self.assertIn("Message and data rates may apply. Reply STOP to unsubscribe", page)


if __name__ == "__main__":
    unittest.main()
