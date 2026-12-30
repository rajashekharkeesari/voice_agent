from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, Text

from backend.db.connection import Base


class IntegrationConfig(Base):
    """Per-user / per-clinic integration settings for inbound, outbound, and WhatsApp."""

    __tablename__ = "integration_configs"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    channel = Column(String, nullable=False, index=True)  # inbound | outbound | whatsapp
    enabled = Column(Boolean, default=False)
    config_json = Column(Text, default="{}")
    updated_at = Column(String, nullable=False)  # ISO time, UTC
