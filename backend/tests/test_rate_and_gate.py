"""Tests for the speech gate, the rate-limit guard, per-request fallback,
auto-saved tool results and spoken-reply cleanup."""

import asyncio
import time

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import Runnable
from langchain_core.tools import StructuredTool
from langgraph.prebuilt import create_react_agent

from backend.LLM.rate_limit import RateLimitGuard, is_rate_limit_error, wait_seconds
from backend.nodes.agent_runner import clean_reply
from backend.nodes.auto_save import details_from_tool
from backend.pipecat.speech_gate import SpeechGate

CHUNK = 0.032  # seconds, the size of one microphone chunk


# ---------------------------------------------------------------------------
# Speech gate
# ---------------------------------------------------------------------------
def feed(gate, pattern):
    """pattern: one character per chunk, "v" = voice, "." = silence.
    Returns the chunk numbers that were sent, in order."""
    sent = []
    for number, symbol in enumerate(pattern):
        sent += gate.feed(number, CHUNK, has_voice=(symbol == "v"))
    return sent


def test_silence_is_not_sent():
    assert feed(SpeechGate(), "." * 200) == []


def test_speech_is_sent_with_pre_roll_and_tail():
    # At least 0.1 s on each side. With 32 ms chunks that is 4 chunks.
    gate = SpeechGate(pre_roll_secs=0.1, tail_secs=0.1)
    pattern = "." * 10 + "vvvv" + "." * 10
    sent = feed(gate, pattern)
    assert sent == list(range(6, 18))  # 4 chunks before, 4 voice (10-13), 4 after
    assert gate.is_open is False


def test_short_pause_inside_a_sentence_keeps_sending():
    gate = SpeechGate(pre_roll_secs=0.0, tail_secs=0.2)
    pattern = "vvv" + "...." + "vvv"  # 4 silent chunks = 0.128 s < tail
    assert feed(gate, pattern) == list(range(10))


def test_chunks_are_sent_in_order_exactly_once():
    gate = SpeechGate(pre_roll_secs=0.5, tail_secs=1.0)
    pattern = "." * 50 + "v" * 30 + "." * 60 + "v" * 20 + "." * 80
    sent = feed(gate, pattern)
    assert sent == sorted(set(sent))
    assert len(sent) < len(pattern)


# ---------------------------------------------------------------------------
# Rate-limit guard
# ---------------------------------------------------------------------------
GEMINI_429 = (
    "Error calling model 'gemini-3.5-flash-lite' (RESOURCE_EXHAUSTED): 429 RESOURCE_EXHAUSTED. "
    "Please retry in 30.459504706s."
)


def test_every_date_shown_to_the_model_has_its_real_weekday():
    """gpt-oss once said "Friday the thirtieth" for Wednesday 30 December 2026."""
    from datetime import date, datetime

    from backend.services.hospital_clock import day_name

    assert day_name("2026-12-30") == "Wednesday 30 December"
    assert day_name(date(2026, 12, 30)) == day_name(datetime(2026, 12, 30, 10)) == "Wednesday 30 December"
    assert day_name("2026-12-30T10:00:00") == "Wednesday 30 December"
    assert day_name("not a date") == day_name(None) == ""


def test_rate_limit_error_is_recognised():
    assert is_rate_limit_error(GEMINI_429)
    assert wait_seconds(GEMINI_429) == pytest.approx(30.46, abs=0.01)
    assert not is_rate_limit_error("Connection refused")
    assert wait_seconds("429 with no wait time") == 60.0


def test_a_groq_rate_limit_and_its_wait_time_are_recognised():
    groq_429 = (
        "Error code: 429 - {'error': {'message': 'Rate limit reached for model `openai/gpt-oss-120b` "
        "on tokens per minute (TPM): Limit 8000, Used 7900. Please try again in 7.66s.', 'type': 'tokens'}}"
    )
    assert is_rate_limit_error(groq_429)
    assert wait_seconds(groq_429) == pytest.approx(7.66)
    assert wait_seconds("Please try again in 1m2.5s.") == pytest.approx(62.5)


def test_guard_blocks_after_the_requests_per_minute():
    guard = RateLimitGuard(requests_per_minute=3)
    for _ in range(2):
        guard.on_chat_model_start({}, [])
    assert guard.is_available()
    guard.on_chat_model_start({}, [])
    assert not guard.is_available()


def test_guard_forgets_requests_older_than_a_minute():
    guard = RateLimitGuard(requests_per_minute=1)
    guard._request_times.append(time.monotonic() - 61)
    assert guard.is_available()


def test_guard_blocks_after_a_429_for_the_wait_time():
    guard = RateLimitGuard(requests_per_minute=0)  # no own limit
    guard.on_llm_error(Exception(GEMINI_429))
    assert not guard.is_available()
    guard._blocked_until = time.monotonic() - 1  # wait time has passed
    assert guard.is_available()


def test_guard_ignores_other_errors():
    guard = RateLimitGuard()
    guard.on_llm_error(Exception("Connection refused"))
    assert guard.is_available()


# ---------------------------------------------------------------------------
# Per-request fallback: a tool that already ran is not run again
# ---------------------------------------------------------------------------
class ToolModel(GenericFakeChatModel):
    """Fake chat model that accepts tools.

    The return annotation matters: with_fallbacks only passes bind_tools on to the
    fallback model when the method says it returns a Runnable (real models do).
    """

    def bind_tools(self, tools, **kwargs) -> Runnable:
        return self


class FailsOnSecondCall(ToolModel):
    """First request asks to book; the second one fails with a 429."""

    calls: int = 0

    def _generate(self, *args, **kwargs):
        self.calls += 1
        if self.calls > 1:
            raise RuntimeError(GEMINI_429)
        return super()._generate(*args, **kwargs)


