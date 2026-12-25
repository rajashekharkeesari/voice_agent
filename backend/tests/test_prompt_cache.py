"""Gemini prefix cache: the fixed part of the prompt is cached, the live part is sent each time."""

import asyncio
from types import SimpleNamespace

import pytest
from langchain_core.tools import StructuredTool

from backend.agents.prompts import build_appointment_prompt, build_supervisor_prompt, split_prompt
from backend.LLM import prompt_cache
from backend.LLM.prompt_cache import PromptCache


# ---------------------------------------------------------------------------
# Fixed part / live part
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("build", [build_supervisor_prompt, build_appointment_prompt])
def test_fixed_part_is_the_same_for_every_call(build):
    first_fixed, first_live = split_prompt(build("t1", {"patient_name": "Raj"}, "te-IN", "dir"))
    second_fixed, second_live = split_prompt(build("t2", None, "en-IN", "dir"))
    assert first_fixed == second_fixed  # the same cache works for every call and language
    assert "## Hospital directory" in first_fixed and "## Now" not in first_fixed
    assert first_live.startswith("## Reply language") and "## Now" in first_live
    assert "Raj" in first_live and "Raj" not in second_live and first_live != second_live


def test_a_prompt_without_live_part_is_all_fixed():
    assert split_prompt("rules only\n") == ("rules only\n", "")


# ---------------------------------------------------------------------------
# PromptCache with a fake Gemini client
# ---------------------------------------------------------------------------
class FakeCaches:
    def __init__(self, fail=None):
        self.fail = fail
        self.created, self.updated, self.deleted = [], [], []

    def create(self, model, config):
        if self.fail:
            raise RuntimeError(self.fail)
        name = f"cachedContents/{len(self.created) + 1}"
        self.created.append((name, config.system_instruction))
        return SimpleNamespace(name=name, usage_metadata=SimpleNamespace(total_token_count=2100))

    def update(self, name, config):
        self.updated.append(name)

    def delete(self, name):
        self.deleted.append(name)


def make_cache(fail=None, ttl=900):
    caches = FakeCaches(fail)
    return PromptCache("gemini-3.5-flash-lite", SimpleNamespace(caches=caches), ttl_seconds=ttl), caches


def identify_patient(phone_number: str, name: str) -> dict:
    """Identify a returning patient by phone number and name."""
    return {}


TOOLS = [StructuredTool.from_function(identify_patient)]


def test_tools_are_converted_to_gemini_declarations():
    declarations = prompt_cache._gemini_tools(TOOLS)
    assert declarations[0].function_declarations[0].name == "identify_patient"


async def settle(cache):
    while cache._busy:
        await asyncio.gather(*cache._busy.values())


def test_cache_is_made_in_the_background_then_used():
    cache, caches = make_cache()

    async def run():
        first = cache.name_for("supervisor", "RULES", TOOLS)  # not ready: send this request normally
        await settle(cache)
        return first, cache.name_for("supervisor", "RULES", TOOLS)

    first, second = asyncio.run(run())
    assert first is None and second == "cachedContents/1"
    assert caches.created == [("cachedContents/1", "RULES")]


def test_a_changed_prompt_gets_a_new_cache_and_the_old_one_is_deleted():
    cache, caches = make_cache()

    async def run():
        cache.name_for("supervisor", "RULES v1", TOOLS)
        await settle(cache)
        changed = cache.name_for("supervisor", "RULES v2", TOOLS)  # e.g. a new doctor in the directory
        await settle(cache)
        return changed, cache.name_for("supervisor", "RULES v2", TOOLS)

    changed, latest = asyncio.run(run())
    assert changed is None and latest == "cachedContents/2"
    assert caches.deleted == ["cachedContents/1"]


def test_each_node_has_its_own_cache():
    cache, caches = make_cache()

    async def run():
        cache.name_for("supervisor", "FRONT DESK", TOOLS)
        cache.name_for("appointment", "APPOINTMENTS", TOOLS)
        await settle(cache)
        return cache.name_for("supervisor", "FRONT DESK", TOOLS), cache.name_for("appointment", "APPOINTMENTS", TOOLS)

    assert asyncio.run(run()) == ("cachedContents/1", "cachedContents/2")


def test_a_cache_in_use_is_extended(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(prompt_cache.time, "monotonic", lambda: clock["now"])
    cache, caches = make_cache(ttl=900)

    async def run():
        cache.name_for("supervisor", "RULES", TOOLS)
        await settle(cache)
        clock["now"] += 600  # 300 s left: less than half the TTL
        name = cache.name_for("supervisor", "RULES", TOOLS)
        await settle(cache)
        return name

    assert asyncio.run(run()) == "cachedContents/1"
    assert caches.updated == ["cachedContents/1"]


def test_an_almost_expired_cache_is_not_used(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(prompt_cache.time, "monotonic", lambda: clock["now"])
    cache, caches = make_cache(ttl=900)

    async def run():
        cache.name_for("supervisor", "RULES", TOOLS)
        await settle(cache)
        clock["now"] += 870  # 30 s left: the request could arrive after it expires
        return cache.name_for("supervisor", "RULES", TOOLS)

    assert asyncio.run(run()) is None


def test_caching_is_switched_off_when_gemini_refuses():
    cache, caches = make_cache(fail="404 Not Found")  # the free tier has no context caching

    async def run():
        cache.name_for("supervisor", "RULES", TOOLS)
        await settle(cache)
        return cache.name_for("supervisor", "RULES", TOOLS)

    assert asyncio.run(run()) is None
    assert not cache._busy  # no new attempt until RETRY_AFTER_SECONDS have passed


def test_the_cached_model_keeps_its_settings():
    from langchain_google_genai import ChatGoogleGenerativeAI

    model = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite", google_api_key="test", streaming=True)
    model.callbacks = ["rate-limit-guard"]
    cached = model.model_copy(update={"cached_content": "cachedContents/1"})
    assert cached.cached_content == "cachedContents/1" and model.cached_content is None
    assert cached.streaming is True and cached.callbacks == ["rate-limit-guard"]


def test_a_cached_request_sends_only_the_live_part_and_the_conversation():
    """With cached_content, Gemini takes the system prompt and tools from the cache."""
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_google_genai import ChatGoogleGenerativeAI

    model = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite", google_api_key="test")
    messages = [
        SystemMessage(content="FIXED RULES"),
        HumanMessage(content="[Call details] ## Now ..."),
        HumanMessage(content="I need a doctor"),
    ]
    tools = prompt_cache._gemini_tools(TOOLS)

    plain = model._prepare_request(messages, tools=tools)
    assert "FIXED RULES" in str(plain["config"].system_instruction) and plain["config"].tools

    cached = model._prepare_request(messages, tools=tools, cached_content="cachedContents/1")
    assert cached["config"].cached_content == "cachedContents/1"
    assert cached["config"].system_instruction is None and not cached["config"].tools
    assert "Call details" in str(cached["contents"]) and "I need a doctor" in str(cached["contents"])
