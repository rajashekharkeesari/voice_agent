from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, Text

from backend.db.connection import Base


class OutboundCampaign(Base):
    """Scheduled outbound reminder campaign for any domain (hospital, clinic, salon, real estate, etc.)."""

    __tablename__ = "outbound_campaigns"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    channel = Column(String, default="whatsapp")  # "whatsapp" | "voice" | "both"
    days_ahead = Column(Integer, default=1)
    cron_time = Column(String, default="09:00")  # HH:MM local time (IST)
    enabled = Column(Boolean, default=True, index=True)
    message_template = Column(Text, default="")
    last_run_at = Column(String, default="")
    last_run_status = Column(String, default="")
    last_run_count = Column(Integer, default=0)
    created_at = Column(String, nullable=False)


class CampaignRunLog(Base):
    """Audit log row for every reminder sent by an OutboundCampaign."""

    __tablename__ = "campaign_run_logs"

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("outbound_campaigns.id"), nullable=False, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=False, index=True)
    booking_id = Column(Integer, nullable=True)
    channel = Column(String, nullable=False)  # "whatsapp" | "voice"
    recipient_phone = Column(String, default="")
    recipient_name = Column(String, default="")
    status = Column(String, default="sent")  # "sent" | "failed" | "dry_run"
    detail = Column(Text, default="")
    created_at = Column(String, nullable=False)
