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
    "list_categories",
    "list_resources",
    "list_generic_slots",
    "search_catalog",
    "identify_contact",
    "check_open_now",
    "get_booking_details",
)
# Read-only public schedule/catalog lookups safe to share briefly across calls (tenant-scoped, invalidated on writes).
SHARED_READ_TOOLS = (
    "list_available_slots",
    "list_available_doctors",
    "list_generic_slots",
    "list_resources",
    "search_catalog",
)
# Tools that change the data a lookup returns.
CHANGING_TOOLS = (
    "book_appointment", "reschedule_appointment", "cancel_appointment", "cancel_all_appointments", "register_patient",
    "create_booking", "reschedule_booking", "cancel_booking", "cancel_all_bookings", "register_contact",
    "update_contact",
)

MEMORY_SECONDS = 120
SHARED_TTL_SECONDS = float(os.getenv("TOOL_SHARED_CACHE_SECONDS", "45"))
MAX_SHARED_ENTRIES_PER_TENANT = 256

# thread_id -> {(tool name, arguments as text): (time saved, answer)}
_answers: dict[str, dict] = {}
# (owner_id, agent_id, tool name, arguments as text) -> (time saved, answer)
_shared_answers: dict[tuple, tuple[float, object]] = {}


def _tenant_scope(owner_id: int | None = None, agent_id: int | None = None) -> tuple[int | None, int | None]:
    if owner_id is not None or agent_id is not None:
        return owner_id, agent_id
    try:
        from backend.services.tenant_context import current_call_context

        ctx = current_call_context.get()
        if ctx is not None:
            return ctx.owner_id, ctx.agent_id
    except Exception:  # noqa: BLE001
        pass
    return None, None


def _key(tool_name: str, arguments: dict):
    plain = {
        name: value
        for name, value in arguments.items()
        if name not in ("thread_id", "owner_id", "agent_id")
    }
    return tool_name, json.dumps(plain, sort_keys=True, default=str)


def _shared_key(tool_name: str, arguments: dict, owner_id: int | None = None, agent_id: int | None = None):
    oid, aid = _tenant_scope(owner_id, agent_id)
    name, args_json = _key(tool_name, arguments)
    return oid, aid, name, args_json


def clear_shared_cache(owner_id: int | None = None, agent_id: int | None = None) -> None:
    """Clear the shared schedule cache for one tenant/agent (or all when both are None)."""
    if owner_id is None and agent_id is None:
        _shared_answers.clear()
        return
    for key in [k for k in _shared_answers if (owner_id is None or k[0] == owner_id) and (agent_id is None or k[1] == agent_id)]:
        _shared_answers.pop(key, None)


def recall(thread_id: str, tool_name: str, arguments: dict, *, owner_id: int | None = None, agent_id: int | None = None):
    """The saved answer of this exact lookup (per-call first, then tenant-scoped shared TTL cache)."""
    if tool_name not in REMEMBERED_TOOLS:
        return None
    key = _key(tool_name, arguments)
    saved = _answers.get(thread_id, {}).get(key)
    if saved is not None and time.monotonic() - saved[0] <= MEMORY_SECONDS:
        return saved[1]
    if tool_name in SHARED_READ_TOOLS and SHARED_TTL_SECONDS > 0:
        skey = _shared_key(tool_name, arguments, owner_id, agent_id)
        shared = _shared_answers.get(skey)
        if shared is not None and time.monotonic() - shared[0] <= SHARED_TTL_SECONDS:
            return shared[1]
    return None


def remember(thread_id: str, tool_name: str, arguments: dict, answer, *, owner_id: int | None = None, agent_id: int | None = None) -> None:
    if tool_name not in REMEMBERED_TOOLS:
        return
    now = time.monotonic()
    key = _key(tool_name, arguments)
    _answers.setdefault(thread_id, {})[key] = (now, answer)
    if tool_name in SHARED_READ_TOOLS and SHARED_TTL_SECONDS > 0:
        skey = _shared_key(tool_name, arguments, owner_id, agent_id)
        oid = skey[0]
        tenant_keys = [k for k in _shared_answers if k[0] == oid]
        if len(tenant_keys) >= MAX_SHARED_ENTRIES_PER_TENANT and skey not in _shared_answers:
            oldest = min(tenant_keys, key=lambda k: _shared_answers[k][0])
            _shared_answers.pop(oldest, None)
        _shared_answers[skey] = (now, answer)


def forget_changed(thread_id: str, tool_name: str, *, owner_id: int | None = None, agent_id: int | None = None) -> None:
    """Drop saved answers for this call and tenant after a tool that changes the data."""
    if tool_name in CHANGING_TOOLS:
        _answers.pop(thread_id, None)
        if tool_name != "register_patient":
            oid, aid = _tenant_scope(owner_id, agent_id)
            clear_shared_cache(owner_id=oid, agent_id=aid)
