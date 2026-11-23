from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.database import Base


class LegalAcceptance(Base):
    """One row per agreement a customer accepted, kept as evidence of what they agreed to and when."""

    __tablename__ = "legal_acceptances"
    __table_args__ = (UniqueConstraint("user_id", "document_key", "version", name="uq_legal_acceptance"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    document_key = Column(String(40), nullable=False)
    version = Column(String(20), nullable=False)
    text_sha256 = Column(String(64), nullable=False)
    accepted_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    ip_address = Column(String(64), nullable=True)
    user_agent = Column(String(300), nullable=True)
    method = Column(String(30), nullable=False, default="checkbox")
