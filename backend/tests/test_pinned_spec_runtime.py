"""Runtime tests proving Step 1 (isolation), Step 2 (sync), and Step 3 (pinned AgentSpec)."""

from __future__ import annotations

import time
from unittest.mock import patch

from backend.agents import prompts
from backend.services import agent_spec, cache_reset, guardrails


def test_prompts_read_pinned_spec_when_bound():
    salon = {
        "id": 101,
        "owner_id": 1,
        "business_name": "Glow Salon",
        "agent_name": "Riya",
        "business_type": "salon",
        "domain_pack": "salon",
        "pack_version": 1,
        "persona": {"tone": "friendly", "formality": "casual"},
    }
    pinned = agent_spec.pin_call_pack("call-live-1", salon)
    tok = agent_spec.current_pinned_spec.set(pinned)
    try:
        with patch("backend.services.knowledge_service.get_active_agent", return_value={**salon, "persona": {"tone": "calm"}}):
            p = prompts.build_appointment_prompt("en-IN", {"reason_for_call": "haircut"}, directory="")
        assert "friendly, casual" in p
        assert "calm" not in p
    finally:
        agent_spec.current_pinned_spec.reset(tok)
        agent_spec.release_call_pack("call-live-1")
    assert agent_spec.get_pinned_spec("call-live-1") is None


def test_two_tenants_never_share_pinned_spec_and_clear_all_caches_resets():
    a = {"id": 201, "owner_id": 1, "domain_pack": "salon", "pack_version": 1}
    b = {"id": 202, "owner_id": 2, "domain_pack": "real_estate", "pack_version": 1}
    sa = agent_spec.pin_call_pack("t-a", a)
    sb = agent_spec.pin_call_pack("t-b", b)
    assert sa is not sb
    assert sa.pack_id == "salon" and sb.pack_id == "real_estate"
    assert sa.owner_id == 1 and sb.owner_id == 2

    cache_reset.clear_all_caches()
    assert agent_spec.get_pinned_spec("t-a") is None
    assert agent_spec.get_pinned_spec("t-b") is None
    assert len(agent_spec._spec_cache) == 0


def test_cached_spec_compile_has_negligible_latency():
    agent = {"id": 301, "owner_id": 1, "domain_pack": "real_estate", "pack_version": 1}
    agent_spec.compile_agent_spec(agent)  # warm cache
    t0 = time.perf_counter()
    for _ in range(100):
        agent_spec.compile_agent_spec(agent)
    avg_us = ((time.perf_counter() - t0) / 100) * 1_000_000
    assert avg_us < 500  # well under 0.5 ms per call (typically ~1-5 us)
