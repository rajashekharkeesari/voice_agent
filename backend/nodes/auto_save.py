"""Saves call details straight from tool results.

Before, the model looked something up (for example identify_patient) and then
had to call update_call_state to save what it found. That second call cost an
extra model request on almost every turn. Now the code saves those details
itself, right after the tool returns, so the model can answer at once.
"""

import json

from loguru import logger

from backend.agents.directory import doctor_name
from backend.nodes.call_details import persist, record
from backend.nodes.confirmation import ACTION_TOOLS
from backend.nodes.patient_context import context_after
from backend.services.hospital_clock import day_name
from backend.services.transliterate import name_in_english_letters


def as_dict(result) -> dict:
    """Tool results arrive as a dict, or as JSON text."""
    if isinstance(result, dict):
        return result
    try:
        parsed = json.loads(result)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _patient_details(patient: dict, existing: str) -> dict:
    return {
        "patient_id": patient.get("id"),
        # One fixed English spelling: a name stored as "केसरी राजा शेखर" was said differently every turn.
        "patient_name": name_in_english_letters(patient.get("name") or "") or patient.get("name"),
        "patient_phone_number": patient.get("phone_number"),
        "existing_patient": existing,
    }


# What "offered" says once the offer has been used (a booking or cancellation went through).
# The prompt does not show it.
USED = "-"
MAX_OFFERED = 8  # a voice call offers three times; this only bounds the prompt


def _booking_status(what: str, appointment: dict) -> str:
    """"booked: Dr. Priya Nair on 2026-12-24 09:00 (appointment_id 17)" """
    doctor = doctor_name(appointment.get("doctor_id")) or f"doctor_id {appointment.get('doctor_id')}"
    when = appointment["appointment_date"][:16].replace("T", " ")
    return f"{what}: {doctor} on {day_name(when)}, {when} (appointment_id {appointment['id']})"


def _offered_slots(arguments: dict, slots: list, date=None) -> str:
    """"free times of doctor_id 1 on Thursday 24 December (2026-12-24): 09:00 = slot_id 366, ..." """
    day = date or arguments.get("date")
    where = f"doctor_id {arguments.get('doctor_id')} on {day_name(day)} ({day})"
    if not slots:
        return f"no free times for {where}"
    times = ", ".join(f"{slot['start_time'][:5]} = slot_id {slot['slot_id']}" for slot in slots[:MAX_OFFERED])
    return f"free times of {where}: {times}"


