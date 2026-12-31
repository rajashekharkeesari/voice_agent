"""The bot reads a phone number back and asks before booking; the tools refuse to act before the caller says yes."""

import asyncio
import uuid

import pytest
from langchain_core.tools import StructuredTool

from backend.agents.prompts import build_appointment_prompt, build_supervisor_prompt
from backend.nodes import confirmation, filler
from backend.nodes.agent_runner import _with_auto_save
from backend.nodes.confirmation import Confirmations, asked_a_question, is_yes
from backend.services.phone_number import spoken_digits

NUMBER = "9392523393"
READ_BACK = "That is 9 3 9 2 5 2 3 3 9 3. Is that right?"


@pytest.fixture()
def thread():
    """A call id of its own."""
    return "confirm-" + uuid.uuid4().hex[:6]


# ---------------------------------------------------------------------------
# Yes and no
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "said",
    ["Yes", "Yeah.", "yes, please book it", "Okay", "Sure!", "Go ahead", "That's right", "అవును", "हाँ जी", "जी", "సరే", "Correct.",
     "చేయండి", "book చేయండి.", "చెయ్యండి", "You can.", "Please do.", "Right.", "Yes, right.", "Exactly."],
)
def test_these_are_yes(said):
    assert is_yes(said)


@pytest.mark.parametrize(
    "said",
    [
        "No", "No.", "Nope, it's 9392523394", "not that one", "नहीं", "కాదు", "yes no wait",
        "Can you please book an appointment", "My number is 9392523393",
        "Thank you", "", "बुक कर दो", "Book me with Doctor Mehta tomorrow at 10",
        "Not right.", "My right knee hurts since last week",
    ],
)
def test_these_are_not_yes(said):
    assert not is_yes(said)


def test_a_question_is_what_the_bot_ended_with():
    assert asked_a_question("Shall I book it?")
    assert asked_a_question("कौन सा समय चाहिए? ")
    assert asked_a_question("Is that right? (9 3 9 2 5 2 3 3 9 3)")  # digits after the question mark
    assert not asked_a_question("Your appointment is booked.")
    assert not asked_a_question("")


def test_digits_are_found_in_the_read_back():
    assert spoken_digits(READ_BACK) == NUMBER
    assert spoken_digits("nine three nine two five two three three nine three, right?") == NUMBER
    assert spoken_digits("No digits here") == ""


# ---------------------------------------------------------------------------
# Phone number: read back, then yes
# ---------------------------------------------------------------------------
def phone_args(number=NUMBER):
    return {"phone_number": number}


@pytest.mark.parametrize("answer", ["Yes", "Right.", "Exactly, go on", "చేయండి", "हाँ जी", "That's the one"])
def test_whether_the_caller_confirmed_the_number_is_the_models_decision(answer, thread):
    """A word list kept refusing real answers ("Right."). The code does not judge the answer."""
    checks = Confirmations(thread, answer, READ_BACK, caller_texts=[f"Kesari, {NUMBER}", answer])
    assert checks.check("find_patient_by_phone", phone_args()) is None
    assert checks.check("identify_patient", {"phone_number": NUMBER, "name": "Kesari"}) is None


def test_a_doctors_name_is_not_accepted_as_the_patients_name(thread, monkeypatch):
    """The live model searched with the doctor's name from "I want to book with Doctor Ananya Sharma"."""
    monkeypatch.setattr(confirmation, "doctor_names", lambda: ["Dr. Ananya Sharma", "Dr. Rahul Verma"])
    yes = Confirmations(thread, "Yes", READ_BACK)  # the number itself is confirmed
    for name in ("Doctor Ananya Sharma", "Ananya Sharma", "dr. ananya sharma"):
        assert yes.check("identify_patient", {"phone_number": NUMBER, "name": name}) == confirmation.DOCTOR_NAME_USED
    assert yes.check("register_patient", {"name": "Dr Rahul Verma", "age": 30, "phone_number": NUMBER}) == confirmation.DOCTOR_NAME_USED
    # A caller with another name, or a first name that only matches part of a doctor's name, goes through.
    assert yes.check("identify_patient", {"phone_number": NUMBER, "name": "Anand Sharma"}) is None
    assert yes.check("identify_patient", {"phone_number": NUMBER, "name": "Ananya"}) is None


def test_only_a_number_the_caller_said_is_searched(thread):
    """Not a confirmation check: a model once searched digits the caller never said."""
    checks = Confirmations(thread, "Yes", READ_BACK, caller_texts=["My number is 9392523393", "Yes"])
    assert checks.check("find_patient_by_phone", phone_args()) is None
    assert checks.check("find_patient_by_phone", phone_args("9000011111")) == confirmation.PHONE_NOT_SAID


def test_a_number_of_the_wrong_length_is_refused_before_any_search(thread):
    refused = Confirmations(thread, "93925", "").check("find_patient_by_phone", phone_args("93925"))
    assert refused and "5 digits" in refused and "Do not read it back" in refused


