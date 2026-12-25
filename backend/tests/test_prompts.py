"""Prompt tests: the receptionist prompts are complete, carry live context, and
only reference tools that the MCP server actually exposes."""

import re
from pathlib import Path

import pytest

from backend.agents.prompts import (
    APPOINTMENT_TOOLS,
    SUPERVISOR_TOOLS,
    _now,
    build_appointment_prompt,
    build_supervisor_prompt,
)

MCP_DIR = Path(__file__).resolve().parents[1] / "mcp_server"
BUILDERS = [build_supervisor_prompt, build_appointment_prompt]


def _mcp_tool_names() -> set[str]:
    """Names of every @mcp.tool() function in backend/mcp_server/*_tools.py."""
    names = set()
    for path in MCP_DIR.glob("*_tools.py"):
        source = path.read_text(encoding="utf-8")
        names.update(re.findall(r"@mcp\.tool\(\)\s+(?:async\s+)?def\s+(\w+)", source))
    return names


def _referenced_tools(prompt: str, known: set[str]) -> set[str]:
    """Identifiers in the prompt that look like tool calls: name( ."""
    called = set(re.findall(r"\b([a-z]+(?:_[a-z]+)+)\(", prompt))
    mentioned = {name for name in known if re.search(rf"\b{name}\b", prompt)}
    return called | mentioned


@pytest.mark.parametrize("build", BUILDERS)
def test_prompt_has_live_context(build):
    state = {"patient_name": "Jane Doe", "patient_id": 7, "call_type": "book", "doctor_id": 0}
    prompt = build("thread-123", state)
    assert "thread-123" not in prompt  # the model has no tool that needs the call id
    assert _now().strftime("%Y-%m-%d") in prompt  # today's date for date math
    assert "patient name: Jane Doe" in prompt
    assert "patient_id: 7" in prompt
    assert "doctor_id:" not in prompt  # unset values (0/"") are not shown
    assert "{" not in prompt and "}" not in prompt  # no unfilled placeholders


@pytest.mark.parametrize("build", BUILDERS)
def test_prompt_without_state_says_call_is_new(build):
    assert "Nothing recorded yet" in build("t1")


@pytest.mark.parametrize("build", BUILDERS)
def test_prompt_only_references_real_tools(build):
    known = _mcp_tool_names()
    assert known, "no MCP tools found"
    referenced = _referenced_tools(build("t1"), known)
    unknown = referenced - known
    assert not unknown, f"prompt references tools the MCP server lacks: {unknown}"


@pytest.mark.parametrize(
    "build,tools",
    [(build_supervisor_prompt, SUPERVISOR_TOOLS), (build_appointment_prompt, APPOINTMENT_TOOLS)],
)
def test_each_node_prompt_matches_its_tools(build, tools):
    """A node's prompt describes every tool it gets, and no MCP tool it doesn't get."""
    known = _mcp_tool_names()
    assert set(tools) <= known, f"node tools the MCP server lacks: {set(tools) - known}"
    prompt = build("t1")
    missing = {name for name in tools if not re.search(rf"\b{name}\b", prompt)}
    assert not missing, f"tools the prompt doesn't describe: {missing}"
    extra = {name for name in known - set(tools) if re.search(rf"\b{name}\b", prompt)}
    assert not extra, f"prompt mentions tools this node doesn't get: {extra}"


def test_directory_goes_after_the_static_rules_and_before_the_live_context():
    """Static text first, so Gemini can reuse (cache) the start of the prompt."""
    prompt = build_supervisor_prompt("t1", {"patient_name": "Raj"}, "en-IN", "- Cardiology: Dr. Priya Nair (3)")
    assert prompt.index("## How to speak") < prompt.index("## Hospital directory") < prompt.index("## Now")
    assert prompt.index("## Reply language") < prompt.index("## Now")
    assert "Dr. Priya Nair (3)" in prompt


def test_static_start_is_the_same_for_every_call():
    """Only the end of the prompt depends on the call, language and time."""
    first = build_appointment_prompt("t1", {"patient_name": "Raj"}, "te-IN", "dir")
    second = build_appointment_prompt("t2", None, "en-IN", "dir")
    static_end = first.index("## Hospital directory")
    assert first[:static_end] == second[:static_end]


def test_supervisor_cannot_change_appointments():
    prompt = build_supervisor_prompt("t1")
    assert "You cannot book, reschedule or cancel appointments yourself" in prompt
    for tool in ("book_appointment", "reschedule_appointment", "cancel_appointment"):
        assert tool not in SUPERVISOR_TOOLS  # it doesn't get those tools at all


def test_appointment_prompt_has_full_tool_arguments():
    prompt = build_appointment_prompt("t1")
    assert 'book_appointment(patient_id,\n  doctor_id, appointment_date="YYYY-MM-DD", slot_id)' in prompt
    assert 'reschedule_appointment(appointment_id, new_slot_id,\n  new_appointment_date="YYYY-MM-DD")' in prompt
    assert "cancel_appointment(appointment_id)" in prompt
