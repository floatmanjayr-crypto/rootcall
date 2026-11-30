"""Contact form: delivers a customer's message to the support inbox."""
import html
import logging
import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field

from app.config import settings
from app.services import rate_limit
from app.services.email_service import EmailService, email_configured

router = APIRouter()
logger = logging.getLogger(__name__)

TOPICS = {
    "account": "Account or sign-in",
    "billing": "Billing",
    "setup": "Phone number or setup",
    "calls": "A call or scam screening",
    "other": "Something else",
}


class SupportRequest(BaseModel):
    name: str = Field(default="", max_length=120)
    email: EmailStr
    topic: str = "other"
    message: str = Field(min_length=10, max_length=4000)
    website: str = ""  # hidden field; people leave it empty, bots fill it in


def _one_line(value: str, limit: int) -> str:
    return re.sub(r"[\r\n\t]+", " ", value).strip()[:limit]


@router.post("/api/support", status_code=202)
async def contact_support(data: SupportRequest, request: Request):
    ip = rate_limit.client_ip(request)
    rate_limit.enforce("support-ip", ip, 5, 3600)
    rate_limit.enforce("support-email", str(data.email).lower(), 3, 3600)
    if data.website.strip():
        return {"message": "Thanks. We received your message."}
    if not email_configured() or not settings.SUPPORT_EMAIL:
        raise HTTPException(status_code=503, detail=f"Messages can't be sent right now. Please email {settings.SUPPORT_EMAIL or 'support@rootcaller.com'}.")

    topic = TOPICS.get(data.topic, TOPICS["other"])
    name = _one_line(data.name, 120)
    sender = str(data.email)
    body = (
        f"<p><strong>From:</strong> {html.escape(name or 'Not given')} &lt;{html.escape(sender)}&gt;</p>"
        f"<p><strong>Topic:</strong> {html.escape(topic)}</p>"
        f"<p><strong>Message:</strong></p>"
        f"<p style=\"white-space:pre-wrap\">{html.escape(data.message.strip())}</p>"
        f"<hr><p style=\"color:#666;font-size:12px\">Sent from the RootCaller contact form. Sender address {html.escape(ip)}. Reply to this email to answer the customer.</p>"
    )
    try:
        result = EmailService.send_email(
            settings.SUPPORT_EMAIL, f"[Support] {topic}: {_one_line(name or sender, 60)}", body, reply_to=sender,
        )
    except Exception:
        logger.error("Support message could not be delivered; check the email provider.")
        result = {}
    if result.get("status") not in (200, 202):
        raise HTTPException(status_code=502, detail=f"We couldn't send your message. Please email {settings.SUPPORT_EMAIL} directly.")
    return {"message": "Thanks. We received your message and will reply by email."}
