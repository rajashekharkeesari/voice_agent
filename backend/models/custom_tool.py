from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, Text

from backend.db.connection import Base


class CustomTool(Base):
    """User-defined HTTP/webhook tool attached to an AgentProfile (like Vapi/Retell custom functions)."""

    __tablename__ = "custom_tools"

    id = Column(Integer, primary_key=True, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=False, index=True)
    name = Column(String, nullable=False)  # snake_case tool name exposed to the LLM
    description = Column(Text, nullable=False)
    method = Column(String, default="POST")  # GET | POST | PUT | PATCH | DELETE
    url = Column(Text, nullable=False)
    headers_json = Column(Text, default="{}")
    parameters_json = Column(Text, default="[]")  # [{name, type, description, required}]
    timeout_seconds = Column(Integer, default=10)
    risk_class = Column(String, default="write")  # read | write | sensitive (defaults to write for safety)
    enabled = Column(Boolean, default=True, index=True)
    created_at = Column(String, nullable=False)  # ISO time, UTC
