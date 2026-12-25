"""Cost tests: short replies, and tools loaded once.
(Session cost counting is tested in test_session_cost.py.)"""

import asyncio

import pytest

import backend.nodes.agent_runner as agent_runner
from backend.agents.prompts import build_appointment_prompt, build_supervisor_prompt


@pytest.mark.parametrize("build", [build_supervisor_prompt, build_appointment_prompt])
def test_prompts_ask_for_short_replies(build):
    prompt = build("t1")
    assert "Keep every reply SHORT" in prompt
    assert "never more than 160" in prompt
    assert "Never list more than three things" in prompt


def test_tools_are_loaded_once(monkeypatch):
    calls = []

    async def fake_get_mcp_tools():
        calls.append(1)
        return ["tool_a", "tool_b"]

    monkeypatch.setattr(agent_runner, "get_mcp_tools", fake_get_mcp_tools)
    monkeypatch.setattr(agent_runner, "_tools_cache", [])

    async def run():
        first = await agent_runner._load_tools()
        second = await agent_runner._load_tools()
        return first, second

    first, second = asyncio.run(run())
    assert first == second == ["tool_a", "tool_b"]
    assert len(calls) == 1


def test_missing_tools_are_retried_on_the_next_turn(monkeypatch):
    calls = []

    async def failing_get_mcp_tools():
        calls.append(1)
        raise ConnectionError("MCP server is down")

    monkeypatch.setattr(agent_runner, "get_mcp_tools", failing_get_mcp_tools)
    monkeypatch.setattr(agent_runner, "_tools_cache", [])

    async def run():
        return await agent_runner._load_tools(), await agent_runner._load_tools()

    first, second = asyncio.run(run())
    assert first == second == []
    assert len(calls) == 2  # the empty result was not cached
