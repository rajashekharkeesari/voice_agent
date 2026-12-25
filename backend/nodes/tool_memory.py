"""Remembers the answers of lookups during a call, so the same lookup isn't run twice.

In the recorded sessions 18 of 51 slot searches repeated an earlier one with the
same arguments (appointment lookups are not done by the model any more, see
patient_context.py). A repeat now gets the saved
answer at once: no call to the MCP server, and no spoken filler line.

The memory is cleared when something changes the data (a booking, a move, a
cancellation, a new patient), and an answer is only reused for MEMORY_SECONDS,
so another caller taking a slot is noticed.
"""

import json
import time

# Lookups whose answer can be reused. Same tool and same arguments = same answer.
REMEMBERED_TOOLS = (
    "list_available_slots",
    "list_available_doctors",
    "identify_patient",
    "find_patient_by_phone",
    "find_patient_by_name",
)
# Tools that change the data a lookup returns.
CHANGING_TOOLS = ("book_appointment", "reschedule_appointment", "cancel_appointment", "register_patient")

MEMORY_SECONDS = 120

# thread_id -> {(tool name, arguments as text): (time saved, answer)}
_answers: dict[str, dict] = {}


def _key(tool_name: str, arguments: dict):
    plain = {name: value for name, value in arguments.items() if name != "thread_id"}
    return tool_name, json.dumps(plain, sort_keys=True, default=str)


def recall(thread_id: str, tool_name: str, arguments: dict):
    """The saved answer of this exact lookup in this call, or None."""
    if tool_name not in REMEMBERED_TOOLS:
        return None
    saved = _answers.get(thread_id, {}).get(_key(tool_name, arguments))
    if saved is None or time.monotonic() - saved[0] > MEMORY_SECONDS:
        return None
    return saved[1]


def remember(thread_id: str, tool_name: str, arguments: dict, answer) -> None:
    if tool_name in REMEMBERED_TOOLS:
        _answers.setdefault(thread_id, {})[_key(tool_name, arguments)] = (time.monotonic(), answer)


def forget_changed(thread_id: str, tool_name: str) -> None:
    """Drop every saved answer of this call after a tool that changes the data."""
    if tool_name in CHANGING_TOOLS:
        _answers.pop(thread_id, None)
