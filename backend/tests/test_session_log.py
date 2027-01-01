"""Session log: every response is recorded with its text, tools, latency and cost,
saved in the database, and returned by the Sessions API."""

import asyncio
import uuid

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models  # noqa: F401 - registers all models on Base.metadata
from backend.db.connection import Base
from backend.nodes.filler import LINES
from backend.pipecat.session_cost import LLMUsageCounter, SessionCost, TurnRecord, current_turn, record_tool
from backend.services.session_log_service import SessionLogService


class FakeSTT:
    seconds_sent = 0.0
    seconds_heard = 0.0


@pytest.fixture()
def db(monkeypatch):
    """An in-memory database used by the session log code."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine)
    monkeypatch.setattr("backend.db.connection.SessionLocal", TestSession)
    yield TestSession
    engine.dispose()


def gemini_reply(input_tokens, output_tokens):
    message = AIMessage(
        content="ok",
        usage_metadata={"input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": 0},
        response_metadata={"model_name": "gemini-3.5-flash-lite"},
    )
    return LLMResult(generations=[[ChatGeneration(message=message)]])


def test_turn_record_counts_tokens_tools_and_time():
    turn = TurnRecord(1, "My number is 9876543210", "en-IN", stt_seconds=3.0)
    counter = LLMUsageCounter(session=None, turn=turn)
    run_id = uuid.uuid4()

    async def model_request():
        await counter.on_chat_model_start({}, [], run_id=run_id)
        await asyncio.sleep(0.05)
        await counter.on_llm_end(gemini_reply(3600, 25), run_id=run_id)

    asyncio.run(model_request())
    token = current_turn.set(turn)
    try:
        record_tool("identify_patient", 42, ok=True, arguments={"phone_number": "9876543210", "name": "Raj"})
    finally:
        current_turn.reset(token)
    turn.mark_first_response()
    turn.finish("Thanks Raj. Which doctor?", filler="One moment, I'm looking up your record.")

    data = turn.to_dict()
    assert data["llm_requests"] == 1
    assert (data["llm_input_tokens"], data["llm_output_tokens"]) == (3600, 25)
    assert data["llm_ms"] >= 40  # slept 50 ms; Windows timers can wake a little early
    assert data["tools"] == [
        {"name": "identify_patient", "ms": 42, "ok": True, "arguments": '{"phone_number": "9876543210", "name": "Raj"}'}
    ]
    assert data["tts_characters"] == len("Thanks Raj. Which doctor?") + len("One moment, I'm looking up your record.")
    assert data["stt_seconds"] == 3.0
    assert data["total_rupees"] == pytest.approx(data["llm_rupees"] + data["tts_rupees"] + data["stt_rupees"], abs=1e-3)
    assert 0 <= data["first_response_ms"] <= data["total_ms"]


def test_greeting_costs_nothing():
    turn = TurnRecord(0, "", "en-IN", 0.0, kind="greeting")
    turn.finish("Hello, I'm Mia from City Care Hospital. How can I help you today?")
    data = turn.to_dict()
    assert data["tts_characters"] == 0 and data["total_rupees"] == 0


def test_not_understood_turn_is_labelled():
    turn = TurnRecord(2, "The user may have said something while you were responding...", "en-IN", 0.0)
    assert turn.to_dict()["user_text"] == "(speech not recognized)"


def test_responses_are_saved_and_read_back(db):
    session = SessionCost(stt=FakeSTT())

    async def call():
        await session.start("caller-1")
        greeting = session.new_turn("", "en-IN", kind="greeting")
        greeting.finish("Hello!")
        await session.save_turn(greeting)
        answer = session.new_turn("What are your hours?", "en-IN")
        answer.finish("We are open 8 to 8.")
        await session.save_turn(answer)
        await session.end()

    asyncio.run(call())

    with db() as s:
        service = SessionLogService(s)
        listed = service.list_sessions()
        details = service.get_session(listed[0]["id"])

    assert len(listed) == 1 and listed[0]["turn_count"] == 2
    assert listed[0]["ended_at"]  # end() marked it finished
    assert [t["kind"] for t in details["turns"]] == ["greeting", "answer"]
    assert details["turns"][1]["user_text"] == "What are your hours?"
    assert details["turns"][1]["reply"] == "We are open 8 to 8."


def test_nothing_is_saved_without_start(db):
    session = SessionCost()
    turn = session.new_turn("hi", "en-IN")
    turn.finish("hello")
    asyncio.run(session.save_turn(turn))  # must not fail or wait
    with db() as s:
        assert SessionLogService(s).list_sessions() == []


def test_sessions_api(db, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.db import connection
    from backend.models.user import User
    from backend.services.auth_service import create_access_token

    # Avoid connecting to live Neon DB when pipeline.py runs init_db() at import time.
    monkeypatch.setattr(connection, "init_db", lambda: None)
    from backend.pipecat import pipeline

    with db() as s:
        user = User(
            email="sessions_test@example.com",
            password_hash="hashed",
            full_name="Test Owner",
            hospital_name="Test Clinic",
            created_at="2027-01-01T00:00:00+00:00",
        )
        s.add(user)
        s.commit()
        s.refresh(user)
        token = create_access_token({"id": user.id, "email": user.email})
        service = SessionLogService(s)
        session_id = service.start_session("caller-2", owner_id=user.id)

    client = TestClient(pipeline.runner_app)
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/sessions").status_code == 401
    assert client.get("/api/sessions", headers=headers).json()[0]["id"] == session_id
    assert client.get(f"/api/sessions/{session_id}", headers=headers).json()["turns"] == []
    assert client.get("/api/sessions/99999", headers=headers).status_code == 404


def test_graph_records_a_response_with_its_filler(db, monkeypatch):
    import backend.graph.workflow as workflow
    from backend.nodes import filler

    async def slow_turn(state, config):
        filler.say_for_tool("list_available_slots", "en-IN")
        record_tool("list_available_slots", 30, ok=True, arguments={"doctor_id": 3, "date": "2026-12-21"})
        await asyncio.sleep(0.2)
        return {"output": "Dr. Priya Nair is a cardiologist."}

    monkeypatch.setattr(workflow.app, "ainvoke", slow_turn)
    session = SessionCost(stt=FakeSTT())
    graph = workflow.VoiceGraph(session=session)

    async def run():
        await session.start("caller-3")
        pieces = [piece async for piece in graph.astream({"input": "Who is Dr. Nair?"})]
        session.first_audio_out()  # text to speech plays the answer
        await session.wait_for_saves()
        return pieces

    pieces = asyncio.run(run())
    plain_lines = [line for line in LINES["en-IN"]["availability"] if "{doctor}" not in line]
    assert pieces[0].strip() in plain_lines and pieces[1:] == ["Dr. Priya Nair is a cardiologist."]

    with db() as s:
        service = SessionLogService(s)
        turn = service.get_session(service.list_sessions()[0]["id"])["turns"][0]
    assert turn["user_text"] == "Who is Dr. Nair?"
    assert turn["filler"] in plain_lines  # saved with the response, and counted as text to speech characters
    assert turn["tools"][0]["name"] == "list_available_slots"
    assert turn["first_response_ms"] < 150 <= turn["total_ms"]  # filler came first


def test_every_step_of_a_response_is_timed(monkeypatch):
    """caller stops -> STT -> transcript -> turn detection -> agent -> first text -> TTS -> first audio"""
    clock = {"now": 100.0}
    monkeypatch.setattr("backend.pipecat.session_cost.time.perf_counter", lambda: clock["now"])

    class TimedSTT:
        seconds_sent = 2.5
        transcript_characters = 27
        sentence_start = 98.5  # the caller started speaking
        last_speech_end = 100.0  # the caller stopped speaking
        last_transcript_at = 100.9  # STT took 0.9 s

    stt = TimedSTT()
    session = SessionCost(stt=stt)
    clock["now"] = 101.2  # pipecat's turn detection took 0.3 s more
    turn = session.new_turn("What are your opening hours?", "en-IN")

    clock["now"] = 102.0  # the model + tools took 0.8 s before the first words
    session.first_text_sent(turn)
    clock["now"] = 102.3  # text to speech took 0.3 s for the first audio
    session.first_audio_out()
    clock["now"] = 102.5
    turn.finish("We are open 8 to 8.")

    data = turn.to_dict()
    assert data["stt_ms"] == 900
    assert data["turn_wait_ms"] == 300
    assert data["first_response_ms"] == 800
    assert data["tts_ms"] == 300
    assert data["end_to_end_ms"] == 2300  # 100.0 -> 102.3
    assert data["speech_start_to_audio_ms"] == 3800  # 98.5 -> 102.3
    assert stt.sentence_start is None  # taken: the next sentence gets its own start
    assert data["total_ms"] == 1300
    assert data["stt_seconds"] == 2.5 and data["stt_characters"] == 27


def test_steps_from_an_old_sentence_are_not_used(monkeypatch):
    clock = {"now": 500.0}
    monkeypatch.setattr("backend.pipecat.session_cost.time.perf_counter", lambda: clock["now"])

    class OldSTT:
        seconds_sent = 0.0
        last_speech_end = 100.0  # minutes ago: belongs to another sentence
        last_transcript_at = 101.0

    turn = SessionCost(stt=OldSTT()).new_turn("(speech not recognized)", "en-IN")
    turn.finish("Could you repeat that?")
    data = turn.to_dict()
    assert data["stt_ms"] is None and data["end_to_end_ms"] is None and data["turn_wait_ms"] is None


def test_session_details_include_average_latency(db):
    with db() as s:
        service = SessionLogService(s)
        session_id = service.start_session("caller-4")
        base = {name: 0 for name in ("llm_requests", "llm_input_tokens", "llm_cached_tokens", "llm_output_tokens", "tts_characters", "stt_characters")}
        base |= {"llm_rupees": 0.0, "tts_rupees": 0.0, "stt_seconds": 0.0, "stt_rupees": 0.0, "total_rupees": 0.0}
        base |= {"user_text": "", "language": "en-IN", "filler": "", "reply": "", "tools": [], "models": []}
        times = {"stt_ms": None, "turn_wait_ms": None, "first_response_ms": 0, "llm_ms": 0, "tools_ms": 0, "tts_ms": None,
                 "speech_start_to_audio_ms": None, "llm_ttft_ms": None}
        service.add_turn(session_id, {**base, **times, "number": 0, "kind": "greeting", "end_to_end_ms": None, "total_ms": 0})
        service.add_turn(session_id, {**base, **times, "number": 1, "kind": "answer", "end_to_end_ms": 2000, "total_ms": 1500, "llm_ms": 1000, "llm_ttft_ms": 600})
        service.add_turn(session_id, {**base, **times, "number": 2, "kind": "answer", "end_to_end_ms": 3000, "total_ms": 2500, "llm_ms": 2000, "llm_ttft_ms": 800})
        details = service.get_session(session_id)

    assert details["average_latency_ms"]["end_to_end_ms"] == 2500
    assert details["average_latency_ms"]["llm_ttft_ms"] == 700
    assert details["average_latency_ms"]["llm_ms"] == 1500  # the greeting is not counted
    assert details["average_latency_ms"]["tts_ms"] is None  # never measured


def test_new_columns_are_added_to_an_old_table(monkeypatch):
    """add_missing_columns() upgrades a table created before a column existed."""
    from sqlalchemy import inspect, text

    import backend.db.connection as connection

    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    with engine.begin() as c:
        c.execute(text("CREATE TABLE session_turns (id INTEGER PRIMARY KEY, session_id INTEGER, number INTEGER)"))
    monkeypatch.setattr(connection, "engine", engine)
    connection.add_missing_columns()
    columns = {col["name"] for col in inspect(engine).get_columns("session_turns")}
    assert {"end_to_end_ms", "speech_start_to_audio_ms", "llm_ttft_ms", "stt_ms", "tts_ms", "tools_ms", "stt_characters"} <= columns
