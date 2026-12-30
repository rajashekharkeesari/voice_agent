from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, Text

from backend.db.connection import Base


class AgentProfile(Base):
    """Configurable voice agent identity so any hospital or service can create & name its agent."""

    __tablename__ = "agent_profiles"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_name = Column(String, nullable=False)
    agent_name = Column(String, nullable=False)
    business_type = Column(String, default="hospital")  # hospital | clinic | dental | salon | service
    greeting_text = Column(Text, default="")
    custom_instructions = Column(Text, default="")
    voice = Column(String, default="Avinash")
    is_active = Column(Boolean, default=False, index=True)
    created_at = Column(String, nullable=False)  # ISO time, UTC


class KnowledgeEntry(Base):
    """Custom FAQ / pricing / policy / directions entry belonging to an AgentProfile."""

    __tablename__ = "knowledge_entries"

    id = Column(Integer, primary_key=True, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=False, index=True)
    title = Column(String, nullable=False)
    category = Column(String, default="faq")  # faq | pricing | insurance | directions | policy
    content = Column(Text, nullable=False)
    created_at = Column(String, nullable=False)  # ISO time, UTC
