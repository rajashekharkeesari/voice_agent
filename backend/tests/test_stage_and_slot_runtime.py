"""Tests for Steps 4-8: stage-based runtime scoping, compact slot_state prompt rendering,
tool_reasons justifications, and hospital/clinic legacy-vs-generic parity."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

from backend.agents import prompts
from backend.nodes import agent_runner
from backend.services import agent_spec, domain_pack


def test_step4_stage_based_scoping_hides_writes_before_confirm():
    re_agent = {
        "id": 401,
        "owner_id": 1,
        "business_name": "Skyline Estates",
        "agent_name": "Priya",
        "business_type": "real_estate",
        "domain_pack": "real_estate",
        "pack_version": 1,
    }
    pack = domain_pack.load_pack("real_estate", 1)
    tools = [SimpleNamespace(name=("list_generic_slots" if t == "list_available_slots" else t)) for t in pack.enabled_tools]
    pinned = agent_spec.pin_call_pack("stage-test-1", re_agent)
    tok = agent_spec.current_pinned_spec.set(pinned)
    try:
        qualify = {
            t.name for t in agent_runner._scope_tools_by_node_capabilities(tools, prompts.APPOINTMENT_TOOLS, re_agent, stage="qualify")
        }
        visit = {
            t.name for t in agent_runner._scope_tools_by_node_capabilities(tools, prompts.APPOINTMENT_TOOLS, re_agent, stage="visit")
        }
        # During qualify stage, booking mutations MUST NOT be offered
        assert qualify.isdisjoint({"create_booking", "reschedule_booking", "cancel_booking"})
        assert "search_catalog" in qualify
        # During visit stage, booking mutations ARE offered
        assert {"create_booking", "reschedule_booking", "cancel_booking"}.issubset(visit)
    finally:
        agent_spec.current_pinned_spec.reset(tok)
        agent_spec.release_call_pack("stage-test-1")


def test_step5_non_hospital_context_block_uses_compact_slot_state():
    sample = {
        "patient_name": "Asha",
        "patient_id": 7,
        "patient_phone_number": "9876543210",
        "call_type": "book",
        "stage": "find",
        "slots": {"locality": "Gachibowli"},
    }
    re_profile = {"id": 402, "owner_id": 1, "business_type": "real_estate", "business_name": "Skyline", "agent_name": "Priya"}
    with patch("backend.services.knowledge_service.get_active_agent", return_value=re_profile):
        ctx = prompts._context_block(sample)
    assert "locality:Gachibowli" in ctx
    assert "need:property_type,budget_max" in ctx
    assert "Already recorded for this call" not in ctx

    hosp_profile = {"id": 403, "owner_id": 1, "business_type": "hospital", "business_name": "Sunrise", "agent_name": "Maya"}
    with patch("backend.services.knowledge_service.get_active_agent", return_value=hosp_profile):
        hosp_ctx = prompts._context_block(sample)
    assert "Already recorded for this call (don't ask again):" in hosp_ctx


def test_step6_every_pack_justifies_every_enabled_tool():
    for pid in domain_pack.list_packs():
        path = domain_pack.PACKS_DIR / pid / "v1" / "pack.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        reasons = raw.get("tool_reasons") or {}
        for tool_name in raw["enabled_tools"]:
            assert reasons.get(tool_name), f"{pid}: missing tool_reasons['{tool_name}']"
