"""Verify that a webhook really came from Telnyx.

Telnyx signs every webhook with Ed25519. The request carries two headers:
  telnyx-signature-ed25519  base64 signature
  telnyx-timestamp          unix seconds
and the signed text is "<timestamp>|<raw body>". The public key (base64, from
Mission Control > Account Settings > Keys & Credentials) is not a secret.

Verification is enforced whenever TELNYX_PUBLIC_KEY is set. Without it the
webhooks stay open (and a startup warning says so) so existing setups keep working.
"""
import base64
import logging
import time

from fastapi import HTTPException, Request

from app.config import settings

log = logging.getLogger(__name__)

TOLERANCE_SECONDS = 300


def public_key() -> str:
    return (settings.TELNYX_PUBLIC_KEY or "").strip()


def enforced() -> bool:
    return bool(public_key())


def verify(signature: str, timestamp: str, raw_body: bytes, key: str | None = None,
           now: float | None = None) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    key = (key if key is not None else public_key())
    if not key or not signature or not timestamp:
        return False
    try:
        sent_at = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((now if now is not None else time.time()) - sent_at) > TOLERANCE_SECONDS:
        return False
    try:
        verifier = Ed25519PublicKey.from_public_bytes(base64.b64decode(key))
        verifier.verify(base64.b64decode(signature), timestamp.encode() + b"|" + raw_body)
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


async def require_telnyx_signature(request: Request) -> None:
    """FastAPI dependency: reject unsigned or badly signed Telnyx webhooks."""
    if not enforced():
        return
    raw = await request.body()
    ok = verify(
        request.headers.get("telnyx-signature-ed25519", ""),
        request.headers.get("telnyx-timestamp", ""),
        raw,
    )
    if not ok:
        log.warning("Rejected Telnyx webhook with a missing or invalid signature (%s)", request.url.path)
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
