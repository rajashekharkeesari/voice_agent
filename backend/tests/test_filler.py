"""Filler lines: what is said, in which language, once per turn, and before the answer."""

import asyncio
import time
from types import SimpleNamespace

import pytest

from backend.nodes import filler
from backend.nodes.filler import LINES, TOOL_KINDS, line_for_tool


@pytest.mark.parametrize(
    "tool,kind",
    [
        ("identify_patient", "patient"),
        ("list_available_slots", "availability"),
        ("book_appointment", "book"),
        ("cancel_appointment", "cancel"),
    ],
)
def test_english_lines(tool, kind):
    plain = [line for line in LINES["en-IN"][kind] if "{doctor}" not in line]
    for _ in range(20):  # every wording is a plain sentence when no doctor is known
        assert line_for_tool(tool, "en-IN") in plain


def test_lines_follow_the_caller_language():
    assert line_for_tool("identify_patient", "te-IN") in LINES["te-IN"]["patient"]
    assert line_for_tool("identify_patient", "hi-IN") in LINES["hi-IN"]["patient"]
    assert line_for_tool("identify_patient", "xx-XX") in LINES["en-IN"]["patient"]  # unknown -> English


def test_the_same_wording_is_not_said_twice_in_a_row():
    said = [line_for_tool("identify_patient", "en-IN") for _ in range(30)]
    assert all(first != second for first, second in zip(said, said[1:]))
    assert len(set(said)) > 1  # and the wording does vary


def test_availability_and_booking_lines_name_the_doctor(monkeypatch):
    monkeypatch.setattr(filler, "doctor_name", lambda doctor_id: "Dr. Priya Nair" if doctor_id == 3 else "")
    said = {line_for_tool("list_available_slots", "en-IN", {"doctor_id": 3, "date": "2026-12-23"}) for _ in range(60)}
    assert any("Dr. Priya Nair" in line for line in said)  # some wordings name her
    assert all("{doctor}" not in line for line in said)
    booked = {line_for_tool("book_appointment", "en-IN", {"doctor_id": 3}) for _ in range(60)}
    assert "Booking you with Dr. Priya Nair." in booked
    # An unknown doctor never leaves "{doctor}" in the sentence.
    unknown = {line_for_tool("list_available_slots", "en-IN", {"doctor_id": 99}) for _ in range(60)}
    assert all("{doctor}" not in line and "Dr." not in line for line in unknown)


def test_hindi_and_telugu_lines_do_not_use_the_doctor_name(monkeypatch):
    monkeypatch.setattr(filler, "doctor_name", lambda doctor_id: "Dr. Priya Nair")
    for language in ("hi-IN", "te-IN"):
        assert all("Priya" not in line_for_tool("list_available_slots", language, {"doctor_id": 3}) for _ in range(20))


def test_internal_tools_get_no_line():
    assert line_for_tool("update_call_state", "en-IN") == ""
    assert line_for_tool("get_call_state", "en-IN") == ""
    assert line_for_tool("find_doctor_by_name", "en-IN") == ""  # doctors are in the prompt now


def test_every_language_has_every_line():
    kinds = set(TOOL_KINDS.values())
    for language, lines in LINES.items():
        assert set(lines) == kinds, language
        assert all(len(wordings) >= 2 for wordings in lines.values()), language  # a choice, not one fixed line


def test_only_one_line_per_turn():
    said = []
    speaker, token = filler.start_turn(said.append)
    try:
        filler.say_for_tool("identify_patient", "en-IN")
        filler.say_for_tool("list_available_slots", "en-IN")
    finally:
        filler.end_turn(token)
    assert len(said) == 1 and said[0] in LINES["en-IN"]["patient"]


def test_no_speaker_outside_a_turn():
    filler.say_for_tool("identify_patient", "en-IN")  # must not fail


def test_filler_is_spoken_before_the_answer(monkeypatch):
    """VoiceGraph.astream yields the filler while the turn is still running."""
    import backend.Graph.workflow as workflow

    async def slow_turn(state, config):
        filler.say_for_tool("list_available_slots", state["language"])
        await asyncio.sleep(0.5)  # the tool and the model take time
        return {"output": "She is free at 10 and 11."}

    monkeypatch.setattr(workflow.app, "ainvoke", slow_turn)
    graph = workflow.VoiceGraph(get_language=lambda: "en-IN")

    async def run():
        start, pieces = time.perf_counter(), []
        async for piece in graph.astream({"input": "Is Dr. Nair free on Monday?"}):
            pieces.append((round(time.perf_counter() - start, 1), piece))
        return pieces

    pieces = asyncio.run(run())
    assert pieces[0][0] == 0.0  # right away
    assert pieces[0][1].strip() in LINES["en-IN"]["availability"]
    assert pieces[1][1] == "She is free at 10 and 11."
    assert pieces[1][0] >= 0.5


