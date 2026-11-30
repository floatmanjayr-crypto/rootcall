import logging

import requests

from app.config import settings

log = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"
SUPPORT_REPLY_TO = "support@rootcaller.com"


def email_configured() -> bool:
    """True when a provider key and a sender address are both set."""
    return bool((settings.RESEND_API_KEY or settings.SENDGRID_API_KEY) and settings.SENDER_EMAIL)


def _display_sender() -> str:
    sender = (settings.SENDER_EMAIL or "").strip()
    return sender if "<" in sender else f"RootCaller <{sender}>"


class EmailService:
    @staticmethod
    def _send_with_resend(to_email: str, subject: str, body: str, reply_to: str | None = None):
        response = requests.post(
            RESEND_URL,
            headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}", "Content-Type": "application/json"},
            json={"from": _display_sender(), "to": [to_email], "subject": subject, "html": body,
                  "reply_to": reply_to or SUPPORT_REPLY_TO},
            timeout=15,
        )
        return {"status": response.status_code}

    @staticmethod
    def _send_with_sendgrid(to_email: str, subject: str, body: str, reply_to: str | None = None):
        from sendgrid import SendGridAPIClient
        from sendgrid.helpers.mail import Mail

        message = Mail(from_email=settings.SENDER_EMAIL, to_emails=to_email, subject=subject, html_content=body)
        if reply_to:
            message.reply_to = reply_to
        response = SendGridAPIClient(settings.SENDGRID_API_KEY).send(message)
        return {"status": response.status_code}

    @staticmethod
    def send_email(to_email: str, subject: str, body: str, reply_to: str | None = None):
        if settings.RESEND_API_KEY:
            return EmailService._send_with_resend(to_email, subject, body, reply_to)
        return EmailService._send_with_sendgrid(to_email, subject, body, reply_to)

    @staticmethod
    def send_bulk_emails(recipients: list[str], subject: str, body: str):
        results = []
        for email in recipients:
            result = EmailService.send_email(email, subject, body)
            results.append({"email": email, "status": result["status"]})
        return {"sent": results}
