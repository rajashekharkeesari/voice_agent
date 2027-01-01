"""The record of a call: how details get into the graph state, and when the database gets them.

The details (patient, reason, doctor, date, booking result...) are fields of
HospitalState, so the nodes read them from the graph state (memory) and the
model never calls a tool to write them. Several places learn a detail during a
turn: routing (call type, reason), the tool wrappers (patient, doctor, offered
times, booking result). They all call record(), which hands the detail to the
node that is running (through the collector below). The node returns it as an
update of the graph state.

The database (call_states table) is written rarely, not on every update:
  - persist(): right after a booking, move or cancellation went through, so the
    most important facts are saved even if the call ends badly, and
  - save_record(): once, when the call ends, with the whole record.

A node uses record() like this:

    with collecting() as details:
        ... routing, run_turn (tools call record() on the way) ...
        return {"output": reply, **details}
"""

from contextlib import contextmanager
from contextvars import ContextVar

from loguru import logger

from backend.db.connection import get_session
from backend.services.call_state_service import CALL_STATE_FIELDS, CallStateService

# The details learned during the turn that is running. A ContextVar is private to
# one turn, even when several callers talk at the same time. It holds a dict, and
# the tool wrappers (which run in tasks of their own) add to that same dict.
_turn_details: ContextVar[dict | None] = ContextVar("turn_details", default=None)


@contextmanager
def collecting():
    """Collect the details learned in this turn. Yields the dict they are added to."""
    details: dict = {}
    token = _turn_details.set(details)
    try:
        yield details
    finally:
        _turn_details.reset(token)


_NEUTRAL_TO_LEGACY = {
    "contact_id": "patient_id",
    "contact_name": "patient_name",
    "contact_phone_number": "patient_phone_number",
    "existing_contact": "existing_patient",
    "resource_id": "doctor_id",
    "resource_name": "doctor_name",
    "booking_id": "appointment_id",
    "upcoming_bookings": "upcoming_appointments",
}


def _known(details: dict) -> dict:
    """Only the fields of the record that have a value (accepts both neutral & legacy keys)."""
    out: dict = {}
    for name, value in details.items():
        if value in (None, ""):
            continue
        col = _NEUTRAL_TO_LEGACY.get(name, name)
        if col in CALL_STATE_FIELDS:
            out[col] = value
    return out


def record(details: dict) -> dict:
    """Remember details of the call for the running node. Memory only: no database."""
    known = _known(details)
    collector = _turn_details.get()
    extra = details.get("extra")
    if collector is not None:
        if known:
            collector.update(known)
        if isinstance(extra, dict) and extra:
            merged = dict(collector.get("extra") or {})
            merged.update({k: v for k, v in extra.items() if v not in (None, "")})
            if merged:
                collector["extra"] = merged
    if isinstance(extra, dict) and extra:
        return {**known, "extra": extra}
    return known


def persist(thread_id: str, details: dict) -> None:
    """Write details to the call_states table now. Never raises: a database problem
    must not break the reply."""
    known = _known(details)
    if not known:
        return
    try:
        with get_session() as db:
            CallStateService(db).update(thread_id, **known)
    except Exception as error:  # noqa: BLE001
        logger.warning("Could not save the call details ({}).", error)


def save_record(thread_id: str, values: dict) -> None:
    """Write the whole record of a call to the database (when the call ends),
    and persist a compact returning-caller profile in the caller_profiles table."""
    persist(thread_id, values)
    owner_id = values.get("owner_id")
    contact_id = values.get("contact_id") or values.get("patient_id")
    phone = values.get("contact_phone_number") or values.get("patient_phone_number") or ""
    if not owner_id or (not contact_id and not phone):
        return
    try:
        from datetime import datetime, timezone
        from backend.services.generic_business_service import GenericBusinessService

        slots = values.get("slots") if isinstance(values.get("slots"), dict) else {}
        profile = {
            "last_language": values.get("language") or "",
            "last_call_type": values.get("call_type") or "",
            "last_resource_name": values.get("resource_name") or values.get("doctor_name") or "",
            "last_booking_status": values.get("booking_status") or "",
            "last_slots": {k: v for k, v in slots.items() if v not in (None, "", [], {})},
            "last_seen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        with get_session() as db:
            GenericBusinessService(db, owner_id=int(owner_id)).save_caller_profile(
                contact_id=int(contact_id) if contact_id else None,
                phone_number=str(phone),
                profile=profile,
            )
    except Exception as error:  # noqa: BLE001
        logger.warning("Could not save returning-caller profile ({}).", error)


def so_far() -> dict:
    """What the running turn has learned so far (empty outside a turn)."""
    return dict(_turn_details.get() or {})


def from_state(state) -> dict:
    """The record of the call, as the dict the prompt shows to the model."""
    data = {name: getattr(state, name, None) for name in CALL_STATE_FIELDS}
    extra = getattr(state, "extra", None)
    if isinstance(extra, dict) and extra:
        data["extra"] = extra
    return data
