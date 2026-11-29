"""The agreements every customer accepts before paying or buying a number.

Each document is a markdown file in app/legal. Change DOCUMENT_VERSION whenever any text changes
in a way customers must re-accept; everyone is then asked again at their next sign-in.
"""
import hashlib
import logging
import os
import re
from datetime import date, datetime
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.legal_acceptance import LegalAcceptance

log = logging.getLogger(__name__)

DOCUMENT_VERSION = "2026-11-22"
LEGAL_DIR = Path(__file__).resolve().parents[1] / "legal"
MARKETING_KEY = "marketing"

DOCUMENTS = [
    {"key": "terms", "file": "terms.md", "title": "Terms of Service",
     "summary": "Agreement governing use of RootCaller."},
    {"key": "privacy", "file": "privacy.md", "title": "Privacy Policy",
     "summary": "How we collect, use and share your information."},
    {"key": "recording", "file": "recording.md", "title": "Call Recording & Monitoring Authorization",
     "summary": "Authorization for the recording and processing features you enable."},
    {"key": "ai-disclosure", "file": "ai-disclosure.md", "title": "AI Voice & Call Screening Disclosure",
     "summary": "Acknowledgment of AI answering and automated screening."},
    {"key": "number-forwarding", "file": "number-forwarding.md",
     "title": "Telephone Number & Call Forwarding Authorization",
     "summary": "Permission to route calls for numbers you are authorized to control."},
    {"key": "third-party", "file": "third-party.md", "title": "Third-Party Services & Data Processing Disclosure",
     "summary": "Acknowledgment of Telnyx, Retell, and other service providers."},
    {"key": "acceptable-use", "file": "acceptable-use.md", "title": "Acceptable Use & Customer Compliance Policy",
     "summary": "Agreement to use RootCaller lawfully."},
    {"key": "billing", "file": "billing.md", "title": "Subscription & Billing Agreement",
     "summary": "Agreement to your selected subscription and usage charges."},
    {"key": "emergency", "file": "emergency.md", "title": "Emergency Services Disclosure",
     "summary": "Acknowledgment that RootCaller is not an emergency service."},
]
BY_KEY = {doc["key"]: doc for doc in DOCUMENTS}
REQUIRED_KEYS = [doc["key"] for doc in DOCUMENTS]
# Accepted before Stripe Checkout, because these cover the account and the recurring charge.
CHECKOUT_KEYS = ["terms", "privacy", "billing", "acceptable-use"]
# Everything else is accepted after payment, before a phone number is chosen or bought.

# Business details that must be filled in on Render before launch.
PLACEHOLDERS = {
    "LEGAL_ENTITY": ("LEGAL_ENTITY_NAME", "[Insert Legal Business Name]"),
    "LEGAL_ADDRESS": ("LEGAL_ADDRESS", "[Insert Business Address]"),
    "LEGAL_EMAIL": ("LEGAL_EMAIL", "[Insert Legal Contact Email]"),
    "PRIVACY_EMAIL": ("PRIVACY_EMAIL", "[Insert Privacy Email]"),
    "COMPLIANCE_EMAIL": ("COMPLIANCE_EMAIL", "[Insert Compliance Email]"),
}


def effective_date() -> str:
    parsed = date.fromisoformat(DOCUMENT_VERSION)
    return f"{parsed:%B} {parsed.day}, {parsed.year}"


# The postal address is optional: when it is not set, the line is left out instead of showing a placeholder.
OPTIONAL_DETAILS = {"LEGAL_ADDRESS"}


def unfilled_business_details() -> list:
    return [env for env, _ in PLACEHOLDERS.values()
            if env not in OPTIONAL_DETAILS and not os.getenv(env, "").strip()]


def document_text(key: str) -> str:
    doc = BY_KEY.get(key)
    if doc is None:
        raise KeyError(key)
    text = (LEGAL_DIR / doc["file"]).read_text(encoding="utf-8")
    text = text.replace("{{EFFECTIVE_DATE}}", effective_date())
    for token, (env, fallback) in PLACEHOLDERS.items():
        value = os.getenv(env, "").strip()
        if not value and env in OPTIONAL_DETAILS:
            text = re.sub(r"^\{\{%s\}\}[ \t]*\n" % token, "", text, flags=re.MULTILINE)
        text = text.replace("{{%s}}" % token, value or fallback)
    return text


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def accepted_keys(db: Session, user_id: int) -> set:
    rows = db.query(LegalAcceptance.document_key).filter(
        LegalAcceptance.user_id == user_id, LegalAcceptance.version == DOCUMENT_VERSION,
    ).all()
    return {row[0] for row in rows}


def has_accepted_all(db: Session, user_id: int) -> bool:
    return set(REQUIRED_KEYS) <= accepted_keys(db, user_id)


def has_accepted_checkout(db: Session, user_id: int) -> bool:
    return set(CHECKOUT_KEYS) <= accepted_keys(db, user_id)


def keys_needed_for(user) -> list:
    """Paying customers owe every agreement; people who have not paid yet owe the account ones."""
    return REQUIRED_KEYS if getattr(user, "stripe_customer_id", None) else CHECKOUT_KEYS


def has_accepted_needed(db: Session, user) -> bool:
    return set(keys_needed_for(user)) <= accepted_keys(db, user.id)


def require_agreements(db: Session, user, everything: bool = True) -> None:
    """Stop actions that cost money or change phone service until the needed agreements are accepted."""
    ok = has_accepted_all(db, user.id) if everything else has_accepted_checkout(db, user.id)
    if not ok:
        raise HTTPException(
            status_code=428,
            detail="Please review and accept the required agreements before continuing.",
        )


def record_acceptance(db: Session, user_id: int, keys, marketing: bool, ip: str, agent: str) -> None:
    already = accepted_keys(db, user_id)
    wanted = list(keys) + ([MARKETING_KEY] if marketing else [])
    now = datetime.utcnow()
    for key in wanted:
        if key in already:
            continue
        text = ("I agree to receive product updates, promotional emails, and special offers."
                if key == MARKETING_KEY else document_text(key))
        db.add(LegalAcceptance(
            user_id=user_id, document_key=key, version=DOCUMENT_VERSION, text_sha256=text_hash(text),
            accepted_at=now, ip_address=(ip or "")[:64] or None, user_agent=(agent or "")[:300] or None,
        ))
    db.commit()
