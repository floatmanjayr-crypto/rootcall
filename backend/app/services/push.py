"""Phone notifications through Web Push (works in Chrome/Edge/Firefox, and on iPhone once the
site is added to the Home Screen). Free: the browser vendor's push service delivers it."""
import json
import logging
from datetime import datetime
from urllib.parse import urlparse

from app.config import settings

log = logging.getLogger(__name__)

# The server posts to whatever endpoint a customer registers, so only real push services are accepted.
PUSH_HOST_SUFFIXES = (".googleapis.com", ".mozilla.com", ".push.apple.com", ".notify.windows.com")
MAX_DEVICES_PER_USER = 10


def is_phone(user_agent: str | None) -> bool:
    """Notifications are for phones only. iPhone, iPod and Android phones qualify; desktops and tablets do not."""
    ua = user_agent or ""
    if "iPhone" in ua or "iPod" in ua:
        return True
    return "Android" in ua and "Mobile" in ua


def configured() -> bool:
    return bool(settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY)


def allowed_endpoint(endpoint: str) -> bool:
    try:
        parsed = urlparse(endpoint or "")
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return (parsed.scheme == "https" and len(endpoint) <= 1500 and not parsed.port
            and any(host.endswith(suffix) for suffix in PUSH_HOST_SUFFIXES))


def send(subscription: dict, payload: dict) -> str:
    """Returns "ok", "gone" (the device unsubscribed, so forget it) or "error"."""
    from pywebpush import WebPushException, webpush
    try:
        webpush(
            subscription_info=subscription,
            data=json.dumps(payload),
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims={"sub": settings.VAPID_SUBJECT},
            ttl=3600,
            headers={"Urgency": "high"},
            timeout=10,
        )
        return "ok"
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (404, 410):
            return "gone"
        log.warning("Push was not accepted (status %s)", status)
        return "error"
    except Exception:
        log.exception("Push delivery failed")
        return "error"


def deliver_to_user(user_id: int, payload: dict) -> int:
    """Send to every device the customer enabled. Returns how many accepted it."""
    if not configured():
        return 0
    from app.database import SessionLocal
    from app.models.push_subscription import PushSubscription

    db = SessionLocal()
    sent = 0
    try:
        for sub in db.query(PushSubscription).filter(PushSubscription.user_id == user_id).all():
            if not is_phone(sub.user_agent):
                db.delete(sub)  # registered before notifications became phone-only
                continue
            result = send({"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}}, payload)
            if result == "ok":
                sub.last_success_at = datetime.utcnow()
                sent += 1
            elif result == "gone":
                db.delete(sub)
        db.commit()
    except Exception:
        db.rollback()
        log.exception("Could not record push results for user %s", user_id)
    finally:
        db.close()
    return sent
