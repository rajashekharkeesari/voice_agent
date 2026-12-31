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
import os
import time

# Lookups whose answer can be reused. Same tool and same arguments = same answer.
REMEMBERED_TOOLS = (
    "list_available_slots",
    "list_available_doctors",
    "identify_patient",
    "find_patient_by_phone",
    "find_patient_by_name",
)
# Read-only public schedule lookups safe to share briefly across calls (invalidated on writes).
SHARED_READ_TOOLS = ("list_available_slots", "list_available_doctors")
# Tools that change the data a lookup returns.
CHANGING_TOOLS = ("book_appointment", "reschedule_appointment", "cancel_appointment", "register_patient")

MEMORY_SECONDS = 120
SHARED_TTL_SECONDS = float(os.getenv("TOOL_SHARED_CACHE_SECONDS", "45"))

# thread_id -> {(tool name, arguments as text): (time saved, answer)}
_answers: dict[str, dict] = {}
# {(tool name, arguments as text): (time saved, answer)} shared across calls for fast slot/doctor reads.
_shared_answers: dict = {}


def _key(tool_name: str, arguments: dict):
    plain = {name: value for name, value in arguments.items() if name != "thread_id"}
    return tool_name, json.dumps(plain, sort_keys=True, default=str)


def clear_shared_cache() -> None:
    """Clear the shared schedule cache (call after slots, leaves, or doctors change)."""
    _shared_answers.clear()


def recall(thread_id: str, tool_name: str, arguments: dict):
    """The saved answer of this exact lookup (per-call first, then short shared TTL cache)."""
    if tool_name not in REMEMBERED_TOOLS:
        return None
    key = _key(tool_name, arguments)
    saved = _answers.get(thread_id, {}).get(key)
    if saved is not None and time.monotonic() - saved[0] <= MEMORY_SECONDS:
        return saved[1]
    if tool_name in SHARED_READ_TOOLS and SHARED_TTL_SECONDS > 0:
        shared = _shared_answers.get(key)
        if shared is not None and time.monotonic() - shared[0] <= SHARED_TTL_SECONDS:
            return shared[1]
    return None


def remember(thread_id: str, tool_name: str, arguments: dict, answer) -> None:
    if tool_name not in REMEMBERED_TOOLS:
        return
    now = time.monotonic()
    key = _key(tool_name, arguments)
    _answers.setdefault(thread_id, {})[key] = (now, answer)
    if tool_name in SHARED_READ_TOOLS and SHARED_TTL_SECONDS > 0:
        _shared_answers[key] = (now, answer)


def forget_changed(thread_id: str, tool_name: str) -> None:
    """Drop saved answers after a tool that changes the data."""
    if tool_name in CHANGING_TOOLS:
        _answers.pop(thread_id, None)
        if tool_name != "register_patient":
            _shared_answers.clear()
