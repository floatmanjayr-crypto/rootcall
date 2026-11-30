from datetime import datetime

from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, String, Text

from app.database import Base


class CallbackRequest(Base):
    """A customer's request for a support call at a chosen day and time window."""

    __tablename__ = "callback_requests"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    phone = Column(String(20), nullable=False)
    preferred_date = Column(Date, nullable=False)
    time_window = Column(String(20), nullable=False)
    timezone = Column(String(64), nullable=False)
    topic = Column(String(30), nullable=False, default="forwarding")
    notes = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="new")  # new, done, cancelled
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
