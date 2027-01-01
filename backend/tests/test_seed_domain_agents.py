"""Tests for idempotent seeding of sample agents & data for all 8 domain packs."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.connection import Base
from backend.db.seed_domain_agents import SAMPLE_AGENTS, seed_all_domain_agents
from backend.models.agent_profile import AgentProfile, KnowledgeEntry
from backend.models.business import Business, CatalogItem, Resource, Slot
from backend.services import agent_spec, kb_retrieval


def test_seed_all_eight_domain_agents_is_idempotent_and_queryable():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    with Session() as db:
        first = seed_all_domain_agents(db, owner_email="demo_test@example.com")
        assert first["agents_created"] == len(SAMPLE_AGENTS) == 8
        assert first["agents_existing"] == 0

        # Re-run must create 0 duplicates
        second = seed_all_domain_agents(db, owner_email="demo_test@example.com")
        assert second["agents_created"] == 0
        assert second["agents_existing"] == 8

        assert db.query(AgentProfile).count() == 8
        assert db.query(Business).count() == 8
        assert db.query(Resource).count() >= 7
        assert db.query(Slot).count() >= 7 * 15  # 7 booking packs * 3 days * 5 slots
        assert db.query(CatalogItem).count() >= 5
        assert db.query(KnowledgeEntry).count() >= 8

        # Real estate agent compiles cleanly and retrieves seeded KB via BM25
        re_agent = db.query(AgentProfile).filter(AgentProfile.domain_pack == "real_estate").first()
        spec = agent_spec.compile_agent_spec({
            "id": re_agent.id,
            "owner_id": re_agent.owner_id,
            "business_name": re_agent.business_name,
            "agent_name": re_agent.agent_name,
            "business_type": re_agent.business_type,
            "domain_pack": re_agent.domain_pack,
            "pack_version": re_agent.pack_version,
        })
        assert "search_catalog" in spec.enabled_tools
        kb_rows = [
            {"title": k.title, "category": k.category, "content": k.content}
            for k in db.query(KnowledgeEntry).filter(KnowledgeEntry.agent_id == re_agent.id).all()
        ]
        hits = kb_retrieval.retrieve_top_entries(re_agent.owner_id, re_agent.id, "opening hours", entries=kb_rows)
        assert hits and "Opening Hours" in hits[0]["title"]
