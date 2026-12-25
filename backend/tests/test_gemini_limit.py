"""Gemini is dropped when it is slow to start, and the fallback model answers instead."""

import asyncio
import time

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_google_genai import ChatGoogleGenerativeAI

from backend.LLM.gemini_model import GeminiWithFirstTokenLimit


def chunk(text):
    return ChatGenerationChunk(message=AIMessageChunk(content=text))


def slow_gemini(monkeypatch, first_delay, later_delay=0.0, pieces=("Hello", " there.")):
    """Gemini's streaming replaced by a fake that waits before each chunk."""
    state = {"closed": False}

    async def fake_astream(self, *args, **kwargs):
        try:
            await asyncio.sleep(first_delay)
            yield chunk(pieces[0])
            for piece in pieces[1:]:
                await asyncio.sleep(later_delay)
                yield chunk(piece)
        finally:
            state["closed"] = True

    monkeypatch.setattr(ChatGoogleGenerativeAI, "_astream", fake_astream)
    return state


_base = []  # the model is built once: creating a Gemini client takes about 3 s


def model(limit):
    if not _base:
        _base.append(GeminiWithFirstTokenLimit(model="gemini-3.5-flash-lite", google_api_key="test", streaming=True))
    return _base[0].model_copy(update={"first_token_timeout": limit})


async def collect(source):
    return "".join([piece.content async for piece in source.astream([HumanMessage(content="hi")])])


def test_a_fast_answer_is_passed_through(monkeypatch):
    slow_gemini(monkeypatch, first_delay=0.05)
    assert asyncio.run(collect(model(0.5))) == "Hello there."


def test_a_slow_start_raises_after_the_limit_and_ends_the_request(monkeypatch):
    state = slow_gemini(monkeypatch, first_delay=2.0)
    limited = model(0.2)  # built first: creating the client itself takes a moment

    async def run():
        started = time.perf_counter()
        with pytest.raises(TimeoutError):
            await collect(limited)
        return time.perf_counter() - started

    assert asyncio.run(run()) < 0.6  # gave up at about 0.2 s, not after 2 s
    assert state["closed"] is True  # the slow request was cancelled


def test_the_answer_is_never_cut_off_after_it_has_started(monkeypatch):
    slow_gemini(monkeypatch, first_delay=0.05, later_delay=0.3)  # slower than the limit, but already talking
    assert asyncio.run(collect(model(0.2))) == "Hello there."


def test_no_limit_means_no_waiting_cap(monkeypatch):
    slow_gemini(monkeypatch, first_delay=0.4)
    assert asyncio.run(collect(model(None))) == "Hello there."


def test_the_fallback_answers_when_gemini_is_slow_to_start(monkeypatch):
    slow_gemini(monkeypatch, first_delay=2.0)
    fallback = GenericFakeChatModel(messages=iter([AIMessage(content="From the fallback.")]))
    limited = model(0.2)  # built first: creating the client itself takes a moment
    chain = limited.with_fallbacks([fallback])

    async def run():
        started = time.perf_counter()
        reply = await chain.ainvoke([HumanMessage(content="hi")])
        return reply.content, time.perf_counter() - started

    text, seconds = asyncio.run(run())
    assert text == "From the fallback." and seconds < 0.8


def fake_stream(monkeypatch, steps):
    """Gemini's streaming replaced by (delay, text) steps; an empty text is a metadata-only chunk."""

    async def fake_astream(self, *args, **kwargs):
        for delay, text in steps:
            await asyncio.sleep(delay)
            yield chunk(text)

    monkeypatch.setattr(ChatGoogleGenerativeAI, "_astream", fake_astream)


def test_an_empty_first_chunk_does_not_count_as_the_start_of_the_answer(monkeypatch):
    """Gemini sent an empty chunk at once, then stalled for seconds before any text."""
    fake_stream(monkeypatch, [(0.0, ""), (2.0, "Hello")])
    limited = model(0.3)

    async def run():
        started = time.perf_counter()
        with pytest.raises(TimeoutError):
            await collect(limited)
        return time.perf_counter() - started

    assert asyncio.run(run()) < 0.8  # cut at the limit, not after the 2 s stall


def test_empty_chunks_before_the_text_are_passed_on_in_order(monkeypatch):
    fake_stream(monkeypatch, [(0.0, ""), (0.05, "Hello"), (0.0, " there.")])
    assert asyncio.run(collect(model(1.0))) == "Hello there."


def test_the_limit_is_for_the_whole_wait_not_for_each_chunk(monkeypatch):
    """Several empty chunks that add up to more than the limit still count as one wait."""
    fake_stream(monkeypatch, [(0.15, ""), (0.15, ""), (0.15, ""), (0.0, "Hello")])
    limited = model(0.3)

    with pytest.raises(TimeoutError):
        asyncio.run(collect(limited))


def test_a_copy_with_a_cache_name_keeps_the_limit():
    cached = model(3.0).model_copy(update={"cached_content": "cachedContents/1"})
    assert cached.first_token_timeout == 3.0 and isinstance(cached, GeminiWithFirstTokenLimit)