# ---------------------------------------------------------------------------
# Booking, moving, cancelling: the model decides when the caller agreed
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("tool", ["book_appointment", "reschedule_appointment", "cancel_appointment"])
@pytest.mark.parametrize("answer", ["Yes, please", "You can.", "Right.", "చేయండి", "हाँ कर दो", "Go for it"])
def test_whether_the_caller_agreed_to_a_change_is_the_models_decision(tool, answer, thread):
    asked = "Dr. Nair tomorrow at 10:00 in the morning. Shall I confirm it?"
    assert Confirmations(thread, answer, asked).check(tool, {}) is None


def test_other_tools_never_wait_for_a_yes(thread):
    nothing = Confirmations(thread, "Which times does he have?", "")
    for tool in ("list_available_slots", "get_patient_appointments", "update_call_state", "find_patient_by_name"):
        assert nothing.check(tool, {"phone_number": NUMBER}) is None


# ---------------------------------------------------------------------------
# The tool wrapper
# ---------------------------------------------------------------------------
def wrapped(confirmations, calls):
    async def book_appointment(patient_id: int, slot_id: int) -> dict:
        """Book a slot."""
        calls.append((patient_id, slot_id))
        return {"success": True}

    tool = StructuredTool.from_function(coroutine=book_appointment, name="book_appointment")
    return _with_auto_save(tool, "t1", "en-IN", confirmations)


def test_a_refused_tool_does_not_run_and_nothing_is_said(thread):
    calls, said = [], []
    speaker, token = filler.start_turn(said.append)
    try:
        not_identified = Confirmations(thread, "Yes", "Shall I book it?", record={"patient_id": None})
        result = asyncio.run(wrapped(not_identified, calls).ainvoke({"patient_id": 5, "slot_id": 341}))
    finally:
        filler.end_turn(token)
    assert calls == []  # nothing was booked
    assert said == []  # and the bot did not say "Booking it now."
    assert result["success"] is False and result["message"] == confirmation.NOT_IDENTIFIED


def test_the_tool_runs_and_says_its_line_after_a_yes(thread):
    calls, said = [], []
    speaker, token = filler.start_turn(said.append)
    try:
        tool = wrapped(Confirmations(thread, "Yes", "Dr. Nair tomorrow at 10:00. Shall I book it?"), calls)
        result = asyncio.run(tool.ainvoke({"patient_id": 5, "slot_id": 341}))
    finally:
        filler.end_turn(token)
    assert calls == [(5, 341)] and result == {"success": True}
    assert len(said) == 1 and said[0] in filler.LINES["en-IN"]["book"]


# ---------------------------------------------------------------------------
# "Your appointment is booked" is not said unless a booking tool ran
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "sentence",
    [
        "Your appointment with Dr. Ananya Sharma on Thursday the 24th at 9:00 AM is confirmed.",
        "I've booked it for you.",
        "Your appointment has been cancelled.",
        "It is rescheduled to Friday.",
        "आपकी अपॉइंटमेंट बुक हो गई है।",
        "మీ అపాయింట్‌మెంట్ రద్దు అయింది.",
    ],
)
def test_these_sentences_claim_the_work_is_done(sentence):
    assert confirmation.looks_like_done_claim(sentence)


@pytest.mark.parametrize(
    "sentence",
    ["Shall I book it?", "Shall I confirm this?", "Dr. Nair is free at 10.", "I'll cancel it once you say yes.", "What is your phone number?"],
)
def test_these_sentences_do_not(sentence):
    assert not confirmation.looks_like_done_claim(sentence)


def test_a_loose_claim_is_held_back_only_when_the_caller_said_yes_and_no_tool_ran(thread):
    asked = "Shall I book Dr. Nair tomorrow at 10:00?"
    claim = "Your appointment is booked."  # loose wording: can also appear when listing appointments
    confirming_turn = Confirmations(thread, "Yes, please.", asked)
    assert confirming_turn.holds_claim(claim)  # said yes, nothing was booked: do not say it
    confirming_turn.action_executed = True
    assert not confirming_turn.holds_claim(claim)  # the tool ran: it may be said
    assert not Confirmations(thread, "Which doctors are free?", "").holds_claim(claim)  # not a confirming turn
    assert not Confirmations(thread, "Yes, please.", "Your record is found.").holds_claim(claim)  # nothing was asked


def test_a_plain_claim_is_held_back_on_any_turn_without_a_tool(thread):
    """The live model said "Your appointment has been cancelled" after "Cancel it." without calling anything."""
    plain = "Your appointment has been cancelled."
    for caller, bot in (("Cancel it.", "Which appointment?"), ("Hello", ""), ("Yes", "Shall I cancel it?")):
        assert Confirmations(thread, caller, bot).holds_claim(plain)
    assert Confirmations(thread, "Hello", "").holds_claim("I've booked it for you.")
    assert Confirmations(thread, "Hello", "").holds_claim("आपकी अपॉइंटमेंट रद्द हो गई है।")
    done = Confirmations(thread, "Yes", "Shall I cancel it?")
    done.action_executed, done.last_action = True, ("cancel_appointment", True)
    assert not done.holds_claim(plain)