def details_from_tool(tool_name: str, arguments: dict, result) -> dict:
    """The call details a tool result tells us, ready for CallStateService.update().

    Returns {} when there is nothing certain to save.
    """
    data = as_dict(result)

    if tool_name == "identify_patient" and data.get("found"):
        return _patient_details(data["patient"], existing="yes")

    if tool_name == "register_patient" and data.get("success"):
        return _patient_details(data["patient"], existing="no")

    if tool_name == "find_doctor_by_name":
        doctors = data.get("doctors") or []
        if len(doctors) == 1:  # only save it when the match is certain
            return {"doctor_id": doctors[0]["id"], "doctor_name": doctors[0]["name"]}

    if tool_name == "list_available_slots" and data.get("success"):
        # A day with no free times: the tool also returns the next day that has some, and that
        # is the day the bot offers, so that is the day to remember.
        date = arguments.get("date")
        slots = data.get("slots") or []
        if not slots and data.get("next_free_slots"):
            date, slots = data["next_free_date"], data["next_free_slots"]
        return {
            "doctor_id": arguments.get("doctor_id"),
            "doctor_name": doctor_name(arguments.get("doctor_id")),
            "preferred_date": date,
            "offered": _offered_slots(arguments, slots, date),
        }

    if tool_name in ("book_appointment", "reschedule_appointment") and data.get("success"):
        appointment = data["appointment"]
        what = "booked" if tool_name == "book_appointment" else "rescheduled"
        return {
            "appointment_id": appointment["id"],
            "doctor_id": appointment.get("doctor_id"),
            "doctor_name": doctor_name(appointment.get("doctor_id")),
            "slot_id": appointment["slot_id"],
            "preferred_date": appointment["appointment_date"][:10],
            "booking_status": _booking_status(what, appointment),
            "offered": USED,
            "confirmed": "yes",
            "stage": "done",
        }

    if tool_name == "cancel_appointment" and data.get("success"):
        return {
            "appointment_id": arguments.get("appointment_id"),
            "booking_status": f"cancelled: appointment_id {arguments.get('appointment_id')}",
            "offered": USED,
            "confirmed": "yes",
            "stage": "done",
        }

    # ---- Generic multi-tenant MCP tools (all non-hospital verticals) --------
    if tool_name == "identify_contact" and data.get("found"):
        return _patient_details(data["contact"], existing="yes")

    if tool_name == "register_contact" and data.get("success"):
        return _patient_details(data["contact"], existing="no")

    if tool_name == "find_resource":
        matches = data.get("resources") or data.get("matches") or []
        if len(matches) == 1:
            return {"doctor_id": matches[0]["id"], "doctor_name": matches[0]["name"]}

    if tool_name == "list_generic_slots" and data.get("success"):
        date = arguments.get("date")
        slots = data.get("slots") or []
        rid = arguments.get("resource_id")
        times = ", ".join(
            f"{str(s.get('start_time') or s.get('start') or '')[:5]} = slot_id {s.get('id') or s.get('slot_id')}"
            for s in slots[:MAX_OFFERED]
        )
        where = f"resource_id {rid} on {day_name(date)} ({date})"
        return {
            "doctor_id": rid,
            "preferred_date": date,
            "offered": f"free times of {where}: {times}" if slots else f"no free times for {where}",
        }

    if tool_name in ("create_booking", "reschedule_booking") and data.get("success"):
        booking = data.get("booking") or {}
        what = "booked" if tool_name == "create_booking" else "rescheduled"
        bid = booking.get("id")
        bdate = str(booking.get("booking_date") or arguments.get("booking_date") or arguments.get("new_booking_date") or "")[:10]
        return {
            "appointment_id": bid,
            "doctor_id": booking.get("resource_id") or arguments.get("resource_id"),
            "slot_id": booking.get("slot_id") or arguments.get("slot_id") or arguments.get("new_slot_id"),
            "preferred_date": bdate,
            "booking_status": f"{what}: booking_id {bid}" + (f" on {bdate}" if bdate else ""),
            "offered": USED,
            "confirmed": "yes",
            "stage": "done",
        }

    if tool_name == "cancel_booking" and data.get("success"):
        return {
            "appointment_id": arguments.get("booking_id"),
            "booking_status": f"cancelled: booking_id {arguments.get('booking_id')}",
            "offered": USED,
            "confirmed": "yes",
            "stage": "done",
        }

    if tool_name == "cancel_all_bookings" and data.get("success"):
        return {
            "booking_status": f"cancelled_all: {data.get('cancelled_count', 0)} bookings",
            "offered": USED,
            "confirmed": "yes",
            "stage": "done",
        }

    if tool_name == "search_catalog" and data.get("success"):
        extra = {
            k: v
            for k, v in {
                "catalog_query": arguments.get("query"),
                "catalog_locality": arguments.get("locality"),
                "catalog_category": arguments.get("category"),
                "catalog_max_price": arguments.get("max_price"),
            }.items()
            if v not in (None, "")
        }
        return {"extra": extra} if extra else {}

    if tool_name == "join_waitlist" and data.get("success"):
        return {"extra": {"waitlist_id": data.get("waitlist_id"), "waitlist_reason": data.get("reason")}}

    if tool_name == "create_callback" and data.get("success"):
        return {"extra": {"callback_id": data.get("callback_id")}}

    return {}


def save_tool_result(thread_id: str, tool_name: str, arguments: dict, result) -> dict:
    """Record what a tool result tells us about the call, and return what was recorded
    ({} if nothing). Never raises.

    It goes into the record of the call (graph state). When the patient has just been
    verified, or an appointment was booked, moved or cancelled, the patient's upcoming
    appointments are read and recorded too (patient_context.py). A booking, move or
    cancellation is also written to the database at once, as the call could end badly.
    """
    try:
        details = details_from_tool(tool_name, arguments, result)
        if details:
            details.update(context_after(tool_name, arguments, details))
            record(details)
            if tool_name in ACTION_TOOLS:
                persist(thread_id, details)
        return details
    except Exception as error:  # noqa: BLE001 - saving must never break the reply
        logger.warning("Could not auto-save the result of {} ({}).", tool_name, error)
        return {}