def test_a_talked_over_turn_finishes_and_the_next_turn_waits_for_it(monkeypatch):
    """Live: the caller said their name, then their number while the bot was answering.
    The name's turn was cancelled before the history was saved, and the model never saw it.
    A booking made in such a turn would also be missing from the call state."""
    import backend.Graph.workflow as workflow

    events = []

    async def turn(state, config):
        events.append(("start", state["input"]))
        if state["input"] == "Rajasekhar.":
            await asyncio.sleep(0.3)  # still answering when the caller speaks again
        events.append(("saved", state["input"]))  # the graph saves history and state here
        return {"output": "Thank you."}

    monkeypatch.setattr(workflow.app, "ainvoke", turn)
    monkeypatch.setattr(filler, "THINKING_SECONDS", 0)
    graph = workflow.VoiceGraph(get_language=lambda: "en-IN")

    async def run():
        first = asyncio.create_task(anext(graph.astream({"input": "Rajasekhar."}), None))
        await asyncio.sleep(0.1)
        first.cancel()  # pipecat stops the bot's answer when the caller speaks
        await asyncio.gather(first, return_exceptions=True)
        return [piece async for piece in graph.astream({"input": "nine three nine two."})]

    assert asyncio.run(run()) == ["Thank you."]
    assert events == [
        ("start", "Rajasekhar."),
        ("saved", "Rajasekhar."),  # the talked-over turn was not cancelled
        ("start", "nine three nine two."),  # and the next one started only after it
        ("saved", "nine three nine two."),
    ]


def test_a_slow_answer_gets_a_short_line_first(monkeypatch):
    """Live: the model took 4-9 s before its first word, and the caller heard silence."""
    import backend.Graph.workflow as workflow

    async def slow_answer(state, config):
        await asyncio.sleep(0.3)
        return {"output": "Dr. Gupta is free on Monday."}

    monkeypatch.setattr(workflow.app, "ainvoke", slow_answer)
    monkeypatch.setattr(filler, "THINKING_SECONDS", 0.1)
    graph = workflow.VoiceGraph(get_language=lambda: "en-IN")

    async def run():
        return [piece async for piece in graph.astream({"input": "Is Dr. Gupta free tomorrow?"})]

    pieces = asyncio.run(run())
    assert pieces[0].strip() in filler.THINKING_LINES["en-IN"]
    assert pieces[1] == "Dr. Gupta is free on Monday."


def test_a_quick_answer_gets_no_short_line(monkeypatch):
    import backend.Graph.workflow as workflow

    async def quick_answer(state, config):
        return {"output": "Hello!"}

    monkeypatch.setattr(workflow.app, "ainvoke", quick_answer)
    monkeypatch.setattr(filler, "THINKING_SECONDS", 0.2)
    graph = workflow.VoiceGraph(get_language=lambda: "en-IN")

    async def run():
        pieces = [piece async for piece in graph.astream({"input": "hello"})]
        await asyncio.sleep(0.3)  # the timer must not fire after the answer
        return pieces

    assert asyncio.run(run()) == ["Hello!"]


def test_turn_without_tools_has_no_filler(monkeypatch):
    import backend.Graph.workflow as workflow

    async def quick_turn(state, config):
        return {"output": "Hello! How can I help you?"}

    monkeypatch.setattr(workflow.app, "ainvoke", quick_turn)
    graph = workflow.VoiceGraph()

    async def run():
        return [piece async for piece in graph.astream({"input": "hello"})]

    assert asyncio.run(run()) == ["Hello! How can I help you?"]


def test_filler_is_spoken_at_once_when_the_pipeline_can_speak(monkeypatch):
    """In the voice bot the filler goes straight to text to speech (TTSSpeakFrame),
    not into the streamed text, where pipecat would hold it until the answer arrives."""
    import backend.Graph.workflow as workflow

    async def slow_turn(state, config):
        filler.say_for_tool("identify_patient", "en-IN")
        await asyncio.sleep(0.3)
        return {"output": "Thanks, Raj."}

    monkeypatch.setattr(workflow.app, "ainvoke", slow_turn)
    graph = workflow.VoiceGraph(get_language=lambda: "en-IN")
    spoken = []

    async def speak(text):
        spoken.append((time.perf_counter(), text))

    graph.speak = speak

    async def run():
        start = time.perf_counter()
        pieces = [piece async for piece in graph.astream({"input": "My number is 98765"})]
        return start, pieces

    start, pieces = asyncio.run(run())
    assert len(spoken) == 1 and spoken[0][1] in LINES["en-IN"]["patient"]
    assert spoken[0][0] - start < 0.1  # before the answer, not with it
    assert pieces == ["Thanks, Raj."]  # only the answer is streamed


def graph_with(monkeypatch, turn):
    import backend.Graph.workflow as workflow

    monkeypatch.setattr(workflow.app, "ainvoke", turn)
    return workflow.VoiceGraph(get_language=lambda: "en-IN")