def test_the_slot_is_booked_is_not_a_claim_when_explaining_a_taken_time(thread):
    """"That time is already booked" is an explanation, not "I booked it"."""
    assert not Confirmations(thread, "Is 9 free?", "").holds_claim("Sorry, that time is already booked.")


def test_only_a_confirmation_question_counts_for_english_and_any_question_for_hindi_and_telugu():
    from backend.nodes.confirmation import asked_to_confirm

    assert asked_to_confirm("Shall I book it?") and asked_to_confirm("Do you want me to cancel it?")
    assert asked_to_confirm("Is that right? (9 3 9 2 5 2 3 3 9 3)")
    assert not asked_to_confirm("Which time would you like?")
    assert not asked_to_confirm("What is your phone number?")
    assert not asked_to_confirm("Your appointment is booked.")
    assert asked_to_confirm("क्या मैं इसे बुक कर दूँ?") and asked_to_confirm("దీన్ని బుక్ చేయమంటారా?")


def test_the_streamer_does_not_say_a_held_sentence_and_the_reply_ends_with_a_question(thread):
    from backend.nodes.agent_runner import SentenceStreamer

    confirmations = Confirmations(thread, "Yes", "Shall I book it?")
    said = []
    streamer = SentenceStreamer(said.append, [], hold=confirmations.holds_claim)
    streamer.add("Sure. Your appointment is confirmed. Anything else? ")
    reply = streamer.finish()
    assert said == ["Sure. "] and streamer.held is True  # the rest of an untrusted reply is not said either
    assert reply == "Sure."
    assert confirmation.not_done_reply("en-IN").endswith("?")
    assert confirmation.not_done_reply("te-IN") != confirmation.not_done_reply("en-IN")
    assert confirmation.not_done_reply("xx-XX") == confirmation.not_done_reply("en-IN")


def test_a_booking_that_really_ran_is_not_held_back(thread):
    from backend.nodes.agent_runner import SentenceStreamer

    confirmations = Confirmations(thread, "Yes", "Shall I book it?")
    calls = []

    async def book_appointment(patient_id: int, slot_id: int) -> dict:
        """Book a slot."""
        calls.append(slot_id)
        return {"success": True}

    tool = _with_auto_save(StructuredTool.from_function(coroutine=book_appointment, name="book_appointment"), "t1", "en-IN", confirmations)
    asyncio.run(tool.ainvoke({"patient_id": 5, "slot_id": 366}))
    assert calls == [366] and confirmations.action_executed is True

    said = []
    streamer = SentenceStreamer(said.append, [], hold=confirmations.holds_claim)
    streamer.add("Your appointment is booked. ")
    streamer.finish()
    assert said == ["Your appointment is booked. "] and streamer.held is False


def test_a_failed_tool_is_not_shown_as_a_success():
    """Tool results arrive as JSON text; the Sessions view showed a green tick for a failed booking."""
    from backend.nodes.agent_runner import _tool_succeeded

    assert _tool_succeeded('{"success": true, "appointment": {}}')
    assert not _tool_succeeded('{"success": false, "message": "That slot is already booked."}')
    assert not _tool_succeeded({"success": False})
    assert _tool_succeeded('{"found": true}')  # lookups have no "success" field


# ---------------------------------------------------------------------------
# A whole turn: the caller says yes, the model must really call the tool
# ---------------------------------------------------------------------------
def run_a_confirming_turn(monkeypatch, thread, scripted, caller_text="Yes, please."):
    """Run run_turn() with a scripted model. Returns (booked slot ids, sentences spoken, reply, model requests)."""
    from types import SimpleNamespace

    import json

    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
    from langchain_core.runnables import Runnable

    import backend.nodes.agent_runner as agent_runner

    class ScriptedModel(BaseChatModel):
        """Answers with the scripted messages in order, one per request, and streams
        a tool call the way a real model does (GenericFakeChatModel streams none)."""

        script: list
        used: int = 0

        @property
        def _llm_type(self) -> str:
            return "scripted"

        def bind_tools(self, tools, **kwargs) -> Runnable:
            return self

        def _next(self):
            message = self.script[self.used]
            self.used += 1
            return message

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            return ChatResult(generations=[ChatGeneration(message=self._next())])

        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            message = self._next()
            calls = [
                {"name": call["name"], "args": json.dumps(call["args"]), "id": call["id"], "index": number}
                for number, call in enumerate(message.tool_calls)
            ]
            yield ChatGenerationChunk(message=AIMessageChunk(content=message.content, tool_call_chunks=calls))

    booked = []

    async def book_appointment(patient_id: int, slot_id: int) -> dict:
        """Book a slot."""
        booked.append(slot_id)
        return {"success": True, "appointment": {"id": 17, "slot_id": slot_id, "appointment_date": "2026-12-24T09:00:00"}}

    tool = StructuredTool.from_function(coroutine=book_appointment, name="book_appointment")
    model = ScriptedModel(script=scripted)

    async def fake_tools():
        return [tool]

    monkeypatch.setattr(agent_runner, "_load_tools", fake_tools)
    monkeypatch.setattr(agent_runner, "get_agent_model", lambda cached_content=None: model)
    monkeypatch.setattr(agent_runner, "get_prompt_cache", lambda: None)
    monkeypatch.setattr(agent_runner, "save_tool_result", lambda *args: None)  # no database in this test

    state = SimpleNamespace(
        input=caller_text,
        language="en-IN",
        patient_id=5,  # the caller is identified: a booking is only allowed for them
        messages_list=[{"role": "assistant", "content": "Shall I book Dr. Sharma for Thursday the 24th at 9:00?"}],
    )
    spoken = []
    token = agent_runner.token_sink.set(spoken.append)
    try:
        reply = asyncio.run(agent_runner.run_turn("rules\n## Reply language\nlive\n", state, thread, tool_names=("book_appointment",)))
    finally:
        agent_runner.token_sink.reset(token)
    return booked, spoken, reply


