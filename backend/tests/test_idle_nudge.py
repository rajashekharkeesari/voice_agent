"""The "are you still there?" lines."""
from backend.pipecat.idle_nudge import LINES, MAX_NUDGES, IdleNudges


def test_two_nudges_then_silence_until_the_caller_speaks():
    nudges = IdleNudges()
    assert nudges.next_line("en-IN") == LINES["en-IN"][0]
    assert nudges.next_line("en-IN") == LINES["en-IN"][1]
    assert nudges.next_line("en-IN") == ""  # no more than MAX_NUDGES in a row
    nudges.reset()
    assert nudges.next_line("en-IN") == LINES["en-IN"][0]


def test_the_nudge_follows_the_caller_language():
    assert IdleNudges().next_line("te-IN") == LINES["te-IN"][0]
    assert IdleNudges().next_line("xx-XX") == LINES["en-IN"][0]  # unknown language: English


def test_every_language_has_a_line_for_every_nudge():
    assert all(len(lines) == MAX_NUDGES for lines in LINES.values())
