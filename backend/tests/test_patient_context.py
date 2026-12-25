"""The patient's upcoming appointments are loaded by the code, so the model needs no lookup tool."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models  # noqa: F401 - registers all models on Base.metadata
from backend.agents.prompts import APPOINTMENT_TOOLS, SUPERVISOR_TOOLS, build_appointment_prompt
from backend.db.connection import Base
from backend.models.appointments import Appointment
from backend.nodes import auto_save, patient_context
from backend.nodes.auto_save import save_tool_result
from backend.nodes.call_details import collecting
from backend.nodes.patient_context import NONE_UPCOMING, context_after, load_upcoming, patient_of, upcoming_text
from backend.services.call_state_service import CallStateService
from backend.services.hospital_clock import hospital_today

PATIENT = {"id": 5, "name": "Raj Kumar", "phone_number": "9876543210", "age": 30}


@pytest.fixture()
def db(monkeypatch):
    """An in-memory database that the code under test reads and writes."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine)
    monkeypatch.setattr("backend.db.connection.SessionLocal", TestSession)
    monkeypatch.setattr(patient_context, "doctor_name", lambda doctor_id: {3: "Dr. Priya Nair", 7: "Dr. Meera Iyer"}.get(doctor_id, ""))
    yield TestSession
    engine.dispose()


def add_appointment(db, patient_id=5, doctor_id=3, days=2, hour=10, status="Scheduled", slot_id=341):
    when = datetime.combine(hospital_today() + timedelta(days=days), datetime.min.time()).replace(hour=hour)
    session = db()
    try:
        row = Appointment(patient_id=patient_id, doctor_id=doctor_id, appointment_date=when, slot_id=slot_id, status=status)
        session.add(row)
        session.commit()
        return row.id, when
    finally:
        session.close()


# ---------------------------------------------------------------------------
# What is loaded
# ---------------------------------------------------------------------------
def test_only_appointments_that_can_still_be_changed_are_loaded(db):
    keep_id, when = add_appointment(db, days=2)
    add_appointment(db, days=3, status="Cancelled")  # cancelled
    add_appointment(db, days=-2)  # in the past
    add_appointment(db, patient_id=6, days=2)  # another patient's: never shown
    details = load_upcoming(5)
    assert details["upcoming_appointments"] == (
        f"appointment_id {keep_id} = Dr. Priya Nair on {when:%A} {when.day} {when:%B}, {when:%Y-%m-%d} 10:00"
    )
    assert details["appointment_id"] == keep_id  # the only one: "cancel it" means this one


def test_two_appointments_are_listed_and_none_is_picked_for_the_caller(db):
    first, _ = add_appointment(db, days=2, hour=9)
    second, _ = add_appointment(db, doctor_id=7, days=4, hour=11, slot_id=437)
    details = load_upcoming(5)
    assert f"appointment_id {first} = Dr. Priya Nair" in details["upcoming_appointments"]
    assert f"appointment_id {second} = Dr. Meera Iyer" in details["upcoming_appointments"]
    assert "appointment_id" not in details  # which one is not known yet: the model asks


def test_no_upcoming_appointment_is_recorded_as_none(db):
    assert load_upcoming(5) == {"upcoming_appointments": NONE_UPCOMING}
    assert upcoming_text([]) == "none"


def test_an_unknown_doctor_still_gets_a_readable_line(db):
    appointment_id, when = add_appointment(db, doctor_id=99)
    assert load_upcoming(5)["upcoming_appointments"].startswith(f"appointment_id {appointment_id} = doctor_id 99 on")


# ---------------------------------------------------------------------------
# When it is loaded
# ---------------------------------------------------------------------------
def test_it_is_loaded_when_the_patient_is_verified_or_registered(db):
    appointment_id, _ = add_appointment(db)
    found = {"found": True, "patient": PATIENT}
    registered = {"success": True, "patient": PATIENT}
    with collecting() as learned:
        save_tool_result("t-ctx", "identify_patient", {}, found)
    assert str(appointment_id) in learned["upcoming_appointments"] and learned["patient_id"] == 5
    with collecting() as learned:
        save_tool_result("t-ctx", "register_patient", {}, registered)
    assert "upcoming_appointments" in learned


def test_it_is_not_loaded_for_a_phone_number_alone_or_a_failed_check(db):
    add_appointment(db)
    for tool, result in (
        ("find_patient_by_phone", {"success": True, "patient": PATIENT}),  # the name has not been checked yet
        ("identify_patient", {"found": False, "reason": "name_mismatch", "patient_on_file": "Someone"}),
        ("find_patient_by_name", {"success": True, "patients": [PATIENT]}),
    ):
        with collecting() as learned:
            save_tool_result("t-ctx", tool, {}, result)
        assert "upcoming_appointments" not in learned, tool  # the appointments are private