def call_the_tool():
    from langchain_core.messages import AIMessage

    return AIMessage(content="", tool_calls=[{"name": "book_appointment", "args": {"patient_id": 5, "slot_id": 366}, "id": "call-1"}])


def test_a_model_that_skips_the_tool_after_a_yes_is_asked_once_more(monkeypatch, thread):
    from langchain_core.messages import AIMessage

    booked, spoken, reply = run_a_confirming_turn(
        monkeypatch,
        thread,
        [
            AIMessage(content="Your appointment is booked."),  # said without calling the tool
            call_the_tool(),  # after the nudge
            AIMessage(content="It is booked for Thursday at nine."),
        ],
    )
    expected = confirmation.ACTION_DONE_REPLIES["book_appointment"]["en-IN"]
    assert booked == [366]  # the booking really happened, once
    assert "".join(spoken).strip() == expected  # deterministic reply, no 2nd LLM call
    assert reply == expected


def test_a_model_that_never_calls_the_tool_ends_with_an_honest_question(monkeypatch, thread):
    from langchain_core.messages import AIMessage

    booked, spoken, reply = run_a_confirming_turn(
        monkeypatch,
        thread,
        [AIMessage(content="Your appointment is booked."), AIMessage(content="All done, it has been booked.")],
    )
    assert booked == []
    said = "".join(spoken)
    assert "booked" not in said and said.strip() == confirmation.not_done_reply("en-IN")
    assert reply == confirmation.not_done_reply("en-IN") and reply.endswith("?")  # so the next yes counts


def test_a_booking_that_went_through_is_announced_even_if_the_model_writes_nothing(monkeypatch, thread):
    """Live: the booking worked, the model's last message was empty, and the caller heard "Could you repeat that?"."""
    from langchain_core.messages import AIMessage

    booked, spoken, reply = run_a_confirming_turn(monkeypatch, thread, [call_the_tool(), AIMessage(content="")])
    assert booked == [366]
    assert "".join(spoken).strip() == confirmation.ACTION_DONE_REPLIES["book_appointment"]["en-IN"]
    assert reply == confirmation.ACTION_DONE_REPLIES["book_appointment"]["en-IN"]


def test_an_action_is_announced_when_the_model_only_asked_before_the_tool(monkeypatch, thread):
    """Live: the model wrote "I'll cancel that as well. Is that correct?" with the tool call, the
    tool worked, and nothing after it. The caller kept saying yes to a cancelled appointment."""
    from langchain_core.messages import AIMessage

    asks = AIMessage(content="I'll book that one as well.", tool_calls=call_the_tool().tool_calls)
    booked, spoken, reply = run_a_confirming_turn(monkeypatch, thread, [asks, AIMessage(content="")])
    assert booked == [366]
    assert reply.endswith(confirmation.ACTION_DONE_REPLIES["book_appointment"]["en-IN"])


def test_a_question_to_the_caller_ends_the_turn_and_its_tool_calls_wait(monkeypatch, thread):
    """Live (gpt-oss): "Your number is 9 3 9 ... Is that correct?" with a search in the same message,
    then "Yes. Thank you, ..." as if the caller had answered. Also "Which doctor would you prefer?"
    with a slot search for a doctor the model picked itself."""
    from langchain_core.messages import AIMessage

    asks = AIMessage(content="Shall I book Dr. Nair on Thursday at nine? Yes.", tool_calls=call_the_tool().tool_calls)
    later = AIMessage(content="Booked for Thursday at nine.")  # must never be reached
    booked, spoken, reply = run_a_confirming_turn(monkeypatch, thread, [asks, later], caller_text="Nine, please.")
    assert booked == []  # the caller has not answered yet
    assert reply == "Shall I book Dr. Nair on Thursday at nine?"  # the made-up "Yes." is not said
    assert "".join(spoken).strip() == reply