async def timed_pieces(graph, text):
    start, pieces = time.perf_counter(), []
    async for piece in graph.astream({"input": text}):
        pieces.append((round(time.perf_counter() - start, 1), piece))
    return pieces


def test_a_slow_answer_without_a_tool_gets_no_filler(monkeypatch):
    """The model can answer from the call record: nothing to look up, so nothing to say first."""
    async def slow_turn(state, config):
        await asyncio.sleep(0.6)
        return {"output": "Your name is Raj."}
    assert asyncio.run(timed_pieces(graph_with(monkeypatch, slow_turn), "What is my name?")) == [(0.6, "Your name is Raj.")]


def test_a_tool_that_starts_late_gets_its_line_then_the_answer(monkeypatch):
    async def slow_turn(state, config):
        await asyncio.sleep(0.4)
        filler.say_for_tool("list_available_slots", state["language"])  # the tool starts late
        await asyncio.sleep(0.3)
        return {"output": "Dr. Nair is free at 10."}
    pieces = asyncio.run(timed_pieces(graph_with(monkeypatch, slow_turn), "Is Dr. Nair free tomorrow?"))
    assert len(pieces) == 2 and pieces[0][0] == 0.4
    assert pieces[0][1].strip() in filler.LINES["en-IN"]["availability"]
    assert pieces[1][1] == "Dr. Nair is free at 10."


def test_a_tool_line_comes_as_soon_as_the_tool_starts(monkeypatch):
    async def quick_tool_turn(state, config):
        filler.say_for_tool("identify_patient", state["language"])  # a tool starts at once
        await asyncio.sleep(0.6)
        return {"output": "Thanks, Raj."}

    pieces = asyncio.run(timed_pieces(graph_with(monkeypatch, quick_tool_turn), "My number is 9876543210"))
    assert len(pieces) == 2 and pieces[0][0] == 0.0
    assert pieces[0][1].strip() in filler.LINES["en-IN"]["patient"]


def test_the_graph_is_busy_only_while_it_makes_an_answer(monkeypatch):
    """The "are you still there?" nudge checks this: a slow answer is not a silent caller."""
    seen = []

    async def turn(state, config):
        seen.append(graph.busy)
        return {"output": "Hello."}

    graph = graph_with(monkeypatch, turn)
    assert graph.busy is False
    asyncio.run(timed_pieces(graph, "Hi"))
    assert seen == [True] and graph.busy is False


@pytest.mark.parametrize(
    "said, last_bot_reply, caller_before, kind",
    [
        ("Yes.", "Shall I book Dr. Mehta on Saturday at 9:00?", "", "book"),
        ("Yes", "Shall I cancel Dr. Mehta on Saturday at 9:00?", "", "cancel"),
        ("Yes.", "Shall I move it to Monday at 10:00?", "", "reschedule"),
        ("Yes.", "Is that 9 3 9 2 5 2 3 3 9 3 right?", "కీసరి రాజశేఖర్, nine three nine two five two double three nine three.", "patient"),
        ("Yes.", "Is that 9 3 9 2 5 2 3 3 9 3 right?", "nine three nine two five two double three nine three", ""),  # no name yet
        ("Yes.", "Is that 9 3 9 2 5 2 3 3 9 3 right?", "My number is 9392523393", ""),
        ("Yes.", "Would you like one of those?", "", ""),  # not a confirmation: the model may just ask
        ("No.", "Shall I book Dr. Mehta on Saturday at 9:00?", "", ""),
        ("I want Monday.", "Shall I book Dr. Mehta on Saturday at 9:00?", "", ""),
    ],
)
def test_a_yes_with_a_certain_tool_gets_its_line_at_once(said, last_bot_reply, caller_before, kind):
    assert filler.expected_tool_kind(said, last_bot_reply, caller_before) == kind
    line = filler.early_line(said, "en-IN", last_bot_reply, caller_before)
    assert (line in LINES["en-IN"][kind]) if kind else line == ""


def test_the_early_line_is_said_before_the_model_and_the_tool_adds_none(monkeypatch):
    import backend.Graph.workflow as workflow

    async def slow_booking_turn(state, config):
        await asyncio.sleep(0.5)  # the model takes its time before it calls the tool
        filler.say_for_tool("book_appointment", state["language"])
        return {"output": "Your appointment is booked."}

    graph = graph_with(monkeypatch, slow_booking_turn)
    graph._last_reply = "Shall I book Dr. Mehta on Saturday at 9:00?"

    async def no_history(config):
        return SimpleNamespace(values={})

    monkeypatch.setattr(workflow.app, "aget_state", no_history)
    pieces = asyncio.run(timed_pieces(graph, "Yes."))
    assert len(pieces) == 2 and pieces[0][0] == 0.0
    assert pieces[0][1].strip() in LINES["en-IN"]["book"]
    assert pieces[1] == (0.5, "Your appointment is booked.")
