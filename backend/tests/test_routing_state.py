"""State-based ("sticky") routing tests.

The route for a turn depends on what the caller said AND on the saved call
state (call_type + stage), so follow-up turns without keywords stay in the
appointment flow until the agent marks it done or switches call_type.

The graph-level test runs the real LangGraph with a fake LLM turn and an
isolated in-memory call-state DB (no API keys, no MCP server).
"""

import asyncio
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models  # noqa: F401 - registers all models on Base.metadata
from backend.db.connection import Base
from backend.nodes.call_details import record
from backend.nodes.conditional_node import decide_route, detect_call_type
from backend.services.call_state_service import CallStateService


async def compiled_state(thread_id):
    """The record of the call as the LangGraph checkpointer holds it (HospitalState)."""
    from backend.Graph.workflow import app

    snapshot = await app.aget_state({"configurable": {"thread_id": thread_id}})
    return snapshot.values


# ---------------------------------------------------------------------------
# Pure routing rules
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,call_type,stage,expected",
    [
        # Keywords route to appointment regardless of saved state.
        ("I want to book an appointment", "", "", "appointment"),
        ("please cancel it", "other", "done", "appointment"),
        # Follow-ups without keywords stay in a running appointment flow.
        ("Raj, 9876543210", "book", "in_progress", "appointment"),
        ("yes, confirm", "book", "in_progress", "appointment"),
        ("tomorrow at 10", "reschedule", "greeting", "appointment"),
        ("the first one", "cancel", "", "appointment"),
        # Finished or non-appointment flows go back to the supervisor.
        ("thank you", "book", "done", "supervisor"),
        ("what are your hours?", "other", "in_progress", "supervisor"),
        ("what are your hours?", "availability", "", "supervisor"),
        ("Hello", "", "", "supervisor"),
    ],
)
def test_decide_route(text, call_type, stage, expected):
    assert decide_route(text, call_type, stage) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("I want to book an appointment", "book"),
        ("Can I reschedule my visit?", "reschedule"),
        ("move my appointment to Friday", "reschedule"),
        ("please cancel my booking", "cancel"),
        ("what are your hours?", ""),
    ],
)
def test_detect_call_type(text, expected):
    assert detect_call_type(text) == expected


# ---------------------------------------------------------------------------
# Full graph, multi-turn
# ---------------------------------------------------------------------------
@pytest.fixture()
def call_state_db(monkeypatch):
    """Point the graph's call-state reads/writes at an in-memory DB."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,  # one shared connection across threads
    )
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine)
    monkeypatch.setattr("backend.db.connection.SessionLocal", TestSession)
    yield TestSession
    engine.dispose()


def test_graph_routes_follow_call_state(monkeypatch, call_state_db):
    import backend.nodes.appointment_node as appointment_mod
    import backend.nodes.supervisor_node as supervisor_mod
    from backend.Graph.workflow import compiled_graph

    thread_id = "routing-" + uuid.uuid4().hex[:8]

    async def fake_run_turn(prompt, state, thread_id="default", **kwargs):
        """Stand-in for the LLM agent. When a booking goes through, the tool
        wrapper records the details (auto_save does it in the real code)."""
        text = state.input.lower()
        if "Your role: appointments" in prompt:
            if "confirm" in text:
                record({"stage": "done", "booking_status": "booked: Dr. Test"})
            elif "don't want" in text:
                record({"call_type": "other", "stage": "done"})
            return "APPT"
        return "SUP"

    monkeypatch.setattr(supervisor_mod, "run_turn", fake_run_turn)
    monkeypatch.setattr(appointment_mod, "run_turn", fake_run_turn)

    turns = [
        ("Hello", "SUP"),
        ("I want to book an appointment", "APPT"),
        ("Raj, 9876543210", "APPT"),  # no keywords, flow is running
        ("yes, confirm", "APPT"),  # agent marks the flow done
        ("thanks, what are your hours?", "SUP"),
        ("I need to cancel it", "APPT"),  # new flow: cancel
        ("the first one", "APPT"),
        ("actually I don't want to cancel", "APPT"),  # agent switches to other
        ("ok, where are you located?", "SUP"),
    ]

    async def run():
        config = {"configurable": {"session_id": thread_id}}
        replies = []
        for text, _ in turns:
            chunks = [c async for c in compiled_graph.astream({"input": text}, config=config)]
            replies.append("".join(chunks))
        return replies

    replies = asyncio.run(run())
    assert replies == [expected for _, expected in turns]

    # The graph state has the record of the call (the nodes read it from there)...
    in_graph = asyncio.run(compiled_state(thread_id))
    assert in_graph["call_type"] == "other" and in_graph["stage"] == "done"
    assert in_graph["booking_status"] == "booked: Dr. Test"  # kept from an earlier turn
    assert in_graph["reason_for_call"] == "I want to book an appointment"  # the first real request

    # ...and the database gets it once, when the call ends.
    asyncio.run(compiled_graph.save_record(thread_id))
    db = call_state_db()
    try:
        saved = CallStateService(db).get(thread_id)
    finally:
        db.close()
    assert saved["call_type"] == "other"
    assert saved["stage"] == "done"
    assert saved["booking_status"] == "booked: Dr. Test"
