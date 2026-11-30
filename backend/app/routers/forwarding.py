"""Call forwarding help: carrier instructions, a test-call check, and callback requests."""
import logging
import re
from datetime import date, datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.core.deps import get_current_active_user
from app.database import get_db
from app.models.callback_request import CallbackRequest
from app.models.phone_number import PhoneNumber
from app.models.user import User
from app.services import forwarding_guide, rate_limit
from app.services.customer_activity import activity_query
from app.services.email_service import EmailService, email_configured

router = APIRouter(prefix="/api/rootcall", tags=["forwarding"])
log = logging.getLogger(__name__)

WINDOWS = {"morning": "9am to 12pm", "afternoon": "12pm to 5pm", "evening": "5pm to 8pm"}
TOPICS = {"forwarding": "Call forwarding setup", "setup": "Setting up my number", "billing": "Billing", "other": "Something else"}
MAX_OPEN = 3
MAX_DAYS_AHEAD = 30


def shield_number(db: Session, user: User) -> str:
    phone = db.query(PhoneNumber).filter(PhoneNumber.user_id == user.id, PhoneNumber.is_active.is_(True)).first()
    if not phone:
        raise HTTPException(status_code=409, detail="Choose your Shield number first.")
    return phone.phone_number


@router.get("/forwarding/instructions")
def forwarding_instructions(carrier: str, mode: str = "unanswered",
                            user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    if carrier not in forwarding_guide.CARRIERS or mode not in forwarding_guide.MODES:
        raise HTTPException(status_code=422, detail="Choose your carrier and how you want calls forwarded.")
    try:
        return forwarding_guide.instructions(carrier, mode, shield_number(db, user))
    except ValueError:
        raise HTTPException(status_code=409, detail="Your Shield number is not a US number we can give forwarding steps for. Request a callback and we'll help.")


@router.get("/forwarding/check")
def forwarding_check(since: str | None = Query(None, max_length=40),
                     user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    """Did a call reach this customer's Shield number after `since`? Call once without `since` to start a test."""
    now = datetime.utcnow()
    if not since:
        return {"now": now.isoformat(), "received": False, "call": None}
    try:
        started = datetime.fromisoformat(since).replace(tzinfo=None)
    except ValueError:
        raise HTTPException(status_code=422, detail="Start the test again.")
    for row in activity_query(db, user.id).limit(10).all():
        stamp = row.timestamp.replace(tzinfo=None) if row.timestamp else None
        if stamp and stamp >= started:
            digits = re.sub(r"\D", "", row.from_number or "")
            return {"now": now.isoformat(), "received": True,
                    "call": {"time": stamp.isoformat(), "from_last4": digits[-4:], "action": row.action}}
    return {"now": now.isoformat(), "received": False, "call": None}


def _phone(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 10:
        digits = "1" + digits
    if not re.fullmatch(r"1[2-9]\d{9}", digits):
        raise ValueError
    return "+" + digits


class CallbackBody(BaseModel):
    phone: str = Field(max_length=30)
    preferred_date: date
    time_window: str
    timezone: str = Field(max_length=64)
    topic: str = "forwarding"
    notes: str = Field(default="", max_length=1000)


def _describe(item: CallbackRequest) -> dict:
    return {"id": item.id, "phone": item.phone, "preferred_date": item.preferred_date.isoformat(),
            "time_window": item.time_window, "window_label": WINDOWS.get(item.time_window, item.time_window),
            "timezone": item.timezone, "topic": item.topic, "status": item.status}


def _send(to: str, subject: str, html: str, reply_to: str | None):
    try:
        result = EmailService.send_email(to, subject, html, reply_to=reply_to)
        if result.get("status") not in (200, 202):
            log.error("Callback email was not accepted by the provider.")
    except Exception:
        log.error("Callback email delivery failed; check the email provider.")


def _notify(info: dict, email: str, user_id: int, notes: str, cancelled: bool = False):
    """Runs after the response is sent, so it only uses plain values, never database objects."""
    if not email_configured():
        log.error("A callback request was saved but email is not configured.")
        return
    day = date.fromisoformat(info["preferred_date"])
    when = f"{day.strftime('%A %B %d')}, {WINDOWS[info['time_window']]} ({info['timezone']})"
    tag = "CANCELLED" if cancelled else "Callback"
    rows = (f"<p><strong>Customer:</strong> {escape(email)} (account {user_id})</p>"
            f"<p><strong>Call them at:</strong> {escape(info['phone'])}</p>"
            f"<p><strong>When:</strong> {escape(when)}</p>"
            f"<p><strong>About:</strong> {escape(TOPICS.get(info['topic'], 'Something else'))}</p>"
            f"<p><strong>Notes:</strong></p><p style=\"white-space:pre-wrap\">{escape(notes or 'None')}</p>")
    _send(settings.SUPPORT_EMAIL, f"[{tag}] {info['preferred_date']} {info['time_window']} - {email}", rows, email)
    if not cancelled:
        body = (f"<p>Hi,</p><p>We received your request. A RootCaller specialist will call you at <strong>{escape(info['phone'])}</strong> "
                f"on <strong>{escape(when)}</strong>.</p><p>Need a different time? Reply to this email and we'll move it. "
                f"We'll only ever call about your RootCaller setup and will never ask for card numbers or passwords.</p>")
        _send(email, "Your RootCaller callback", body, settings.SUPPORT_EMAIL)


@router.post("/callback-request", status_code=201)
def request_callback(body: CallbackBody, background_tasks: BackgroundTasks,
                     user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    rate_limit.enforce("callback", f"user:{user.id}", 5, 3600)
    try:
        phone = _phone(body.phone)
    except ValueError:
        raise HTTPException(status_code=422, detail="Enter the phone number we should call, like (407) 555-0100.")
    if body.time_window not in WINDOWS:
        raise HTTPException(status_code=422, detail="Choose morning, afternoon or evening.")
    try:
        zone = ZoneInfo(body.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(status_code=422, detail="We couldn't read your time zone. Reload the page and try again.")
    today = datetime.now(zone).date()
    if body.preferred_date < today or body.preferred_date > today + timedelta(days=MAX_DAYS_AHEAD):
        raise HTTPException(status_code=422, detail=f"Choose a day from today up to {MAX_DAYS_AHEAD} days from now.")
    topic = body.topic if body.topic in TOPICS else "other"
    open_requests = db.query(CallbackRequest).filter(CallbackRequest.user_id == user.id, CallbackRequest.status == "new").count()
    if open_requests >= MAX_OPEN:
        raise HTTPException(status_code=409, detail="You already have several callbacks scheduled. Cancel one or reply to its confirmation email to change it.")
    item = CallbackRequest(user_id=user.id, phone=phone, preferred_date=body.preferred_date, time_window=body.time_window,
                           timezone=body.timezone, topic=topic, notes=body.notes.strip() or None)
    db.add(item)
    db.commit()
    db.refresh(item)
    background_tasks.add_task(_notify, _describe(item), user.email, user.id, body.notes.strip())
    return _describe(item)


@router.get("/callback-request")
def list_callbacks(user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    rows = db.query(CallbackRequest).filter(CallbackRequest.user_id == user.id, CallbackRequest.status == "new") \
        .order_by(CallbackRequest.preferred_date).limit(10).all()
    return {"requests": [_describe(row) for row in rows]}


@router.delete("/callback-request/{request_id}")
def cancel_callback(request_id: int, background_tasks: BackgroundTasks,
                    user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    item = db.query(CallbackRequest).filter(CallbackRequest.id == request_id, CallbackRequest.user_id == user.id).first()
    if not item or item.status != "new":
        raise HTTPException(status_code=404, detail="That callback isn't scheduled any more.")
    item.status = "cancelled"
    db.commit()
    background_tasks.add_task(_notify, _describe(item), user.email, user.id, item.notes or "", True)
    return {"cancelled": True}
