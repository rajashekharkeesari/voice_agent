"""Phase 1 multi-tenant isolation tests: caches, CallContext, tokens, and service scoping."""

import asyncio
from datetime import date, datetime
from unittest.mock import patch

from langchain_core.tools import StructuredTool
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.agents import directory
from backend.db.connection import Base
from backend.models.agent_profile import AgentProfile
from backend.models.appointments import Appointment
from backend.models.callback_request import CallbackRequest
from backend.models.channel_number import ChannelNumber
from backend.models.departments import Department
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor
from backend.models.patients import Patient
from backend.models.user import User
from backend.models.voice_session import VoiceSession
from backend.nodes import agent_runner, tool_memory
from backend.services import custom_tools_service, dashboard_service, knowledge_service
from backend.services.session_log_service import SessionLogService
from backend.services.tenant_context import (
    CallContext,
    current_call_context,
    resolve_agent_by_number,
    sign_agent_token,
    verify_agent_token,
)


def _sqlite_session_factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    class _Ctx:
        def __enter__(self):
            self.db = Session()
            return self.db

        def __exit__(self, *args):
            self.db.close()

    return Session, _Ctx


def test_tool_memory_shared_cache_isolated_by_tenant():
    tool_memory.clear_shared_cache()
    args = {"doctor_id": 1, "date": "2027-01-10"}

    tool_memory.remember("call-a", "list_available_slots", args, {"slots": ["A-09:00"]}, owner_id=1, agent_id=10)
    tool_memory.remember("call-b", "list_available_slots", args, {"slots": ["B-11:00"]}, owner_id=2, agent_id=20)

    assert tool_memory.recall("new-call-a", "list_available_slots", args, owner_id=1, agent_id=10) == {"slots": ["A-09:00"]}
    assert tool_memory.recall("new-call-b", "list_available_slots", args, owner_id=2, agent_id=20) == {"slots": ["B-11:00"]}
    assert tool_memory.recall("new-call-c", "list_available_slots", args, owner_id=3, agent_id=30) is None

    # Invalidating tenant 1 must NOT evict tenant 2.
    tool_memory.forget_changed("call-a", "book_appointment", owner_id=1, agent_id=10)
    assert tool_memory.recall("new-call-a", "list_available_slots", args, owner_id=1, agent_id=10) is None
    assert tool_memory.recall("new-call-b", "list_available_slots", args, owner_id=2, agent_id=20) == {"slots": ["B-11:00"]}
    tool_memory.clear_shared_cache()


