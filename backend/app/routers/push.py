"""Turn phone notifications on and off for the signed-in customer."""
import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.core.deps import get_current_active_user
from app.database import get_db
from app.models.push_subscription import PushSubscription
from app.models.user import User
from app.services import push, rate_limit

router = APIRouter(prefix="/api/push", tags=["push"])
log = logging.getLogger(__name__)


class Keys(BaseModel):
    p256dh: str = Field(min_length=10, max_length=200)
    auth: str = Field(min_length=6, max_length=100)


class SubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=10, max_length=1500)
    keys: Keys
    user_agent: str | None = Field(default=None, max_length=300)


class UnsubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=10, max_length=1500)


@router.get("/config")
def push_config(current_user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    devices = db.query(PushSubscription).filter(PushSubscription.user_id == current_user.id).count()
    return {"enabled": push.configured(), "public_key": settings.VAPID_PUBLIC_KEY if push.configured() else "",
            "devices": devices}


@router.post("/subscribe")
def subscribe(body: SubscribeRequest, request: Request, current_user: User = Depends(get_current_active_user),
              db: Session = Depends(get_db)):
    if not push.configured():
        raise HTTPException(status_code=503, detail="Phone notifications are not available yet.")
    agent = request.headers.get("user-agent", "")
    if not push.is_phone(agent):
        raise HTTPException(status_code=422, detail="Notifications are sent to your phone. Open RootCaller on your phone to turn them on.")
    if not push.allowed_endpoint(body.endpoint):
        raise HTTPException(status_code=422, detail="That device is not supported for notifications.")
    rate_limit.enforce("push-subscribe", f"user:{current_user.id}", 20, 3600)

    sub = db.query(PushSubscription).filter(PushSubscription.endpoint == body.endpoint).first()
    if sub:  # same browser, possibly a different account signed in now
        sub.user_id = current_user.id
        sub.p256dh, sub.auth = body.keys.p256dh, body.keys.auth
        sub.user_agent = agent[:300] or None
    else:
        db.add(PushSubscription(
            user_id=current_user.id, endpoint=body.endpoint, p256dh=body.keys.p256dh,
            auth=body.keys.auth, user_agent=agent[:300] or None))
    db.flush()
    mine = db.query(PushSubscription).filter(PushSubscription.user_id == current_user.id) \
        .order_by(PushSubscription.created_at.desc(), PushSubscription.id.desc()).all()
    for old in mine[push.MAX_DEVICES_PER_USER:]:
        db.delete(old)
    db.commit()
    return {"success": True}


@router.post("/unsubscribe")
def unsubscribe(body: UnsubscribeRequest, current_user: User = Depends(get_current_active_user),
                db: Session = Depends(get_db)):
    db.query(PushSubscription).filter(
        PushSubscription.endpoint == body.endpoint, PushSubscription.user_id == current_user.id
    ).delete(synchronize_session=False)
    db.commit()
    return {"success": True}


@router.post("/test")
def send_test(current_user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    if not push.configured():
        raise HTTPException(status_code=503, detail="Phone notifications are not available yet.")
    rate_limit.enforce("push-test", f"user:{current_user.id}", 5, 600)
    if not db.query(PushSubscription).filter(PushSubscription.user_id == current_user.id).count():
        raise HTTPException(status_code=404, detail="Turn on notifications on this device first.")
    sent = push.deliver_to_user(current_user.id, {
        "title": "RootCaller notifications are on",
        "body": "You will get a message like this when RootCaller screens a call.",
        "url": "/static/client-portal.html", "tag": "rootcaller-test"})
    if not sent:
        raise HTTPException(status_code=502, detail="We could not reach your device. Turn notifications off and on again.")
    return {"sent": sent}
