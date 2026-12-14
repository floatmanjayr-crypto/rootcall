"""Tell the customer about a call RootCaller screened.

Sent once per call (Call.owner_notified_at), after Retell finishes its summary:
  - a text message to the customer's cell (unless they turned texts off), and
  - an email to their account address (unless they turned email off).
Calls that were connected to the customer's phone are not announced, because the phone already rang.
"""
import html
import logging
import os
import re
from datetime import datetime, timedelta

import requests

from app.config import settings
from app.services import push
from app.services.email_service import EmailService, email_configured

log = logging.getLogger(__name__)

DAILY_SMS_LIMIT = 25
SCAM_WORDS = (
    "gift card", "wire transfer", "bitcoin", "crypto", "social security", "irs", "arrest", "warrant",
    "verification code", "remote access", "bank", "credit card", "suspicious activity", "your account",
    "refund", "prize", "lottery", "tech support", "virus", "medicare", "urgent", "payment",
)
UNCLEAR_WORDS = (
    "refused", "would not", "wouldn't", "declined", "hung up", "no reason", "did not provide",
    "didn't provide", "not provide", "unclear", "anonymous", "silent", "no response",
)

ROUTINE, UNCLEAR, SCAM = "routine", "unclear", "scam"
LABELS = {ROUTINE: "Looks routine", UNCLEAR: "Unclear. Check before calling back", SCAM: "Possible scam"}


def risk_hint(summary: str | None, transcript: str | None = None) -> str:
    """A rough hint from what was said. It is not a verdict and never proves a caller is safe."""
    text = f"{summary or ''} {transcript or ''}".lower()
    if any(word in text for word in SCAM_WORDS):
        return SCAM
    if not (summary or "").strip() or any(word in text for word in UNCLEAR_WORDS):
        return UNCLEAR
    return ROUTINE


def should_alert(call, config) -> bool:
    if call.owner_notified_at or call.direction == "outbound" or not config:
        return False
    if call.is_trusted or call.status in {"transferred", "human-connected", "takeover-pending"}:
        return False
    return True


def build_message(from_number: str, summary: str, risk: str, app_url: str, hide_details: bool) -> dict:
    link = f"{app_url.rstrip('/')}/static/client-portal.html"
    if hide_details:
        sms = f"RootCaller screened a call. Open it to see who called and why: {link} Reply STOP to opt out."
    else:
        brief = re.sub(r"\s+", " ", summary or "").strip()
        brief = (brief[:110] + "...") if len(brief) > 110 else brief
        sms = f"RootCaller: call from {from_number or 'unknown'}. {LABELS[risk]}. {brief} {link} Reply STOP to opt out.".strip()
    safe = lambda v: html.escape(v or "")
    number = safe(from_number) or "Unknown number"
    tel = re.sub(r"[^\d+]", "", from_number or "")
    call_back = (f'<p><a href="tel:{html.escape(tel)}">Call {number}</a></p>' if tel else "")
    body = (
        f"<p><strong>{html.escape(LABELS[risk])}</strong></p>"
        f"<p>Caller number: {number}</p>"
        f"<p>What the assistant heard: {safe(summary) or 'No summary was available.'}</p>"
        f"{call_back}"
        f'<p><a href="{html.escape(link)}">Open your call history</a></p>'
        "<p style=\"color:#555\">This label is a hint from what the caller said. It does not prove the caller "
        "is safe or unsafe. Caller ID can be faked, so if someone claims to be a bank or an agency, "
        "call them back using the number on your card or their official website.</p>"
    )
    if hide_details:
        push_body = "Open RootCaller to see who called and why."
    else:
        push_body = f"{from_number or 'Unknown number'}: {LABELS[risk]}"
        if summary:
            push_body += ". " + re.sub(r"\s+", " ", summary).strip()[:140]
    return {"sms": sms, "subject": "RootCaller screened a call", "html": body,
            "push": {"title": "RootCaller screened a call", "body": push_body,
                     "url": "/static/client-portal.html", "tag": ""}}


def _sms_from(shield_number: str = "") -> str:
    """The one registered number alerts are sent from. Shield numbers are not registered for texting,
    so there is no fallback to them: without ALERT_SMS_FROM no text is sent."""
    return os.getenv("ALERT_SMS_FROM", "").strip()


def send_sms(to_number: str, text: str, from_number: str) -> bool:
    if not settings.TELNYX_API_KEY or not to_number or not from_number:
        return False
    payload = {"from": from_number, "to": to_number, "text": text}
    profile = getattr(settings, "TELNYX_MESSAGING_PROFILE_ID", "") or ""
    if profile:
        payload["messaging_profile_id"] = profile
    try:
        r = requests.post("https://api.telnyx.com/v2/messages", json=payload, timeout=10,
                          headers={"Authorization": f"Bearer {settings.TELNYX_API_KEY}"})
        if r.status_code not in (200, 201, 202):
            log.warning("Call alert SMS was not accepted by Telnyx (status %s)", r.status_code)
        return r.status_code in (200, 201, 202)
    except requests.RequestException:
        log.exception("Call alert SMS failed")
        return False


def deliver(plan: dict) -> None:
    """Background task. Takes plain values only, so it never touches a closed database session."""
    msg = build_message(plan["from_number"], plan["summary"], plan["risk"], plan["app_url"], plan["hide_details"])
    if plan.get("sms_to"):
        send_sms(plan["sms_to"], msg["sms"], plan["sms_from"])
    if plan.get("push_user_id"):
        try:
            push.deliver_to_user(plan["push_user_id"], msg["push"])
        except Exception:
            log.exception("Call alert push failed")
    if plan.get("email_to") and email_configured():
        try:
            EmailService.send_email(plan["email_to"], msg["subject"], msg["html"])
        except Exception:
            log.exception("Call alert email failed")


def plan_alerts(db, call, config, user, phone) -> dict | None:
    """Decide what to send and mark the call as announced. Returns plain values for deliver(), or None."""
    from app.models.call import Call
    from app.services.trusted_routing import normalize_caller

    if not should_alert(call, config):
        return None
    risk = risk_hint(call.summary, call.transcription)
    if risk == SCAM and config.alert_on_spam is False:
        return None
    # Claim the call first so a repeated webhook cannot send a second alert.
    claimed = db.query(Call).filter(Call.id == call.id, Call.owner_notified_at.is_(None)).update(
        {"owner_notified_at": datetime.utcnow()}, synchronize_session=False)
    db.commit()
    if not claimed:
        return None
    sms_to = normalize_caller(config.client_cell or "") if config.sms_alerts_enabled else None
    if sms_to and not _sms_from():
        log.warning("Text alert skipped: ALERT_SMS_FROM is not set")
        sms_to = None
    if sms_to:
        today = db.query(Call).filter(
            Call.phone_number_id == call.phone_number_id,
            Call.owner_notified_at >= datetime.utcnow() - timedelta(days=1)).count()
        if today > DAILY_SMS_LIMIT:
            sms_to = None
    return {
        "from_number": call.from_number or "", "summary": call.summary or "", "risk": risk,
        "app_url": settings.APP_BASE_URL or "", "hide_details": config.sms_hide_details is not False,
        "sms_to": sms_to, "sms_from": _sms_from(phone.phone_number if phone else ""),
        "push_user_id": (user.id if user and config.push_alerts_enabled is not False else None),
        "email_to": (user.email if user and config.email_alerts_enabled is not False else None),
    }
