from sqlalchemy import Column, ForeignKey, Integer, String, Text

from backend.db.connection import Base


class CallbackRequest(Base):
    """A callback ticket created when a caller asks to speak with a human staff member."""

    __tablename__ = "callback_requests"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=True, index=True)
    name = Column(String, nullable=False, default="")
    phone_number = Column(String, nullable=False, default="")
    reason = Column(Text, default="")
    preferred_time = Column(String, default="")
    status = Column(String, default="pending")  # "pending" | "completed"
    created_at = Column(String, nullable=False)  # ISO time, UTC
