"""Tests for auto-attaching template generic DB MCP tools and confirmation/cache parity."""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from backend.nodes import agent_runner, confirmation, tool_memory


def _fake_mcp_tools():
    names = [
        "book_appointment", "list_available_doctors", "identify_patient",
        "get_business_info", "list_categories", "list_resources", "find_resource",
        "list_services", "list_generic_slots", "identify_contact", "register_contact",
        "get_contact_bookings", "create_booking", "reschedule_booking",
        "cancel_booking", "cancel_all_bookings", "search_catalog", "create_callback",
    ]
    return [SimpleNamespace(name=n) for n in names]


def _load_for(business_type: str) -> set[str]:
    profile = {"id": 50, "business_type": business_type}
    with (
        patch("backend.services.knowledge_service.get_active_agent", return_value=profile),
        patch("backend.services.custom_tools_service.build_langchain_custom_tools", return_value=[]),
        patch("backend.services.custom_tools_service.get_custom_tools_version", return_value=1),
        patch.object(agent_runner, "_tools_cache", _fake_mcp_tools()),
    ):
        agent_runner._custom_tools_cache_by_agent.clear()
        return {t.name for t in asyncio.run(agent_runner._load_tools())}


def test_salon_auto_attaches_booking_tools_only():
    tools = _load_for("salon")
    assert "list_generic_slots" in tools
    assert "create_booking" in tools
    assert "escalate_to_human" in tools
    assert "search_catalog" not in tools
    assert "book_appointment" not in tools
    assert "identify_patient" not in tools


def test_real_estate_auto_attaches_catalog_and_visit_tools():
    tools = _load_for("real_estate")
    assert "search_catalog" in tools
    assert "create_booking" in tools
    assert "list_generic_slots" in tools
    assert "book_appointment" not in tools


def test_customer_support_has_no_booking_tools():
    tools = _load_for("customer_support")
    assert {"get_business_info", "search_catalog", "create_callback", "escalate_to_human"}.issubset(tools)
    assert "create_booking" not in tools
    assert "cancel_booking" not in tools
    assert "list_generic_slots" not in tools


def test_generic_booking_requires_confirmation_and_memory_invalidation():
    blocked = confirmation.Confirmations("g1", "10:00", "Which time would you prefer?").check(
        "create_booking", {"contact_id": 1, "resource_id": 2, "slot_id": 3}
    )
    assert blocked == confirmation.ACTION_NEEDS_CONFIRMATION

    allowed = confirmation.Confirmations("g1", "Yes", "Shall I confirm this booking?").check(
        "create_booking", {"contact_id": 1, "resource_id": 2, "slot_id": 3}
    )
    assert allowed is None
    assert confirmation.action_reply("create_booking", True, "en-IN") == confirmation.ACTION_DONE_REPLIES["book_appointment"]["en-IN"]

    tool_memory.clear_shared_cache()
    tool_memory.remember("c1", "search_catalog", {"locality": "Gachibowli"}, {"items": ["A"]}, owner_id=10, agent_id=20)
    assert tool_memory.recall("c2", "search_catalog", {"locality": "Gachibowli"}, owner_id=10, agent_id=20) == {"items": ["A"]}
    tool_memory.forget_changed("c1", "create_booking", owner_id=10, agent_id=20)
    assert tool_memory.recall("c2", "search_catalog", {"locality": "Gachibowli"}, owner_id=10, agent_id=20) is None


def _load_with_custom(business_type: str, use_builtin_db: bool | None, custom_names: list[str]) -> set[str]:
    profile = {"id": 51, "business_type": business_type}
    if use_builtin_db is not None:
        profile["use_builtin_db"] = use_builtin_db
    custom_tools = [SimpleNamespace(name=n) for n in custom_names]
    with (
        patch("backend.services.knowledge_service.get_active_agent", return_value=profile),
        patch("backend.services.custom_tools_service.build_langchain_custom_tools", return_value=custom_tools),
        patch("backend.services.custom_tools_service.get_custom_tools_version", return_value=1),
        patch.object(agent_runner, "_tools_cache", _fake_mcp_tools()),
    ):
        agent_runner._custom_tools_cache_by_agent.clear()
        return {t.name for t in asyncio.run(agent_runner._load_tools())}


def test_builtin_db_off_uses_only_custom_crm_tools_and_handoff():
    for btype in ("hospital", "salon", "real_estate"):
        tools = _load_with_custom(btype, use_builtin_db=False, custom_names=["crm_find_lead", "crm_book_slot"])
        assert tools == {"crm_find_lead", "crm_book_slot", "escalate_to_human"}


def test_builtin_db_default_on_combines_builtin_and_custom_tools():
    # Default (omitted / None) or True -> built-in DB tools + custom CRM tools + handoff
    salon_tools = _load_with_custom("salon", use_builtin_db=None, custom_names=["crm_sync_client"])
    assert {"create_booking", "list_generic_slots", "crm_sync_client", "escalate_to_human"}.issubset(salon_tools)
    assert "book_appointment" not in salon_tools

    hosp_tools = _load_with_custom("hospital", use_builtin_db=True, custom_names=["ehr_lookup"])
    assert {"book_appointment", "identify_patient", "ehr_lookup", "escalate_to_human"}.issubset(hosp_tools)