def test_directory_cache_isolated_by_owner():
    Session, Ctx = _sqlite_session_factory()
    with Session() as db:
        u1 = User(email="a@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
        u2 = User(email="b@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
        db.add_all([u1, u2])
        db.flush()
        d1 = Department(name="Cardiology", owner_id=u1.id)
        d2 = Department(name="Dermatology", owner_id=u2.id)
        db.add_all([d1, d2])
        db.flush()
        db.add_all([
            Doctor(name="Dr. Alpha", department_id=d1.id, owner_id=u1.id),
            Doctor(name="Dr. Beta", department_id=d2.id, owner_id=u2.id),
        ])
        db.commit()
        oid1, oid2 = u1.id, u2.id

    directory.invalidate_directory_cache()
    with patch("backend.agents.directory.get_session", side_effect=Ctx):
        text1 = directory.get_directory(owner_id=oid1)
        text2 = directory.get_directory(owner_id=oid2)
        assert "Dr. Alpha" in text1 and "Dr. Beta" not in text1
        assert "Dr. Beta" in text2 and "Dr. Alpha" not in text2

        # Invalidating tenant 1 keeps tenant 2 cached.
        directory.invalidate_directory_cache(owner_id=oid1)
        assert oid1 not in directory._caches
        assert oid2 in directory._caches
    directory.invalidate_directory_cache()


def test_custom_tools_version_isolated_per_agent():
    custom_tools_service._tools_versions.clear()
    custom_tools_service.invalidate_custom_tools_cache(agent_id=101)
    assert custom_tools_service.get_custom_tools_version(101) == 1
    assert custom_tools_service.get_custom_tools_version(202) == 0


def test_activate_agent_does_not_affect_other_owner():
    Session, Ctx = _sqlite_session_factory()
    with Session() as db:
        u1 = User(email="u1@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
        u2 = User(email="u2@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
        db.add_all([u1, u2])
        db.commit()
        oid1, oid2 = u1.id, u2.id

    knowledge_service.invalidate_agent_cache()
    with patch("backend.services.knowledge_service.get_session", side_effect=Ctx):
        a1 = knowledge_service.create_agent(business_name="Hosp A", agent_name="Maya", owner_id=oid1, activate=True)
        b1 = knowledge_service.create_agent(business_name="Salon B", agent_name="Riya", owner_id=oid2, activate=True)
        assert knowledge_service.get_active_agent(owner_id=oid1)["id"] == a1["id"]
        assert knowledge_service.get_active_agent(owner_id=oid2)["id"] == b1["id"]
        # Cross-tenant activate returns None and changes nothing.
        assert knowledge_service.activate_agent(a1["id"], owner_id=oid2) is None
        assert knowledge_service.get_owned_agent(oid2, a1["id"]) is None
    knowledge_service.invalidate_agent_cache()


def test_agent_token_and_channel_number_resolution():
    tok = sign_agent_token(agent_id=12, owner_id=7)
    assert verify_agent_token(tok) == (7, 12)
    assert verify_agent_token(tok + "tampered") is None

    Session, Ctx = _sqlite_session_factory()
    with Session() as db:
        u = User(email="c@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
        db.add(u)
        db.flush()
        ag = AgentProfile(owner_id=u.id, business_name="Apex Homes", agent_name="Tara", business_type="real_estate", created_at="2027-01-01T00:00:00+00:00")
        db.add(ag)
        db.flush()
        db.add(ChannelNumber(owner_id=u.id, agent_id=ag.id, channel="sip", number="919876543210", created_at="2027-01-01T00:00:00+00:00"))
        db.commit()
        expected_id = ag.id

    with patch("backend.services.tenant_context.get_session", side_effect=Ctx):
        found = resolve_agent_by_number("sip", "+91 98765-43210")
        assert found is not None and found["id"] == expected_id
        assert resolve_agent_by_number("sip", "+91 90000-00000") is None


def test_tool_wrapper_overrides_spoofed_owner_and_agent_id():
    seen = {}

    async def fake_tool(owner_id: int, agent_id: int, note: str = "") -> dict:
        """Test tool that records received tenant identifiers."""
        seen["owner_id"] = owner_id
        seen["agent_id"] = agent_id
        return {"success": True}

    wrapped = agent_runner._with_auto_save(
        StructuredTool.from_function(coroutine=fake_tool, name="fake_tool"),
        thread_id="t-1",
        language="en-IN",
    )
    token = current_call_context.set(CallContext(owner_id=42, agent_id=99))
    try:
        asyncio.run(wrapped.ainvoke({"owner_id": 1, "agent_id": 2, "note": "hi"}))
    finally:
        current_call_context.reset(token)
    assert seen == {"owner_id": 42, "agent_id": 99}


def test_dashboard_and_session_scoping_blocks_cross_tenant():
    Session, Ctx = _sqlite_session_factory()
    with Session() as db:
        u1 = User(email="o1@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
        u2 = User(email="o2@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
        db.add_all([u1, u2])
        db.flush()
        dept1 = Department(name="ENT", owner_id=u1.id)
        db.add(dept1)
        db.flush()
        doc1 = Doctor(name="Dr. One", department_id=dept1.id, owner_id=u1.id)
        pat1 = Patient(name="Pat One", age=30, phone_number="9999999999", owner_id=u1.id)
        db.add_all([doc1, pat1])
        db.flush()
        slot1 = DoctorSlot(
            doctor_id=doc1.id,
            date=date(2027, 1, 5),
            start_time=datetime(2027, 1, 5, 10, 0).time(),
            end_time=datetime(2027, 1, 5, 10, 30).time(),
            status="booked",
        )
        db.add(slot1)
        db.flush()
        appt1 = Appointment(owner_id=u1.id, patient_id=pat1.id, doctor_id=doc1.id, appointment_date=datetime(2027, 1, 5, 10, 0), slot_id=slot1.id, status="Scheduled")
        cb1 = CallbackRequest(owner_id=u1.id, name="Caller One", phone_number="9999999999", status="pending", created_at="2027-01-01T00:00:00+00:00")
        vs1 = VoiceSession(owner_id=u1.id, caller_id="c1", started_at="2027-01-01T00:00:00+00:00", total_rupees=1.5)
        db.add_all([appt1, cb1, vs1])
        db.commit()
        oid1, oid2, aid1, cbid1, vsid1, did1 = u1.id, u2.id, appt1.id, cb1.id, vs1.id, doc1.id

    with patch("backend.services.dashboard_service.get_session", side_effect=Ctx):
        assert dashboard_service.get_overview(owner_id=oid1)["scheduled_bookings"] == 1
        assert dashboard_service.get_overview(owner_id=oid2)["scheduled_bookings"] == 0
        assert dashboard_service.count_bookings(owner_id=oid2) == 0
        assert dashboard_service.cancel_booking(aid1, owner_id=oid2) is None
        assert dashboard_service.update_callback_status(cbid1, "completed", owner_id=oid2) is None
        assert dashboard_service.update_doctor(did1, name="Hacked", owner_id=oid2) is None
        assert dashboard_service.delete_doctor(did1, owner_id=oid2) is False

    with Session() as db:
        svc = SessionLogService(db)
        assert svc.count_sessions(owner_id=oid1) == 1
        assert svc.count_sessions(owner_id=oid2) == 0
        assert svc.get_session(vsid1, owner_id=oid2) is None
        assert svc.get_session(vsid1, owner_id=oid1) is not None
