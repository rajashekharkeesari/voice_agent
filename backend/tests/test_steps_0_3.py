"""Verification suite for Steps 0-3:
- Step 1: capability-based route pruning & empty-set fallback across all 8 templates.
- Step 2: hidden tenant args, risk_class single source of truth, custom tool hardening.
- Step 3: domain-neutral slot validation, compact state rendering (>=30% smaller), DB persistence.
"""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.agents import prompts
from backend.db.connection import Base
from backend.nodes import confirmation, decision
from backend.services import custom_tools_service, slot_state, tool_registry
from backend.services.call_state_service import CallStateService
from backend.services.template_service import list_templates


def test_step1_capability_routing_every_template():
    aliases = {"list_available_slots": "list_generic_slots"}
    for tpl in list_templates():
        bt = tpl["business_type"]
        names = [aliases.get(n, n) for n in tpl["enabled_tools"]]
        if tpl.get("has_bookings"):
            for route in ("identify", "slots", "book", "reschedule", "cancel", "callback", "escalate"):
                chosen = decision.tools_for_route(route, names)
                assert chosen, f"{bt} route '{route}' returned empty tool set"
        else:
            # Customer support: no booking tools, callback/escalate/search/info present
            assert decision.tools_for_route("callback", names)
            assert decision.tools_for_route("escalate", names)
            assert decision.tools_for_route("faq", names)


def test_step1_empty_route_falls_back_to_full_set():
    sample = ("custom_crm_lookup", "custom_crm_book")
    # Unknown/custom tools have no capability match -> never return empty on an actionable route
    assert decision.tools_for_route("cancel", sample) == sample
    assert decision.tools_for_route("identify", sample) == sample


def test_step2_tenant_args_stripped_from_schema():
    class _RawArgs(BaseModel):
        phone_number: str = Field(..., description="10-digit phone")
        owner_id: int | None = None
        agent_id: int | None = None
        thread_id: str | None = None

    def _fn(**kwargs):
        return kwargs

    tool = StructuredTool.from_function(func=_fn, name="identify_contact", description="Find contact", args_schema=_RawArgs)
    public = tool_registry.hide_tenant_args_from_tool(tool)
    schema_fields = set(public.args_schema.model_fields.keys())
    assert "phone_number" in schema_fields
    assert schema_fields.isdisjoint(tool_registry.HIDDEN_TENANT_ARGS)


def test_step2_risk_class_single_source_of_truth():
    assert set(confirmation.ACTION_TOOLS) == set(tool_registry.action_tools())
    assert set(confirmation.PHONE_TOOLS) == set(tool_registry.phone_tools())
    assert tool_registry.get_tool_risk_class("list_generic_slots") == "read"
    assert tool_registry.get_tool_risk_class("create_callback") == "write"
    assert tool_registry.get_tool_risk_class("create_booking") == "sensitive"
    assert tool_registry.get_tool_risk_class("brand_new_custom_tool") == "write"


def test_step2_custom_tool_security_and_redaction(monkeypatch):
    # Secret header redaction
    redacted = custom_tools_service.redact_headers(
        {"Authorization": "Bearer secret", "X-Api-Key": "k123", "Content-Type": "application/json"}
    )
    assert redacted["Authorization"] == "***REDACTED***"
    assert redacted["X-Api-Key"] == "***REDACTED***"
    assert redacted["Content-Type"] == "application/json"

    # SSRF: metadata blocked always
    with pytest.raises(ValueError):
        custom_tools_service._validate_url("http://169.254.169.254/latest/meta-data/")

    # SSRF: http and private/loopback blocked in production
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ValueError):
        custom_tools_service._validate_url("http://example.com/hook")
    with pytest.raises(ValueError):
        custom_tools_service._validate_url("https://127.0.0.1/hook")
    with pytest.raises(ValueError):
        custom_tools_service._validate_url("https://10.0.0.5/hook")
    assert custom_tools_service._validate_url("https://api.example.com/hook") == "https://api.example.com/hook"

    # Built-in name shadowing prevented
    with pytest.raises(ValueError, match="reserved"):
        custom_tools_service.create_custom_tool(
            1, name="create_booking", description="Shadow attempt", url="https://api.example.com/hook"
        )


def test_step3_slot_validation_and_deterministic_order():
    cleaned = slot_state.validate_slot_values("real_estate", {"locality": "Gachibowli", "bedrooms": 3, "budget_max": 12000000})
    assert cleaned["bedrooms"] == 3

    with pytest.raises(ValueError, match="Unknown slot"):
        slot_state.validate_slot_values("real_estate", {"diagnosis": "flu"})
    with pytest.raises(ValueError, match="expects int"):
        slot_state.validate_slot_values("real_estate", {"bedrooms": True})
    with pytest.raises(ValueError, match="expects int"):
        slot_state.validate_slot_values("real_estate", {"bedrooms": "three"})

    missing = slot_state.missing_required_slots("real_estate", {"locality": "Gachibowli"}, stage="find")
    assert [m.name for m in missing] == ["property_type", "budget_max"]
    assert slot_state.next_question("real_estate", {"locality": "Gachibowli"}, stage="find") == "Apartment, villa, or plot?"


def test_step3_compact_state_is_at_least_30pct_smaller_than_verbose():
    sample = {
        "patient_name": "Asha",
        "patient_id": 7,
        "patient_phone_number": "9876543210",
        "call_type": "book",
        "stage": "in_progress",
        "doctor_name": "Riya",
        "preferred_date": "2027-01-05",
        "booking_status": "booked: booking_id 42",
        "slots": {"locality": "Gachibowli", "property_type": "3 BHK"},
    }
    with patch("backend.services.knowledge_service.get_active_agent", return_value={"id": 2, "business_type": "real_estate"}):
        verbose = prompts._known_facts(sample)
    compact = slot_state.render_compact_state("real_estate", sample, stage="find")
    assert len(compact) <= len(verbose) * 0.70, f"compact={len(compact)} verbose={len(verbose)}"


def test_step3_call_state_persists_slots_and_owner_id():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        svc = CallStateService(db)
        svc.update("t1", owner_id=1, patient_name="Asha", slots={"locality": "Gachibowli"})
        svc.update("t1", owner_id=1, slots={"bedrooms": 3})
        got = svc.find("t1")
        assert got["owner_id"] == 1
        assert got["slots"] == {"locality": "Gachibowli", "bedrooms": 3}

        svc.update("t2", owner_id=2, patient_name="Ravi", slots={"issue": "refund"})
        assert svc.find("t2")["owner_id"] == 2
        assert svc.find("t2")["slots"] == {"issue": "refund"}
        assert svc.find("t1")["slots"] == {"locality": "Gachibowli", "bedrooms": 3}