def test_a_failed_booking_is_never_told_as_done(thread):
    checks = Confirmations(thread, "Yes", "Shall I book it?")
    checks.action_executed, checks.last_action = True, ("book_appointment", False)  # success=false
    assert checks.holds_claim("Your appointment has been booked.")
    assert not checks.holds_claim("Sorry, that time could not be booked.")
    checks.last_action = ("book_appointment", True)
    assert not checks.holds_claim("Your appointment has been booked.")


def test_a_claim_without_the_tool_is_retried_whatever_the_caller_said(monkeypatch, thread):
    """Not only after a word on the yes list: the claim itself counts as not done."""
    from langchain_core.messages import AIMessage

    booked, spoken, reply = run_a_confirming_turn(
        monkeypatch,
        thread,
        [AIMessage(content="It has been booked."), call_the_tool(), AIMessage(content="Booked for Thursday at nine.")],
        caller_text="Go for it, mate",
    )
    assert booked == [366] and reply == confirmation.ACTION_DONE_REPLIES["book_appointment"]["en-IN"]


def test_a_model_that_says_nothing_after_a_yes_is_asked_once_more(monkeypatch, thread):
    """Live: after "Yes, please." the model produced no text and no tool call."""
    from langchain_core.messages import AIMessage

    booked, spoken, reply = run_a_confirming_turn(
        monkeypatch, thread, [AIMessage(content=""), call_the_tool(), AIMessage(content="It is booked for Thursday at nine.")]
    )
    assert booked == [366] and reply == confirmation.ACTION_DONE_REPLIES["book_appointment"]["en-IN"]


def test_a_model_that_stays_silent_after_a_yes_ends_with_an_honest_question(monkeypatch, thread):
    from langchain_core.messages import AIMessage

    booked, spoken, reply = run_a_confirming_turn(monkeypatch, thread, [AIMessage(content=""), AIMessage(content="")])
    assert booked == [] and reply == confirmation.not_done_reply("en-IN")


@pytest.mark.parametrize("tool", ["book_appointment", "reschedule_appointment", "cancel_appointment"])
def test_every_language_has_the_closing_lines(tool):
    for language in ("en-IN", "hi-IN", "te-IN"):
        done = confirmation.action_reply(tool, True, language)
        assert done and done.endswith("?")
        assert confirmation.action_reply(tool, False, language) != done
    assert confirmation.action_reply(tool, True, "xx-XX") == confirmation.action_reply(tool, True, "en-IN")


def test_a_model_that_calls_the_tool_at_once_is_not_asked_again(monkeypatch, thread):
    from langchain_core.messages import AIMessage

    booked, spoken, reply = run_a_confirming_turn(
        monkeypatch, thread, [call_the_tool(), AIMessage(content="Your appointment is booked for Thursday at nine.")]
    )
    expected = confirmation.ACTION_DONE_REPLIES["book_appointment"]["en-IN"]
    assert booked == [366]
    assert "".join(spoken).strip() == expected


# ---------------------------------------------------------------------------
# Only for the identified caller, and only with a name the caller said
# ---------------------------------------------------------------------------
from backend.nodes.call_details import collecting, record  # noqa: E402

RECORD_OF_RAJ = {"patient_id": 5, "upcoming_appointments": "appointment_id 16 = Dr. Meera Iyer on 2026-12-26 11:30; appointment_id 20 = Dr. Ananya Sharma on 2026-12-28 11:30"}
ASKED = "Shall I cancel it?"


def raj(thread, **overrides):
    return Confirmations(thread, "Yes", ASKED, record={**RECORD_OF_RAJ, **overrides}, caller_texts=["Yes"])


def test_an_earlier_cancellation_does_not_back_a_new_claim(thread):
    """Live: one appointment was cancelled, the bot asked "Shall I cancel the other one?", and
    after "Sure thing, mate" it said "Your second appointment is cancelled" with no tool run."""
    checks = Confirmations(
        thread,
        "Sure thing, mate",
        "Shall I cancel your other appointment with Dr. Kavya Reddy on Saturday the 26th at 10:20?",
        record={**RECORD_OF_RAJ, "booking_status": "cancelled: appointment_id 22"},
        caller_texts=["Sure thing, mate"],
    )
    assert checks.holds_claim("Your second appointment with Dr. Kavya Reddy at 10:20 is cancelled.")


def test_nothing_is_changed_for_a_caller_who_is_not_identified(thread):
    anonymous = raj(thread, patient_id=None, upcoming_appointments="")
    for tool, args in (
        ("cancel_appointment", {"appointment_id": 40}),
        ("reschedule_appointment", {"appointment_id": 40, "new_slot_id": 3}),
        ("book_appointment", {"patient_id": 5, "doctor_id": 1, "slot_id": 3, "appointment_date": "2026-12-28"}),
    ):
        assert anonymous.check(tool, args) == confirmation.NOT_IDENTIFIED


