import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from app.services import email_service
from app.services.email_service import EmailService, email_configured


class EmailServiceTest(unittest.TestCase):
    def settings(self, **values):
        base = {"RESEND_API_KEY": "", "SENDGRID_API_KEY": "", "SENDER_EMAIL": "no-reply@rootcaller.com"}
        base.update(values)
        for name, value in base.items():
            patcher = patch.object(email_service.settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_resend_is_used_when_its_key_is_set(self):
        self.settings(RESEND_API_KEY="re_test_key", SENDGRID_API_KEY="sg-ignored")
        with patch.object(email_service.requests, "post", return_value=Mock(status_code=200)) as post:
            result = EmailService.send_email("person@example.com", "Hello", "<p>Hi</p>")
        self.assertEqual(result, {"status": 200})
        self.assertEqual(post.call_args.args[0], "https://api.resend.com/emails")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer re_test_key")
        self.assertEqual(post.call_args.kwargs["json"], {
            "from": "RootCaller <no-reply@rootcaller.com>", "to": ["person@example.com"],
            "subject": "Hello", "html": "<p>Hi</p>", "reply_to": "support@rootcaller.com"})
        self.assertEqual(post.call_args.kwargs["timeout"], 15)

    def test_a_sender_that_already_has_a_display_name_is_kept(self):
        self.settings(RESEND_API_KEY="re_test_key", SENDER_EMAIL="Support Team <hi@rootcaller.com>")
        with patch.object(email_service.requests, "post", return_value=Mock(status_code=200)) as post:
            EmailService.send_email("p@example.com", "s", "b")
        self.assertEqual(post.call_args.kwargs["json"]["from"], "Support Team <hi@rootcaller.com>")

    def test_provider_rejections_are_returned_not_raised(self):
        self.settings(RESEND_API_KEY="re_test_key")
        with patch.object(email_service.requests, "post", return_value=Mock(status_code=403)):
            self.assertEqual(EmailService.send_email("p@example.com", "s", "b"), {"status": 403})

    def test_sendgrid_still_works_when_it_is_the_only_provider(self):
        self.settings(SENDGRID_API_KEY="sg_test_key")
        client = Mock()
        client.send.return_value = Mock(status_code=202)
        with patch("sendgrid.SendGridAPIClient", return_value=client) as factory:
            result = EmailService.send_email("p@example.com", "s", "<b>x</b>")
        factory.assert_called_once_with("sg_test_key")
        self.assertEqual(result, {"status": 202})

    def test_configuration_needs_a_key_and_a_sender(self):
        self.settings()
        self.assertFalse(email_configured())
        self.settings(RESEND_API_KEY="re_test_key")
        self.assertTrue(email_configured())
        self.settings(RESEND_API_KEY="re_test_key", SENDER_EMAIL="")
        self.assertFalse(email_configured())
        self.settings(SENDGRID_API_KEY="sg_test_key")
        self.assertTrue(email_configured())
        self.settings(SENDGRID_API_KEY="sg_test_key", SENDER_EMAIL="")
        self.assertFalse(email_configured())

    def test_bulk_send_reports_each_recipient(self):
        self.settings(RESEND_API_KEY="re_test_key")
        with patch.object(email_service.requests, "post", return_value=Mock(status_code=200)):
            result = EmailService.send_bulk_emails(["a@example.com", "b@example.com"], "s", "b")
        self.assertEqual(result, {"sent": [{"email": "a@example.com", "status": 200},
                                           {"email": "b@example.com", "status": 200}]})


if __name__ == "__main__":
    unittest.main()
