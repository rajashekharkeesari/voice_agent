"""Language tests: the reply language follows the caller's latest sentence."""

import asyncio
import uuid

import pytest
from pipecat.frames.frames import TranscriptionFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.transcriptions.language import Language

from backend.agents.prompts import build_appointment_prompt, build_supervisor_prompt
from backend.nodes.conditional_node import decide_route, detect_call_type
from backend.pipecat.language_tracker import CallLanguage, LanguageTracker


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("build", [build_supervisor_prompt, build_appointment_prompt])
@pytest.mark.parametrize(
    "code,name,script",
    [
        ("te-IN", "Telugu", "Telugu script"),
        ("hi-IN", "Hindi", "Devanagari script"),
        ("en-IN", "English", "Latin letters"),
    ],
)
def test_prompt_names_the_caller_language(build, code, name, script):
    prompt = build("t1", None, code)
    assert f"The caller's latest sentence was in {name}" in prompt
    assert script in prompt


def test_prompt_follows_the_latest_language():
    telugu = build_supervisor_prompt("t1", None, "te-IN")
    english = build_supervisor_prompt("t1", None, "en-IN")
    assert "Telugu" in telugu and "Telugu" not in english


def test_prompt_with_unknown_language_still_asks_to_match_the_caller():
    prompt = build_supervisor_prompt("t1", None, "xx-XX")
    assert "Reply in the language the caller used" in prompt


# ---------------------------------------------------------------------------
# Routing words in Hindi and Telugu
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected_route,expected_type",
    [
        ("मुझे डॉक्टर के साथ अपॉइंटमेंट बुक करना है", "appointment", "book"),
        ("నాకు డాక్టర్ అపాయింట్‌మెంట్ బుక్ చేయాలి", "appointment", "book"),
        ("मेरा अपॉइंटमेंट कैंसल कर दीजिए", "appointment", "cancel"),
        ("నా అపాయింట్‌మెంట్ క్యాన్సిల్ చేయండి", "appointment", "cancel"),
        ("नमस्ते", "supervisor", ""),
        ("హలో", "supervisor", ""),
    ],
)
def test_hindi_and_telugu_routing(text, expected_route, expected_type):
    assert decide_route(text) == expected_route
    assert detect_call_type(text) == expected_type


# ---------------------------------------------------------------------------
# Language tracker
# ---------------------------------------------------------------------------
def test_tracker_remembers_the_language_of_each_sentence():
    call_language = CallLanguage()
    tracker = LanguageTracker(call_language)

    async def hear(text, language):
        frame = TranscriptionFrame(text=text, user_id="u", timestamp="now", language=language)
        # The tracker only reads the frame. Pushing it on is not needed here.
        tracker.push_frame = _ignore_push
        await tracker.process_frame(frame, FrameDirection.DOWNSTREAM)

    async def _ignore_push(frame, direction=FrameDirection.DOWNSTREAM):
        return None

    assert call_language.code == "en-IN"
    asyncio.run(hear("నమస్కారం", Language.TE_IN))
    assert call_language.code == "te-IN"
    asyncio.run(hear("hello", Language.EN_IN))
    assert call_language.code == "en-IN"
    asyncio.run(hear("नमस्ते", None))  # no language reported: keep the last one
    assert call_language.code == "en-IN"


def test_tracker_keeps_english_on_telugu_tagged_name():
    call_language = CallLanguage("en-IN")
    tracker = LanguageTracker(call_language)

    async def _ignore_push(frame, direction=FrameDirection.DOWNSTREAM):
        return None

    tracker.push_frame = _ignore_push
    frame = TranscriptionFrame(text="Rajasekhar", user_id="u", timestamp="now", language=Language.TE_IN)
    asyncio.run(tracker.process_frame(frame, FrameDirection.DOWNSTREAM))
    assert call_language.code == "en-IN"


# ---------------------------------------------------------------------------
# Graph: the model is told the language of the latest sentence
# ---------------------------------------------------------------------------
def test_graph_passes_the_latest_language_to_each_turn(monkeypatch):
    import backend.nodes.appointment_node as appointment_mod
    import backend.nodes.supervisor_node as supervisor_mod
    from backend.graph.workflow import VoiceGraph

    languages_seen = []

    async def fake_run_turn(prompt, state, thread_id="default", **kwargs):
        languages_seen.append(state.language)
        return "ok"

    async def supervisor_route(thread_id, state):
        return "supervisor"

    monkeypatch.setattr(supervisor_mod, "run_turn", fake_run_turn)
    monkeypatch.setattr(supervisor_mod, "choose_route", supervisor_route)
    monkeypatch.setattr(appointment_mod, "run_turn", fake_run_turn)

    spoken = ["en-IN", "te-IN", "hi-IN", "te-IN"]
    graph = VoiceGraph(get_language=lambda: spoken[len(languages_seen)])
    config = {"configurable": {"session_id": "lang-" + uuid.uuid4().hex[:6]}}

    async def run():
        for sentence in ["hello", "నమస్కారం", "नमस्ते", "మీ పేరు ఏమిటి"]:
            await graph.ainvoke({"input": sentence}, config=config)

    asyncio.run(run())
    assert languages_seen == spoken


def test_a_mixed_call_does_not_jump_between_languages():
    """The sentences and speech-to-text tags of a recorded call. Before, the reply language
    followed the tag: Telugu, English, English, ..., Telugu (on an English sentence with a
    Telugu name), Telugu. Now it changes only when the caller really speaks the other language."""
    from backend.pipecat.language_tracker import reply_language

    call = [
        ("te-IN", "అవును, book and open అండి.", "en-IN"),  # mostly English words: stay in English
        ("en-IN", "ఈసారి రాజశేఖర్, nine three nine two five two double three nine three.", "en-IN"),
        ("en-IN", "Yes.", "en-IN"),
        ("en-IN", "What is my full name?", "en-IN"),
        ("te-IN", "I want to meet కావ్య రెడ్డి.", "en-IN"),  # English with a Telugu name
        ("te-IN", "ten twenty.", "en-IN"),
        ("te-IN", "Yes.", "en-IN"),
        ("te-IN", "అవును, appointment వయా?", "te-IN"),  # mostly Telugu: switch
        ("te-IN", "నాకు డాక్టర్ కావ్య రెడ్డి గారి అపాయింట్మెంట్ కావాలి", "te-IN"),
        ("en-IN", "I want to see Dr. Kavya Reddy please", "en-IN"),  # a whole English sentence: switch back
    ]
    current = "en-IN"  # the greeting is in English
    for detected, said, expected in call:
        current = reply_language(detected, current, "", said)
        assert current == expected, said


def test_mostly_written_in_ignores_numbers():
    from backend.pipecat.language_tracker import mostly_written_in

    assert mostly_written_in("te-IN", "ఈసారి రాజశేఖర్, nine three nine two five two double three nine three.")
    assert not mostly_written_in("en-IN", "ఈసారి రాజశేఖర్, nine three nine two five two double three nine three.")
    assert mostly_written_in("hi-IN", "मुझे अपॉइंटमेंट चाहिए please")
    assert mostly_written_in("ta-IN", "anything")  # a script that is not checked: speech-to-text decides