def test_an_invented_appointment_id_is_refused_and_a_real_one_goes_through(thread):
    """Live: the model said "I see you have an upcoming appointment" and tried to cancel number 40, then 123."""
    caller = raj(thread)
    assert caller.check("cancel_appointment", {"appointment_id": 40}) == confirmation.NOT_THEIR_APPOINTMENT
    assert caller.check("cancel_appointment", {"appointment_id": 123}) == confirmation.NOT_THEIR_APPOINTMENT
    assert caller.check("cancel_appointment", {"appointment_id": "nonsense"}) == confirmation.NOT_THEIR_APPOINTMENT
    assert caller.check("cancel_appointment", {"appointment_id": 16}) is None  # in the caller's own list
    assert caller.check("reschedule_appointment", {"appointment_id": 20, "new_slot_id": 9}) is None
    assert raj(thread, upcoming_appointments="none").check("cancel_appointment", {"appointment_id": 16}) == confirmation.NOT_THEIR_APPOINTMENT


def test_a_booking_must_use_the_identified_patients_id(thread):
    caller = raj(thread)
    book = {"doctor_id": 1, "slot_id": 3, "appointment_date": "2026-12-28"}
    assert caller.check("book_appointment", {"patient_id": 6, **book}) == confirmation.NOT_THEIR_PATIENT_ID
    assert caller.check("book_appointment", {"patient_id": 5, **book}) is None
    assert caller.check("book_appointment", {"patient_id": "5", **book}) is None


def test_the_caller_is_found_in_what_this_turn_has_just_learned(thread):
    """Identified and cancelling in the same turn: the state is from before, the turn knows more."""
    not_yet = Confirmations(thread, "Yes", ASKED, record={"patient_id": None, "upcoming_appointments": ""}, caller_texts=["Yes"])
    with collecting():
        record({"patient_id": 5, "upcoming_appointments": "appointment_id 16 = Dr. Meera Iyer on 2026-12-26 11:30"})
        assert not_yet.check("cancel_appointment", {"appointment_id": 16}) is None


def test_only_the_callers_own_appointment_can_be_cancelled(thread):
    checks = Confirmations(thread, "Yes, cancel it", "Shall I cancel it?", record=RECORD_OF_RAJ, caller_texts=[])
    assert checks.check("cancel_appointment", {"appointment_id": 40}) == confirmation.NOT_THEIR_APPOINTMENT
    assert checks.check("cancel_appointment", {"appointment_id": 16}) is None


def test_booking_requires_confirmation_question(thread):
    slot_pick = Confirmations(thread, "09:40.", "Which time would you prefer?")
    assert slot_pick.check("book_appointment", {"patient_id": 5, "slot_id": 222}) == confirmation.ACTION_NEEDS_CONFIRMATION
    confirmed = Confirmations(thread, "Yes.", "Shall I book Dr. Kavya Reddy on Friday at 9:40 AM?")
    assert confirmed.check("book_appointment", {"patient_id": 5, "slot_id": 222}) is None


@pytest.mark.parametrize(
    "name,said,expected",
    [
        ("Kesari Rajasekhar", ["కేసరి రాజశేఖర్"], True),  # said in Telugu letters, passed in English letters
        ("Kesari Rajasekhar", ["Keesari Rajashekar"], True),  # spelled differently
        ("Kesari", ["My name is Kesari Rajasekhar"], True),  # a first name is enough
        ("Rajasekhar", ["राजशेखर"], True),
        ("Ravi Kumar", ["I want to book an appointment", "nine three nine two five two three three nine three", "Yes"], False),
        ("Mia", ["Hello, I want to book an appointment"], False),
        ("Kesari Rajasekhar", [], False),
        ("", ["anything"], True),  # nothing to compare: the tool itself explains
    ],
)
def test_a_name_must_have_been_said_by_the_caller(name, said, expected):
    assert confirmation.name_was_said(name, said) is expected


def test_a_search_with_a_name_the_caller_never_said_is_refused(thread):
    never = Confirmations(thread, "Yes", READ_BACK, caller_texts=["I want to cancel my appointment", "Yes"])
    assert never.check("identify_patient", {"phone_number": NUMBER, "name": "Ravi Kumar"}) == confirmation.NAME_NOT_SAID
    assert never.check("register_patient", {"name": "Ravi Kumar", "age": 30, "phone_number": NUMBER}) == confirmation.NAME_NOT_SAID
    said = Confirmations(thread, "Yes", READ_BACK, caller_texts=["Kesari Rajasekhar", NUMBER, "Yes"])
    assert said.check("identify_patient", {"phone_number": NUMBER, "name": "Kesari Rajasekhar"}) is None


def test_without_the_record_and_the_words_those_checks_are_skipped(thread):
    plain = Confirmations(thread, "Yes", "Shall I cancel it?")  # as in the older tests
    assert plain.check("cancel_appointment", {"appointment_id": 40}) is None


# ---------------------------------------------------------------------------
# The ids offered survive the confirmation turn between the offer and the booking
# ---------------------------------------------------------------------------
SLOTS = {
    "success": True,
    "slots": [
        {"slot_id": 366, "start_time": "09:00:00", "end_time": "09:30:00", "status": "available"},
        {"slot_id": 367, "start_time": "09:30:00", "end_time": "10:00:00", "status": "available"},
    ],
}


