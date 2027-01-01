"""The record of the call (patient, reason, doctor, date, booking result...) lives in HospitalState."""

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models  # noqa: F401 - registers all models on Base.metadata
from backend.db.connection import Base
from backend.models.call_state import CallState
from backend.nodes import call_details
from backend.nodes.auto_save import save_tool_result
from backend.nodes.call_details import collecting, from_state, record
from backend.nodes.conditional_node import route_for
from backend.nodes.turn_state import ends_flow, reason_from
from backend.services.call_state_service import CALL_STATE_FIELDS, CallStateService
from backend.states.call_state import CallState as CallStateSchema


@pytest.fixture()
def call_db(monkeypatch):
    """The call-state table in memory, so no test touches the real database."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine)
    monkeypatch.setattr("backend.db.connection.SessionLocal", TestSession)
    yield TestSession
    engine.dispose()


def saved_copy(call_db, thread_id) -> dict:
    db = call_db()
    try:
        return CallStateService(db).get(thread_id)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# The fields are in HospitalState
# ---------------------------------------------------------------------------
def test_hospital_state_has_every_field_of_the_call_record():
    legacy_to_neutral = {
        "patient_id": "contact_id",
        "patient_name": "contact_name",
        "patient_phone_number": "contact_phone_number",
        "existing_patient": "existing_contact",
        "doctor_id": "resource_id",
        "doctor_name": "resource_name",
        "appointment_id": "booking_id",
        "upcoming_appointments": "upcoming_bookings",
    }
    missing = [
        name for name in CALL_STATE_FIELDS
        if legacy_to_neutral.get(name, name) not in CallStateSchema.model_fields
    ]
    assert not missing, f"fields of the call record that CallState lacks: {missing}"
    for name in (
        "contact_id", "contact_name", "reason_for_call", "booking_status",
        "resource_name", "preferred_date", "call_type", "stage", "language",
        "booking_id", "offered", "slots",
    ):
        assert name in CallStateSchema.model_fields


def test_a_new_call_starts_with_an_empty_record():
    state = CallStateSchema()
    assert state.patient_id is None and state.patient_name == "" and state.booking_status == ""
    assert state.language == "en-IN" and state.call_type == "" and state.stage == ""


def test_the_prompt_gets_the_record_from_the_state():
    state = CallStateSchema(patient_name="Raj Kumar", patient_id=7, call_type="book", booking_status="booked: Dr. Nair")
    record_for_prompt = from_state(state)
    assert record_for_prompt["patient_name"] == "Raj Kumar" and record_for_prompt["patient_id"] == 7
    assert set(record_for_prompt) == set(CALL_STATE_FIELDS)


# ---------------------------------------------------------------------------
# record(): the node gets it, and the database keeps a copy
# ---------------------------------------------------------------------------
def has_a_row(call_db, thread_id) -> bool:
    """Is there a call_states row for this call? (A direct query: the graph test below makes
    CallStateService.find raise, to prove the nodes never read the database.)"""
    db = call_db()
    try:
        return db.query(CallState).filter(CallState.thread_id == thread_id).first() is not None
    finally:
        db.close()


def test_record_hands_the_details_to_the_running_node_and_does_not_touch_the_database(call_db):
    with collecting() as learned:
        record({"patient_name": "Raj Kumar", "patient_id": 7, "doctor_name": ""})
        record({"call_type": "book"})
    assert learned == {"patient_name": "Raj Kumar", "patient_id": 7, "call_type": "book"}  # empty values are dropped
    assert not has_a_row(call_db, "t-record")  # memory only: the database is written later


def test_record_ignores_names_that_are_not_part_of_the_record():
    with collecting() as learned:
        record({"favourite_colour": "blue", "stage": "done"})
    assert learned == {"stage": "done"}


def test_record_outside_a_turn_is_harmless():
    assert record({"stage": "in_progress"}) == {"stage": "in_progress"}  # no node is collecting: must not fail


def test_persist_and_save_record_write_the_database(call_db):
    call_details.persist("t-persist", {"booking_status": "booked: Dr. Test", "stage": "done"})
    assert saved_copy(call_db, "t-persist")["booking_status"] == "booked: Dr. Test"

    whole = {"patient_name": "Raj Kumar", "language": "te-IN", "reason_for_call": "toothache", "handled": True, "output": "x"}
    call_details.save_record("t-final", whole)  # the end of the call: the record, not the conversation
    copy = saved_copy(call_db, "t-final")
    assert copy["patient_name"] == "Raj Kumar" and copy["language"] == "te-IN" and copy["reason_for_call"] == "toothache"


def test_a_database_problem_does_not_break_the_turn(monkeypatch):
    def broken():
        raise RuntimeError("database is down")

    monkeypatch.setattr(call_details, "get_session", broken)
    call_details.persist("t-record", {"stage": "done"})  # logs a warning, never raises
    call_details.save_record("t-record", {"stage": "done"})


def test_two_turns_collect_separately():
    with collecting() as first:
        record_in_memory = {"stage": "done"}
        first.update(record_in_memory)
    with collecting() as second:
        pass
    assert second == {} and first == {"stage": "done"}


def test_a_tool_result_reaches_the_node_through_auto_save(call_db):
    patient = {"id": 5, "name": "Raj Kumar", "phone_number": "9876543210", "age": 30}
    with collecting() as learned:
        save_tool_result("t-tool", "identify_patient", {}, {"found": True, "patient": patient})
    assert learned["patient_id"] == 5 and learned["patient_name"] == "Raj Kumar"
    assert learned["patient_phone_number"] == "9876543210" and learned["existing_patient"] == "yes"


def test_the_booking_result_is_recorded_in_words(call_db, monkeypatch):
    from backend.nodes import auto_save

    monkeypatch.setattr(auto_save, "doctor_name", lambda doctor_id: "Dr. Priya Nair")
    booked = {"success": True, "appointment": {"id": 17, "doctor_id": 3, "slot_id": 366, "appointment_date": "2026-12-24T09:00:00"}}
    with collecting() as learned:
        save_tool_result("t-book", "book_appointment", {}, booked)
        save_tool_result("t-book", "cancel_appointment", {"appointment_id": 17}, {"success": True})
    assert learned["booking_status"] == "cancelled: appointment_id 17"  # the latest result wins
    assert learned["doctor_name"] == "Dr. Priya Nair" and learned["stage"] == "done"
    with collecting() as only_booked:
        save_tool_result("t-book", "book_appointment", {}, booked)
    assert only_booked["booking_status"] == "booked: Dr. Priya Nair on Thursday 24 December, 2026-12-24 09:00 (appointment_id 17)"
    assert only_booked["preferred_date"] == "2026-12-24" and only_booked["appointment_id"] == 17


# ---------------------------------------------------------------------------
# What the code works out by itself
# ---------------------------------------------------------------------------
def turn(text, **fields):
    return SimpleNamespace(input=text, language=fields.pop("language", "en-IN"), call_type="", stage="", reason_for_call="", **fields)


def test_a_new_request_starts_a_flow_and_becomes_the_reason():
    route, details = route_for(turn("I want to cancel my appointment please"))
    assert route == "appointment"
    assert details["call_type"] == "cancel" and details["stage"] == "in_progress"
    assert details["reason_for_call"] == "I want to cancel my appointment please"
    assert details["language"] == "en-IN"


def test_the_language_is_recorded_every_turn():
    assert route_for(turn("నమస్కారం, నాకు డాక్టర్ కావాలి", language="te-IN"))[1]["language"] == "te-IN"


def test_the_reason_is_kept_once_it_is_known():
    state = turn("My knee hurts when I climb stairs")
    state.reason_for_call = "I am feeling severe pain in my tooth."
    assert "reason_for_call" not in route_for(state)[1]  # the first reason stays


def test_a_running_flow_keeps_its_call_type_and_a_dropped_one_ends():
    running = turn("tomorrow at ten")
    running.call_type, running.stage = "book", "in_progress"
    route, details = route_for(running)
    assert route == "appointment" and "call_type" not in details  # nothing to change

    dropped = turn("never mind, that's all")
    dropped.call_type, dropped.stage = "book", "in_progress"
    route, details = route_for(dropped)
    assert details["stage"] == "done" and route == "supervisor"


@pytest.mark.parametrize(
    "said,reason",
    [
        ("I am feeling severe pain in my tooth.", "I am feeling severe pain in my tooth."),
        ("I want to see my appointments.", "I want to see my appointments."),
        ("Hello", ""),
        ("Yes", ""),
        ("Kesari Rajasekhar", ""),  # a name
        ("My number is 9392523393", ""),  # a phone number
        ("nine three nine two five two three three nine three", ""),
        ("Yes please book it for me", ""),
        ("", ""),
    ],
)
def test_the_reason_is_the_first_real_request(said, reason):
    assert reason_from(said) == reason


@pytest.mark.parametrize(
    "said", ["never mind", "Nevermind.", "forget it", "that's all, thank you", "no thanks", "रहने दीजिए", "వదిలేయండి"]
)
def test_these_drop_a_request(said):
    assert ends_flow(said)


@pytest.mark.parametrize("said", ["No", "no, the second one", "yes", "Cancel it", "thank you"])
def test_these_do_not(said):
    assert not ends_flow(said)  # a plain "no" answers a question; it does not end the request


# ---------------------------------------------------------------------------
# The whole graph: the next turn finds the record in the state, with no database read
# ---------------------------------------------------------------------------
def test_the_record_travels_between_turns_in_the_graph_state(monkeypatch, call_db):
    import backend.nodes.appointment_node as appointment_mod
    import backend.nodes.supervisor_node as supervisor_mod
    from backend.graph.workflow import app, compiled_graph

    seen = []

    async def fake_run_turn(prompt, state, thread_id="default", **kwargs):
        seen.append({"patient_id": state.patient_id, "patient_name": state.patient_name, "prompt": prompt})
        if "identify" in state.input:
            save_tool_result(
                thread_id, "identify_patient", {},
                {"found": True, "patient": {"id": 5, "name": "Raj Kumar", "phone_number": "9876543210"}},
            )
        return "ok"

    monkeypatch.setattr(supervisor_mod, "run_turn", fake_run_turn)
    monkeypatch.setattr(appointment_mod, "run_turn", fake_run_turn)

    def no_database_read(self, thread_id):
        raise AssertionError("the nodes must read the record from the graph state, not from the database")

    monkeypatch.setattr(CallStateService, "find", no_database_read)

    thread_id = "record-" + uuid.uuid4().hex[:6]
    config = {"configurable": {"session_id": thread_id}}

    async def run():
        for text in ("please identify me", "hello again"):
            [chunk async for chunk in compiled_graph.astream({"input": text}, config=config)]
        return (await app.aget_state({"configurable": {"thread_id": thread_id}})).values

    values = asyncio.run(run())
    assert seen[0]["patient_id"] is None  # first turn: nothing known yet
    assert seen[1]["patient_id"] == 5 and seen[1]["patient_name"] == "Raj Kumar"  # second turn: from the state
    assert "- patient name: Raj Kumar" in seen[1]["prompt"]  # and the model is shown it
    assert values["contact_phone_number"] == "9876543210" and values["existing_contact"] == "yes"
    # Nothing was written to the database during the call (identifying is not a booking)...
    assert not has_a_row(call_db, thread_id)
    # ...the record is written once, when the call ends.
    asyncio.run(compiled_graph.save_record(thread_id))
    copy = saved_copy(call_db, thread_id)
    assert copy["patient_name"] == "Raj Kumar" and copy["patient_id"] == 5 and copy["language"] == "en-IN"


def test_ending_a_call_with_no_turns_writes_nothing(call_db):
    from backend.graph.workflow import compiled_graph

    thread_id = "record-never-spoke-" + uuid.uuid4().hex[:6]
    asyncio.run(compiled_graph.save_record(thread_id))
    assert not has_a_row(call_db, thread_id)