def test_failed_request_is_retried_on_fallback_without_repeating_tools():
    bookings = []

    async def book_appointment(slot_id: int):
        """Book a slot."""
        bookings.append(slot_id)
        return {"success": True}

    tool = StructuredTool.from_function(coroutine=book_appointment, name="book_appointment")
    ask_to_book = AIMessage(content="", tool_calls=[{"name": "book_appointment", "args": {"slot_id": 7}, "id": "1"}])
    primary = FailsOnSecondCall(messages=iter([ask_to_book]))
    fallback = ToolModel(messages=iter([AIMessage(content="Your appointment is booked.")]))

    agent = create_react_agent(model=primary.with_fallbacks([fallback]), tools=[tool])
    result = asyncio.run(agent.ainvoke({"messages": [HumanMessage(content="yes, book it")]}))

    assert bookings == [7]  # booked once, not twice
    assert result["messages"][-1].content == "Your appointment is booked."


# ---------------------------------------------------------------------------
# Auto-saved tool results
# ---------------------------------------------------------------------------
PATIENT = {"id": 1, "name": "Raj Kumar", "age": 34, "phone_number": "9876543210"}


def test_identified_patient_is_saved():
    details = details_from_tool("identify_patient", {}, {"found": True, "patient": PATIENT})
    assert details == {
        "patient_id": 1,
        "patient_name": "Raj Kumar",
        "patient_phone_number": "9876543210",
        "existing_patient": "yes",
    }


def test_not_found_patient_is_not_saved():
    assert details_from_tool("identify_patient", {}, {"found": False, "reason": "no_phone_match"}) == {}


def test_doctor_is_saved_only_when_the_match_is_certain():
    one = {"success": True, "doctors": [{"id": 3, "name": "Dr. Priya Nair"}]}
    two = {"success": True, "doctors": [{"id": 3, "name": "A"}, {"id": 4, "name": "B"}]}
    assert details_from_tool("find_doctor_by_name", {}, one) == {"doctor_id": 3, "doctor_name": "Dr. Priya Nair"}
    assert details_from_tool("find_doctor_by_name", {}, two) == {}


def test_slot_search_saves_doctor_and_date():
    details = details_from_tool("list_available_slots", {"doctor_id": 3, "date": "2026-12-21"}, {"success": True})
    assert details["doctor_id"] == 3 and details["preferred_date"] == "2026-12-21"
    assert details["offered"] == "no free times for doctor_id 3 on Monday 21 December (2026-12-21)"  # an empty search is remembered too


def test_successful_booking_finishes_the_flow():
    result = {
        "success": True,
        "appointment": {"id": 9, "slot_id": 18, "appointment_date": "2026-12-21T10:00:00"},
    }
    details = details_from_tool("book_appointment", {}, result)
    assert details["stage"] == "done" and details["appointment_id"] == 9
    assert details["preferred_date"] == "2026-12-21"


def test_failed_booking_keeps_the_flow_open():
    assert details_from_tool("book_appointment", {}, {"success": False, "message": "taken"}) == {}


def test_json_text_results_are_understood():
    assert details_from_tool("cancel_appointment", {"appointment_id": 5}, '{"success": true}')["stage"] == "done"


# ---------------------------------------------------------------------------
# Spoken reply cleanup
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("/update_call_state So that's Doctor Nair at 10, right?", "So that's Doctor Nair at 10, right?"),
        (". What date would you like?", "What date would you like?"),
        ("update_call_state(stage='done') Done!", "Done!"),
        ("Your doctor is Dr. Nair.", "Your doctor is Dr. Nair."),
    ],
)
def test_tool_names_are_not_spoken(raw, expected):
    assert clean_reply(raw, ["update_call_state", "book_appointment"]) == expected


def test_a_date_and_ids_are_not_read_aloud():
    from backend.nodes.agent_runner import clean_reply
    assert clean_reply("Dr. Nair (4) is free on 2026-12-26.", []) == "Dr. Nair is free on Saturday the 26th."
    assert clean_reply("Your appointment ID 20 is cancelled, slot_id 366.", []) == "Your appointment is cancelled,."
    assert clean_reply("Your number is 9392523393.", []) == "Your number is 9 3 9 2 5 2 3 3 9 3."
    assert clean_reply("On 2026-12-11 and 2026-12-22.", []) == "On Friday the 11th and Tuesday the 22nd."


def test_a_full_day_remembers_the_next_day_that_was_offered():
    from backend.nodes.auto_save import details_from_tool
    result = {
        "success": True,
        "slots": [],
        "next_free_date": "2026-12-29",
        "next_free_slots": [{"slot_id": 7, "start_time": "09:00:00"}],
    }
    details = details_from_tool("list_available_slots", {"doctor_id": 1, "date": "2026-12-26"}, result)
    assert details["preferred_date"] == "2026-12-29"
    assert details["offered"] == "free times of doctor_id 1 on Tuesday 29 December (2026-12-29): 09:00 = slot_id 7"


def test_the_patient_name_is_recorded_in_one_english_spelling():
    from backend.nodes.auto_save import details_from_tool
    patient = {"id": 5, "name": "केसरी राजा शेखर", "phone_number": "9392523393"}
    details = details_from_tool("identify_patient", {}, {"found": True, "patient": patient})
    assert details["patient_name"] == "Kesari Raja Shekhar"


def test_the_prompt_asks_for_full_names():
    from backend.agents.prompts import build_supervisor_prompt
    prompt = build_supervisor_prompt("t-names", call_state=None, language="en-IN", directory="")
    assert "Always use full names" in prompt and "never only the first name" in prompt
    assert "first name" not in prompt.replace("never only the first name", "")
