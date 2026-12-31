"""Tests for per-turn-type SLO summary, Tier 1 compact prompt, and speculative interim guard."""

from backend.agents.prompts import build_compact_prompt, build_supervisor_prompt
from backend.pipecat.speculative import SpeculativeTracker
from backend.services.session_log_service import _bucket_stats, _percentile


def test_percentile_and_bucket_stats():
    assert _percentile([], 50) is None
    assert _percentile([100, 200, 300, 400, 500], 50) == 300
    assert _percentile([100, 200, 300, 400, 500], 90) == 500

    turns = [
        {"end_to_end_ms": 900, "llm_ttft_ms": 40, "llm_input_tokens": 5000, "llm_cached_tokens": 4000, "llm_requests": 1},
        {"end_to_end_ms": 1100, "llm_ttft_ms": 60, "llm_input_tokens": 5000, "llm_cached_tokens": 4000, "llm_requests": 1},
    ]
    stats = _bucket_stats(turns, total_turns=4)
    assert stats["turns"] == 2
    assert stats["share_pct"] == 50.0
    assert stats["avg_ms"] == 1000
    assert stats["cache_pct"] == 80.0
    assert stats["avg_in_tokens"] == 5000
    assert stats["avg_requests"] == 1.0


def test_compact_prompt_is_much_smaller_than_full_prompt():
    full = build_supervisor_prompt("t1", {"patient_name": "Test"}, "en-IN", "Cardiology: Dr. Priya Nair")
    compact = build_compact_prompt("## Reply language\nEnglish\n", "en-IN")
    assert len(compact) < len(full) * 0.5


def test_speculative_tracker_guards_and_canary_rate():
    tracker = SpeculativeTracker(stability_ms=150)

    # Disabled by default when flag is off.
    tracker.on_interim("I want to book", now=1.0)
    assert tracker.should_start("open_ended", now=2.0, enabled=False) is None

    # Never speculate during phone or name capture.
    assert tracker.should_start("phone", now=2.0, enabled=True) is None
    assert tracker.should_start("name", now=2.0, enabled=True) is None

    # Must stay stable for >= 150 ms.
    assert tracker.should_start("open_ended", now=1.05, enabled=True) is None
    assert tracker.should_start("open_ended", now=1.20, enabled=True) == "I want to book"
    # Does not re-fire for the exact same stable interim.
    assert tracker.should_start("open_ended", now=1.30, enabled=True) is None
    assert tracker.resolve_final("I want to book.") is True

    # Track discard when final diverges.
    tracker.on_interim("book cardiology", now=3.0)
    assert tracker.should_start("open_ended", now=3.2, enabled=True) == "book cardiology"
    assert tracker.resolve_final("cancel cardiology") is False

    stats = tracker.stats()
    assert stats == {"started": 2, "accepted": 1, "discarded": 1, "discard_rate_pct": 50.0}