def test_the_offered_times_are_saved_with_their_slot_ids():
    from backend.nodes.auto_save import details_from_tool

    details = details_from_tool("list_available_slots", {"doctor_id": 1, "date": "2026-12-24"}, SLOTS)
    assert details["offered"] == (
        "free times of doctor_id 1 on Thursday 24 December (2026-12-24): 09:00 = slot_id 366, 09:30 = slot_id 367"
    )


def test_an_offer_is_marked_used_after_a_booking_or_cancellation():
    from backend.nodes.auto_save import USED, details_from_tool

    booked = details_from_tool("book_appointment", {}, {"success": True, "appointment": {"id": 9, "slot_id": 18, "appointment_date": "2026-12-21T10:00:00"}})
    cancelled = details_from_tool("cancel_appointment", {"appointment_id": 9}, {"success": True})
    assert booked["offered"] == USED and cancelled["offered"] == USED


def test_the_prompt_shows_the_offered_ids_to_the_model_for_the_next_turn():
    state = {"offered": "free times of doctor_id 1 on 2026-12-24: 09:00 = slot_id 366"}
    prompt = build_appointment_prompt("t1", state)
    assert "free times just offered (take slot ids only from here): free times of doctor_id 1 on 2026-12-24: 09:00 = slot_id 366" in prompt
    used = build_appointment_prompt("t1", {"offered": "-", "patient_name": "Raj"})
    assert "(take slot ids only from here):" not in used  # an offer that has been used is not shown again


def test_the_offered_ids_are_stored_in_the_call_state(session):
    from backend.services.call_state_service import CallStateService

    service = CallStateService(session)
    service.update("t-offered", offered="free times of doctor_id 1 on 2026-12-24: 09:00 = slot_id 366")
    assert "slot_id 366" in service.find("t-offered")["offered"]
    service.update("t-offered", offered="-")  # used up
    assert service.find("t-offered")["offered"] == "-"


# ---------------------------------------------------------------------------
# The prompt asks too
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("build", [build_supervisor_prompt, build_appointment_prompt])
def test_both_prompts_ask_for_the_phone_number_read_back(build):
    prompt = build("t1")
    assert "Read the phone number back as single digits" in prompt and "Is that right?" in prompt


@pytest.mark.parametrize("build", [build_supervisor_prompt, build_appointment_prompt])
def test_prompts_and_refusals_have_no_example_phone_number_to_copy(build):
    """The live model searched for the example number "9 3 9 2 ..." before the caller said anything."""
    import re

    spaced_digits = re.compile(r"\b\d(?: \d){5,}\b")
    assert not spaced_digits.search(build("t1"))
    assert not spaced_digits.search(confirmation.PHONE_WRONG_LENGTH)


@pytest.mark.parametrize("build", [build_supervisor_prompt, build_appointment_prompt])
def test_prompts_have_no_real_patient_name_to_copy(build):
    """The model copied example names from the prompt: it greeted a caller as "Kesari" and
    searched for a patient called "Ravi Kumar" that nobody had mentioned."""
    prompt = build("t1")
    for example_name in ("Kesari", "Rajasekhar", "Ravi", "Kumar"):
        assert example_name not in prompt


@pytest.mark.parametrize("build", [build_supervisor_prompt, build_appointment_prompt])
def test_the_doctors_name_is_not_used_as_the_patients_name(build):
    """The live model searched for the patient with the doctor's name from the first sentence."""
    assert "A doctor's name is never the\n  patient's name" in build("t1")


def test_confirmation_is_only_asked_for_the_final_step():
    prompt = build_appointment_prompt("t1")
    assert "Confirm only right before the final step" in prompt
    assert "Never ask for confirmation\n  before looking up a patient, appointments or free times" in prompt


def test_the_appointment_prompt_asks_before_acting_and_never_claims_early():
    prompt = build_appointment_prompt("t1")
    assert 'ask "Shall I book it?"' in prompt and "A time they pick is not a yes" in prompt
    assert "only after the tool\n  returned success=true in this same turn" in prompt


def test_yes_written_in_other_letters_counts_when_it_is_the_whole_answer():
    assert is_yes("యా") and is_yes("ओके।") and is_yes("యా, ఓకే")
    assert not is_yes("యా నాకు రేపు ఉదయం డాక్టర్ కావాలి")  # a longer request is not a yes


