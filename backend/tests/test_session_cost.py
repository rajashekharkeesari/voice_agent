"""Session cost: tokens per model, TTS characters, STT seconds, time and rupees."""

import asyncio

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from pipecat.frames.frames import MetricsFrame, TextFrame
from pipecat.metrics.metrics import TTFBMetricsData, TTSUsageMetricsData
from pipecat.tests.utils import run_test

from backend.pipecat import session_cost
from backend.pipecat.session_cost import (
    LLMUsageCounter,
    SessionCost,
    TTSUsageCounter,
    current_session,
    llm_callbacks,
    llm_rupees,
)


class FakeSTT:
    seconds_sent = 36.0
    seconds_heard = 120.0


def reply(model, input_tokens, output_tokens):
    message = AIMessage(
        content="ok",
        usage_metadata={"input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": input_tokens + output_tokens},
        response_metadata={"model_name": model},
    )
    return LLMResult(generations=[[ChatGeneration(message=message)]])


def test_prices_match_the_published_rates():
    assert session_cost.TTS_RUPEES_PER_CHARACTER * 10_000 == pytest.approx(18)  # Rs 18 / 10,000 chars
    assert session_cost.STT_RUPEES_PER_SECOND * 3600 == pytest.approx(20)  # Rs 20 / hour
    # Gemini: $0.30 per 1M input tokens, $2.50 per 1M output tokens
    assert llm_rupees("gemini-3.5-flash-lite", 1_000_000, 0) == pytest.approx(0.30 * session_cost.USD_TO_INR)
    assert llm_rupees("gemini-3.5-flash-lite", 0, 1_000_000) == pytest.approx(2.50 * session_cost.USD_TO_INR)


def test_tokens_are_counted_per_model():
    session = SessionCost()
    counter = LLMUsageCounter(session, turn=None)

    async def run():
        await counter.on_llm_end(reply("gemini-3.5-flash-lite", 6000, 40))
        await counter.on_llm_end(reply("models/gemini-3.5-flash-lite", 6100, 20))
        await counter.on_llm_end(reply("evon-v3.5", 5000, 30))

    asyncio.run(run())
    assert session.llm["gemini-3.5-flash-lite"] == {"requests": 2, "input_tokens": 12100, "cached_tokens": 0, "output_tokens": 60}
    assert session.llm["evon-v3.5"] == {"requests": 1, "input_tokens": 5000, "cached_tokens": 0, "output_tokens": 30}


def test_cached_tokens_are_counted_and_cost_less():
    session = SessionCost()
    message = AIMessage(
        content="ok",
        usage_metadata={
            "input_tokens": 4000,
            "output_tokens": 50,
            "total_tokens": 4050,
            "input_token_details": {"cache_read": 3000},
        },
        response_metadata={"model_name": "gemini-3.5-flash-lite"},
    )
    result = LLMResult(generations=[[ChatGeneration(message=message)]])
    asyncio.run(LLMUsageCounter(session, turn=None).on_llm_end(result))

    assert session.llm["gemini-3.5-flash-lite"]["cached_tokens"] == 3000
    full = llm_rupees("gemini-3.5-flash-lite", 4000, 50)
    cached = llm_rupees("gemini-3.5-flash-lite", 4000, 50, cached_tokens=3000)
    # 3000 of 4000 input tokens at a tenth of the price
    expected = full - 3000 * 0.30 * 0.9 / 1_000_000 * session_cost.USD_TO_INR
    assert cached == pytest.approx(expected)
    assert session.summary()["llm"]["cached_tokens"] == 3000


def test_summary_adds_everything_up():
    session = SessionCost(stt=FakeSTT())
    session.add_llm("gemini-3.5-flash-lite", 10_000, 100)
    session.add_tts(500)

    summary = session.summary()
    llm = llm_rupees("gemini-3.5-flash-lite", 10_000, 100)
    tts = 500 * 18 / 10_000
    stt = 36 * 20 / 3600
    assert summary["type"] == "session-cost"
    assert summary["llm"]["input_tokens"] == 10_000 and summary["llm"]["output_tokens"] == 100
    assert summary["llm"]["rupees"] == pytest.approx(llm, abs=1e-4)
    assert summary["tts"] == {"characters": 500, "rupees": pytest.approx(tts, abs=1e-4)}
    assert summary["stt"]["seconds_sent"] == 36.0 and summary["stt"]["seconds_heard"] == 120.0
    assert summary["total_rupees"] == pytest.approx(llm + tts + stt, abs=1e-3)
    assert summary["seconds"] >= 0


def test_tts_counter_counts_characters_and_passes_frames_on():
    session = SessionCost()
    frames = [
        MetricsFrame(data=[TTSUsageMetricsData(processor="tts", value=38)]),
        MetricsFrame(data=[TTFBMetricsData(processor="tts", value=0.2)]),  # not usage: ignored
        TextFrame(text="hello"),
        MetricsFrame(data=[TTSUsageMetricsData(processor="tts", value=25)]),
    ]
    down, _ = asyncio.run(run_test(TTSUsageCounter(session), frames_to_send=frames))
    assert session.tts_characters == 63
    assert sum(isinstance(f, TextFrame) for f in down) == 1


def test_callbacks_only_inside_a_session():
    assert llm_callbacks() == []
    token = current_session.set(SessionCost())
    try:
        assert len(llm_callbacks()) == 1
    finally:
        current_session.reset(token)


def test_ttft_is_the_first_token_of_the_first_request(monkeypatch):
    clock = {"now": 10.0}
    monkeypatch.setattr("backend.pipecat.session_cost.time.perf_counter", lambda: clock["now"])
    turn = SessionCost().new_turn("hello", "en-IN")
    counter = LLMUsageCounter(session=None, turn=turn)

    async def run():
        await counter.on_chat_model_start({}, [], run_id="first")
        clock["now"] = 10.45
        await counter.on_llm_new_token("Hel", run_id="first")  # TTFT 450 ms
        clock["now"] = 10.6
        await counter.on_llm_new_token("lo", run_id="first")  # not the first token
        await counter.on_llm_end(reply("gemini-3.5-flash-lite", 100, 5), run_id="first")
        await counter.on_chat_model_start({}, [], run_id="second")  # after a tool call
        clock["now"] = 11.5
        await counter.on_llm_new_token("Ok", run_id="second")
        await counter.on_llm_end(reply("gemini-3.5-flash-lite", 120, 5), run_id="second")

    asyncio.run(run())
    assert turn.llm_ttft_ms == 450
    assert turn.llm_ms == 1500  # 600 + 900 ms over both requests
