"""Custom AgentProfile creation/activation and Knowledge Base CRUD + search."""
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.connection import Base
from backend.services import knowledge_service


def _memory_db(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    @contextmanager
    def fake_session():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr(knowledge_service, "get_session", fake_session)
    knowledge_service.invalidate_agent_cache()


def test_create_name_and_switch_agents(monkeypatch):
    _memory_db(monkeypatch)
    first = knowledge_service.create_agent(
        business_name="Smile Dental",
        agent_name="Aanya",
        business_type="dental",
        custom_instructions="Offer whitening consultations.",
    )
    assert first["is_active"] is True
    assert first["agent_name"] == "Aanya"
    assert "Aanya" in first["greeting_text"]

    second = knowledge_service.create_agent(
        business_name="Apollo Eye Care",
        agent_name="Vikram",
        business_type="clinic",
        activate=True,
    )
    assert knowledge_service.get_active_agent()["id"] == second["id"]

    knowledge_service.activate_agent(first["id"])
    assert knowledge_service.get_active_agent()["agent_name"] == "Aanya"


def test_knowledge_base_crud_and_search(monkeypatch):
    _memory_db(monkeypatch)
    agent = knowledge_service.create_agent(business_name="City Care", agent_name="Mia")
    e1 = knowledge_service.add_knowledge_entry(
        agent["id"],
        title="Insurance panels",
        category="insurance",
        content="We accept Star Health, HDFC Ergo, and ICICI Lombard.",
    )
    knowledge_service.add_knowledge_entry(
        agent["id"],
        title="Blood test fasting",
        category="prep",
        content="Fast for 8 to 10 hours before a lipid profile or fasting sugar test.",
    )

    hits = knowledge_service.search_knowledge("do you accept Star Health insurance?")
    assert len(hits) == 1
    assert hits[0]["title"] == "Insurance panels"

    block = knowledge_service.format_knowledge_block(agent["id"])
    assert "Insurance panels" in block
    assert "HDFC Ergo" in block

    assert knowledge_service.delete_knowledge_entry(e1["id"]) is True
    assert len(knowledge_service.list_knowledge_entries(agent["id"])) == 1