def test_a_made_up_booked_claim_is_held_unless_the_record_shows_it(thread, monkeypatch):
    monkeypatch.setattr(confirmation, "doctor_names", lambda: ["Dr. Meera Iyer", "Dr. Arjun Mehta"])
    claim = "Your appointment with Dr. Meera Iyer is booked for Saturday at 12:00. Is that right?"
    nothing_booked = {"upcoming_appointments": "Dr. Arjun Mehta on 2026-12-26 09:00 (appointment_id 20)"}
    assert Confirmations(thread, "Twelve.", "Which time?", record=nothing_booked).holds_claim(claim)
    assert not Confirmations(thread, "Twelve.", "Which time?", record={"booking_status": "booked: Dr. Meera Iyer"}).holds_claim(claim)
    listed = {"upcoming_appointments": "Dr. Meera Iyer on 2026-12-26 12:00 (appointment_id 21)"}
    assert not Confirmations(thread, "What is mine?", "", record=listed).holds_claim(claim)
    assert not Confirmations(thread, "Twelve.", "Which time?").holds_claim(claim)  # no record: cannot check


def _register_check(thread, history, caller_text):
    """Check register_patient with a confirmed phone number, as on a real call."""
    from backend.nodes import confirmation

    checks = Confirmations(thread, caller_text, history[-1]["content"], history=history)
    return checks.check("register_patient", {"name": "Kesari Rajasekhar", "age": 21, "phone_number": "7095145987"})


def test_registering_needs_the_register_question_asked_and_answered(thread):
    asked_age = [
        {"role": "assistant", "content": "Is that 7 0 9 5 1 4 5 9 8 7?"},
        {"role": "user", "content": "Yes."},
        {"role": "assistant", "content": "May I have your age?"},
    ]
    from backend.nodes.confirmation import REGISTER_NOT_AGREED

    assert _register_check(thread, asked_age, "Twenty one.") == REGISTER_NOT_AGREED  # never asked to register
    agreed = [
        {"role": "assistant", "content": "I couldn't find a record with that number. Would you like to register?"},
        {"role": "user", "content": "Yes, please."},
        {"role": "assistant", "content": "May I have your age?"},
    ]
    assert _register_check(thread, agreed, "Twenty one.") is None
    declined = [
        {"role": "assistant", "content": "I couldn't find a record with that number. Would you like to register?"},
        {"role": "user", "content": "No, let me check my number."},
        {"role": "assistant", "content": "Sure, what is your number?"},
    ]
    # The question was asked and answered; whether the caller wants it now is the model's call.
    # The age was never asked, so that check is what stops it here.
    from backend.nodes.confirmation import AGE_NOT_SAID

    assert _register_check(thread, declined, "Register me.") == AGE_NOT_SAID


def test_a_yes_in_telugu_to_registering_counts(thread):
    asked = [
        {"role": "assistant", "content": "ఈ నంబర్‌తో రికార్డు లేదు. కొత్త పేషెంట్‌గా నమోదు చేయమంటారా?"},
        {"role": "user", "content": "అవును"},
        {"role": "assistant", "content": "మీ వయస్సు ఎంత?"},
    ]
    assert _register_check(thread, asked, "ఇరవై ఒకటి") is None


def test_registering_needs_the_age_the_caller_said(thread):
    from backend.nodes.confirmation import AGE_NOT_SAID

    no_age_asked = [
        {"role": "assistant", "content": "I couldn't find a record with that number. Would you like to register?"},
    ]
    assert _register_check(thread, no_age_asked, "Yes please.") == AGE_NOT_SAID  # the model made up an age


def test_a_caller_is_not_registered_twice(thread):
    from backend.nodes import confirmation

    history = [
        {"role": "assistant", "content": "Would you like to register?"},
        {"role": "user", "content": "Yes."},
        {"role": "assistant", "content": "May I have your age?"},
    ]
    checks = Confirmations(thread, "Twenty one.", history[-1]["content"], record={"patient_id": 19}, history=history)
    arguments = {"name": "Ravi Teja", "age": 21, "phone_number": "7095145987"}
    assert checks.check("register_patient", arguments) == confirmation.ALREADY_REGISTERED


def test_a_number_the_caller_never_said_is_not_searched(thread):
    said = ["Ravi Teja, nine zero zero zero one two three four five six", "Yes."]
    wrong = Confirmations(thread, "Yes.", "You said 9 0 0 0 0 1 2 3 4 5. Is that right?", caller_texts=said)
    assert wrong.check("identify_patient", {"phone_number": "9000012345", "name": "Ravi Teja"}) == confirmation.PHONE_NOT_SAID
    right = Confirmations(thread, "Yes.", "Is that 9 0 0 0 1 2 3 4 5 6?", caller_texts=said)
    assert right.check("identify_patient", {"phone_number": "9000123456", "name": "Ravi Teja"}) is None


def test_a_made_up_registered_claim_is_held(thread):
    nobody = Confirmations(thread, "Ravi Teja", "Could you tell me your full name?", record={})
    assert nobody.holds_claim("Thank you, Ravi Teja. I've registered you as a new patient.")
    assert nobody.holds_claim("Thank you for registering.")
    assert nobody.holds_claim("Your registration is complete.")
    assert not nobody.holds_claim("You are not registered with us yet.")
    assert not nobody.holds_claim("Are you registered with us?")
    registered = Confirmations(thread, "Thanks", "Anything else?", record={"patient_id": 19})
    assert not registered.holds_claim("You are registered now.")

