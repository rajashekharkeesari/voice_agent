"""Tests for multi-business mode (e.g. real estate agents without hospital tools/prompts)."""

import asyncio
from unittest.mock import patch

from backend.agents.prompts import build_supervisor_prompt
from backend.nodes import agent_runner
from backend.services.custom_tools_service import _get_http_session


def test_is_hospital_agent_helper():
    assert agent_runner._is_hospital_agent(None) is True
    assert agent_runner._is_hospital_agent({"business_type": ""}) is True
    assert agent_runner._is_hospital_agent({"business_type": "hospital"}) is True
    assert agent_runner._is_hospital_agent({"business_type": "Clinic"}) is True
    assert agent_runner._is_hospital_agent({"business_type": "real_estate"}) is False
    assert agent_runner._is_hospital_agent({"business_type": "salon"}) is False


def test_real_estate_prompt_omits_hospital_directory_and_rules():
    profile = {
        "id": 9,
        "agent_name": "Riya",
        "business_name": "Skyline Estates",
        "business_type": "real_estate",
        "custom_instructions": "Help callers schedule site visits.",
    }
    with (
        patch("backend.services.knowledge_service.get_active_agent", return_value=profile),
        patch(
            "backend.services.knowledge_service.list_knowledge_entries",
            return_value=[{"title": "Pricing", "category": "pricing", "content": "3 BHK starts at ₹85L"}],
        ),
    ):
        prompt = build_supervisor_prompt(
            "t1", {"reason_for_call": "3 BHK price"}, "en-IN", "Cardiology: Dr. Priya Nair (3)"
        )
    assert "Skyline Estates" in prompt
    assert "3 BHK starts at ₹85L" in prompt
    assert "Cardiology" not in prompt
    assert "Dr. Priya Nair" not in prompt
    assert "Opening hours" not in prompt


def test_real_estate_load_tools_skips_hospital_mcp_tools():
    profile = {"id": 9, "business_type": "real_estate"}
    with (
        patch("backend.services.knowledge_service.get_active_agent", return_value=profile),
        patch("backend.services.custom_tools_service.build_langchain_custom_tools", return_value=[]),
        patch("backend.services.custom_tools_service.get_custom_tools_version", return_value=1),
    ):
        agent_runner._custom_tools_cache_by_agent.clear()
        tools = asyncio.run(agent_runner._load_tools())
    names = {t.name for t in tools}
    assert "escalate_to_human" in names
    assert "book_appointment" not in names
    assert "identify_patient" not in names
    assert "list_available_doctors" not in names


def test_custom_tools_http_session_is_reused():
    async def check():
        s1 = _get_http_session()
        s2 = _get_http_session()
        assert s1 is s2
        await s1.close()

    asyncio.run(check())
