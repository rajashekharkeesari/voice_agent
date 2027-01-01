from sqlalchemy import Column, ForeignKey, Integer, String, Text

from backend.db.connection import Base


class AuditLog(Base):
    """Immutable audit trail for tenant configuration changes (no secrets or transcripts)."""

    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    actor_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    action = Column(String, nullable=False, index=True)  # e.g. agent.create, tool.delete
    resource_type = Column(String, nullable=False)  # agent | tool | knowledge | channel_number | integration
    resource_id = Column(String, default="")
    summary = Column(Text, default="")  # short non-sensitive description
    created_at = Column(String, nullable=False, index=True)