def test_the_list_is_read_again_after_a_booking_a_move_and_a_cancellation(db):
    old_id, _ = add_appointment(db, days=2)
    new_id, when = add_appointment(db, days=5, hour=14, slot_id=350)

    booked = {"success": True, "appointment": {"id": new_id, "patient_id": 5, "doctor_id": 3, "slot_id": 350, "appointment_date": when.isoformat()}}
    with collecting() as learned:
        save_tool_result("t-ctx", "book_appointment", {"patient_id": 5}, booked)
    assert str(new_id) in learned["upcoming_appointments"] and str(old_id) in learned["upcoming_appointments"]

    session = db()  # the first appointment is cancelled
    session.get(Appointment, old_id).status = "Cancelled"
    session.commit()
    session.close()
    with collecting() as learned:
        save_tool_result("t-ctx", "cancel_appointment", {"appointment_id": old_id}, {"success": True})  # the patient is found from the appointment
    assert f"appointment_id {old_id} " not in learned["upcoming_appointments"]
    assert f"appointment_id {new_id} " in learned["upcoming_appointments"]
    assert learned["appointment_id"] == new_id  # one left


def test_other_tools_load_nothing(db):
    assert context_after("list_available_slots", {"doctor_id": 3, "date": "2026-12-28"}, {"doctor_id": 3}) == {}
    assert patient_of("cancel_appointment", {"appointment_id": 999}, {}) is None  # no such appointment: nothing to load


# ---------------------------------------------------------------------------
# The database is written when it matters, not on every update
# ---------------------------------------------------------------------------
def saved(db, thread_id):
    session = db()
    try:
        return CallStateService(session).find(thread_id)
    finally:
        session.close()


def test_identifying_a_patient_does_not_write_the_database(db):
    with collecting():
        save_tool_result("t-quiet", "identify_patient", {}, {"found": True, "patient": PATIENT})
    assert saved(db, "t-quiet") is None  # it stays in memory until the call ends


def test_a_booking_is_written_to_the_database_at_once(db, monkeypatch):
    monkeypatch.setattr(auto_save, "doctor_name", lambda doctor_id: "Dr. Priya Nair")
    appointment_id, when = add_appointment(db)
    booked = {"success": True, "appointment": {"id": appointment_id, "doctor_id": 3, "slot_id": 341, "appointment_date": when.isoformat()}}
    with collecting():
        save_tool_result("t-key", "book_appointment", {"patient_id": 5}, booked)
    row = saved(db, "t-key")
    assert row["booking_status"].startswith("booked: Dr. Priya Nair") and row["stage"] == "done"
    assert str(appointment_id) in row["upcoming_appointments"]  # the refreshed list is saved too


# ---------------------------------------------------------------------------
# The model has no lookup tool and is told where the appointments are
# ---------------------------------------------------------------------------
def test_the_model_has_no_appointments_lookup_tool():
    assert "get_patient_appointments" not in APPOINTMENT_TOOLS and "get_patient_appointments" not in SUPERVISOR_TOOLS


def test_the_prompt_shows_the_upcoming_appointments_and_never_asks_for_a_lookup():
    record = {"patient_name": "Raj Kumar", "upcoming_appointments": "appointment_id 16 = Dr. Meera Iyer on 2026-12-26 11:30"}
    prompt = build_appointment_prompt("t1", record)
    assert "patient's upcoming appointments (take appointment ids only from here): appointment_id 16 = Dr. Meera Iyer" in prompt
    assert "get_patient_appointments" not in prompt
    assert "read them from the record" in prompt
    none = build_appointment_prompt("t1", {"upcoming_appointments": "none"})
    assert "upcoming appointments (take appointment ids only from here): none" in none  # "none" is a real answer


def test_a_verified_caller_s_appointments_come_back_with_the_lookup(monkeypatch):
    """The prompt of this turn was made before identify_patient ran, so the model must get the
    appointments in the tool result, or it says "you have no upcoming appointments"."""
    import asyncio

    from langchain_core.tools import StructuredTool

    from backend.nodes import agent_runner

    async def identify_patient(phone_number: str, name: str):
        return {"found": True, "patient": PATIENT}

    upcoming = "appointment_id 23 = Dr. Arjun Mehta on 2026-12-26 09:00"
    saved = {"upcoming_appointments": upcoming, "patient_name": "Raj Kumar Varma"}
    monkeypatch.setattr(agent_runner, "save_tool_result", lambda *args: saved)
    tool = agent_runner._with_auto_save(
        StructuredTool.from_function(coroutine=identify_patient, name="identify_patient", description="Find a patient."), "t-upcoming", "en-IN"
    )
    result = asyncio.run(tool.ainvoke({"phone_number": "9876543210", "name": "Raj Kumar"}))
    assert result["found"] is True and result["upcoming_appointments"] == upcoming
    assert result["patient"]["name"] == "Raj Kumar Varma"  # the spelling of the record, not of the database
