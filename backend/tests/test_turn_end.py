"""A short, finished answer ends the caller's turn at once (see pipecat/turn_end.py)."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.pipecat.turn_end import ShortAnswerTurnStop, is_short_answer


@pytest.mark.parametrize(
    "said",
    ["Yes.", "Yes", "Yes please.", "యా.", "Twelve.", "ten twenty.", "Cardiology.", "Kesari Rajasekhar", "हाँ जी", "No thanks."],
)
def test_short_finished_answers(said):
    assert is_short_answer(said)


@pytest.mark.parametrize(
    "said",
    ["", "My name is", "I want to", "Book with doctor", "I want to book an appointment.", "మా పేరు"],
)
def test_unfinished_or_long_sentences_are_not_short_answers(said):
    assert not is_short_answer(said)


def strategy_after(text: str, smart_turn_said_complete: bool = False):
    """The strategy as it is when the caller has stopped and the final transcript arrived."""
    strategy = ShortAnswerTurnStop(turn_analyzer=SimpleNamespace(params=None))
    strategy._vad_stopped = True
    strategy._vad_user_speaking = False
    strategy._turn_complete = smart_turn_said_complete
    strategy._transcript_finalized = True
    strategy._text = text
    ended = []

    async def trigger_user_turn_stopped(*args, **kwargs):
        ended.append(text)

    strategy.trigger_user_turn_stopped = trigger_user_turn_stopped
    return strategy, ended


def test_a_short_answer_ends_the_turn_although_smart_turn_said_unfinished():
    strategy, ended = strategy_after("Yes.")
    asyncio.run(strategy._end_short_answer())
    assert ended == ["Yes."]


def test_an_unfinished_sentence_still_waits_for_smart_turn():
    strategy, ended = strategy_after("My name is")
    asyncio.run(strategy._end_short_answer())
    assert ended == [] and strategy._turn_complete is False


def test_nothing_ends_while_the_caller_is_still_speaking():
    strategy, ended = strategy_after("Yes.")
    strategy._vad_user_speaking = True
    asyncio.run(strategy._end_short_answer())
    assert ended == []