def test_common_cross_vertical_tools_work_and_auto_attach():
    from backend.services.template_service import get_template

    for btype in ("salon", "dental", "diagnostic_lab"):
        enabled = set(get_template(btype)["enabled_tools"])
        assert {"check_open_now", "send_whatsapp_message", "get_booking_details", "update_contact", "join_waitlist"}.issubset(enabled)

    for btype in ("real_estate", "service_desk"):
        enabled = set(get_template(btype)["enabled_tools"])
        assert {"check_open_now", "send_whatsapp_message", "get_booking_details", "update_contact"}.issubset(enabled)
        assert "join_waitlist" not in enabled
        assert "cancel_all_bookings" not in enabled

    support_enabled = set(get_template("customer_support")["enabled_tools"])
    assert {"check_open_now", "send_whatsapp_message"}.issubset(support_enabled)
    assert "join_waitlist" not in support_enabled

    from datetime import date, datetime, time
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.db.connection import Base
    from backend.models.business import Business, BusinessHours, Contact, Booking, Resource
    from backend.services.generic_business_service import GenericBusinessService

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        biz = Business(owner_id=1, name="Glow Salon", business_type="salon", timezone="Asia/Kolkata")
        db.add(biz)
        db.flush()
        today_name = date.today().strftime("%A")
        db.add(BusinessHours(owner_id=1, business_id=biz.id, day_of_week=today_name, is_open=True, opening_time=time(0, 0), closing_time=time(23, 59)))
        res = Resource(owner_id=1, business_id=biz.id, name="Riya", resource_type="stylist")
        contact = Contact(owner_id=1, business_id=biz.id, name="Asha", phone_number="9876543210")
        db.add_all([res, contact])
        db.flush()
        booking = Booking(owner_id=1, business_id=biz.id, contact_id=contact.id, resource_id=res.id, booking_date=datetime(2027, 1, 5, 10, 0), status="Scheduled")
        db.add(booking)
        db.commit()

        svc = GenericBusinessService(db, owner_id=1)
        assert svc.check_open_now()["is_open"] is True
        assert svc.get_booking_details(booking.id)["booking"]["resource_name"] == "Riya"
        assert svc.update_contact(contact.id, name="Asha Rao", notes="VIP")["contact"]["name"] == "Asha Rao"
        wl = svc.join_waitlist("Ravi", "9123456789", "2027-01-05", "Riya")
        assert wl["success"] is True and wl["status"] == "waitlisted"

        # Tenant isolation: owner 2 cannot see owner 1's booking or contact
        other = GenericBusinessService(db, owner_id=2)
        assert other.get_booking_details(booking.id)["success"] is False
        assert other.update_contact(contact.id, name="Hacker")["success"] is False


def test_generic_tools_auto_save_into_shared_call_state_and_extra():
    from backend.nodes import auto_save, call_details
    from backend.states.hospital_state import CallState, HospitalState

    assert CallState is HospitalState
    st = CallState()
    assert st.extra == {}

    d_contact = auto_save.details_from_tool(
        "identify_contact",
        {"phone_number": "9876543210"},
        {"found": True, "contact": {"id": 7, "name": "Asha", "phone_number": "9876543210"}},
    )
    assert d_contact["patient_id"] == 7 and d_contact["existing_patient"] == "yes"

    d_slots = auto_save.details_from_tool(
        "list_generic_slots",
        {"resource_id": 3, "date": "2027-01-05"},
        {"success": True, "slots": [{"id": 11, "start_time": "10:00:00"}]},
    )
    assert d_slots["doctor_id"] == 3 and "slot_id 11" in d_slots["offered"]

    d_book = auto_save.details_from_tool(
        "create_booking",
        {"resource_id": 3, "slot_id": 11, "booking_date": "2027-01-05"},
        {"success": True, "booking": {"id": 99, "resource_id": 3, "slot_id": 11, "booking_date": "2027-01-05T10:00:00"}},
    )
    assert d_book["appointment_id"] == 99 and d_book["confirmed"] == "yes" and d_book["stage"] == "done"

    with call_details.collecting() as collected:
        call_details.record(auto_save.details_from_tool("search_catalog", {"locality": "Gachibowli", "max_price": 12000000}, {"success": True, "items": []}))
        call_details.record(auto_save.details_from_tool("join_waitlist", {}, {"success": True, "waitlist_id": 5, "reason": "[Waitlist] For Riya"}))
    assert collected["extra"]["catalog_locality"] == "Gachibowli"
    assert collected["extra"]["waitlist_id"] == 5


def test_known_facts_uses_template_vocabulary_and_renders_extra():
    from backend.agents import prompts

    sample = {
        "patient_name": "Asha",
        "patient_id": 7,
        "doctor_name": "Riya",
        "appointment_id": 99,
        "extra": {"catalog_locality": "Gachibowli"},
    }
    with patch("backend.services.knowledge_service.get_active_agent", return_value={"id": 1, "business_type": "hospital"}):
        hosp_text = prompts._known_facts(sample)
    assert "- patient name: Asha" in hosp_text
    assert "- doctor: Riya" in hosp_text
    assert "- catalog locality: Gachibowli" in hosp_text

    with patch("backend.services.knowledge_service.get_active_agent", return_value={"id": 2, "business_type": "salon"}):
        salon_text = prompts._known_facts(sample)
    assert "- client name: Asha" in salon_text
    assert "- contact_id: 7" in salon_text
    assert "- stylist: Riya" in salon_text
    assert "- booking_id: 99" in salon_text
    assert "- catalog locality: Gachibowli" in salon_text
