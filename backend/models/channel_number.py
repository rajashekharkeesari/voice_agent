from sqlalchemy import Column, ForeignKey, Integer, String, UniqueConstraint

from backend.db.connection import Base


class ChannelNumber(Base):
    """Maps an inbound phone/SIP or WhatsApp business number to exactly one tenant agent."""

    __tablename__ = "channel_numbers"
    __table_args__ = (
        UniqueConstraint("channel", "number", name="uq_channel_numbers_channel_number"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=False, index=True)
    channel = Column(String, nullable=False, index=True)  # "phone" | "sip" | "whatsapp"
    number = Column(String, nullable=False, index=True)  # normalized digits / E.164
    created_at = Column(String, nullable=False)
