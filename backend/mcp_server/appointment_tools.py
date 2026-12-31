import threading
from datetime import datetime

from backend.db.connection import get_session
from backend.models.patients import Patient
from backend.services.appointment_service import AppointmentService
from backend.services.hospital_clock import day_name, hospital_today, past_date_message
from backend.services.notifications import notify_appointment_event

DATE_FORMATS = ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d")

# What the model is told when a slot can't be used (see AppointmentService.slot_problem).
SLOT_MESSAGES = {
    "slot_not_found": "That slot doesn't exist. Check the free times again with list_available_slots.",
    "wrong_doctor": "That slot belongs to another doctor. Use a slot_id from list_available_slots for this doctor.",
    "wrong_date": "That slot is on a different day than the date given. Use a slot_id from list_available_slots for that date.",
    "slot_taken": "That slot is already booked. Offer another free time.",
    "slot_unavailable": "That slot is not available. Offer another free time.",
}

RESCHEDULE_ERRORS = {
    "not_found": "Appointment not found.",
    "bad_date": "Invalid date. Use YYYY-MM-DD.",
    **SLOT_MESSAGES,
}


def _parse_date(text):
    """Turn an ISO date/datetime string into a datetime, or None if invalid."""
    for date_format in DATE_FORMATS:
        try:
            return datetime.strptime(text, date_format)
        except (TypeError, ValueError):
            continue
    return None


def _format_whatsapp_message(event: str, patient, doctor_id: int | None, appt_day: str, appt_dt=None) -> str:
    """Friendly WhatsApp message matching the dashboard templates."""
    from backend.agents.directory import doctor_name
    from backend.agents.prompts import HOSPITAL_NAME
    from backend.services.knowledge_service import get_active_agent

    pname = (getattr(patient, "name", "") or "there").strip()
    doc = (doctor_name(doctor_id) if doctor_id else "") or "your doctor"
    active = None
    try:
        active = get_active_agent()
    except Exception:  # noqa: BLE001
        active = None
    hospital = (active or {}).get("business_name") or HOSPITAL_NAME

    when = appt_day
    if appt_dt is not None and (getattr(appt_dt, "hour", 0) or getattr(appt_dt, "minute", 0)):
        time_str = appt_dt.strftime("%I:%M %p").lstrip("0")
        when = f"{appt_day} at {time_str}"

    if event == "booked":
        return f"Hi {pname}, your appointment with {doc} at {hospital} is confirmed for {when}."
    if event == "rescheduled":
        return f"Hi {pname}, your appointment with {doc} at {hospital} has been rescheduled to {when}."
    if event == "cancelled":
        return f"Hi {pname}, your appointment with {doc} at {hospital} on {when} has been cancelled."
    return f"Hi {pname}, update for your appointment with {doc} at {hospital}: {when}."


def _appointment_dict(appointment):
    return {
        "id": appointment.id,
        "patient_id": appointment.patient_id,
        "doctor_id": appointment.doctor_id,
        "appointment_date": appointment.appointment_date.isoformat(),
        "day": day_name(appointment.appointment_date),  # how to say the date (with its real weekday)
        "slot_id": appointment.slot_id,
        "status": appointment.status,
    }


def register_appointment_tools(mcp):
    @mcp.tool()
    def book_appointment(
        patient_id: int,
        doctor_id: int,
        appointment_date: str,
        slot_id: int,
    ):
        """Book an appointment and mark its slot as occupied. appointment_date is
        YYYY-MM-DD; slot_id must be one of that doctor's free slots on that date
        (from list_available_slots)."""
        date = _parse_date(appointment_date)
        if date is None:
            return {
                "success": False,
                "message": "Invalid appointment_date. Use YYYY-MM-DD.",
            }
        problem = past_date_message(date.date())
        if problem:
            return {"success": False, "message": problem}

        with get_session() as db:
            service = AppointmentService(db)
            reason = service.slot_problem(doctor_id, date, slot_id)
            if reason:
                return {"success": False, "message": SLOT_MESSAGES[reason]}
            appointment = service.book_appointment(
                patient_id=patient_id,
                doctor_id=doctor_id,
                appointment_date=date,
                slot_id=slot_id,
            )
            if appointment is None:  # taken by another caller a moment ago
                return {"success": False, "message": SLOT_MESSAGES["slot_taken"]}
            # The slot is now occupied: it no longer shows in list_available_slots.
            info = _appointment_dict(appointment)
            patient = db.get(Patient, patient_id)
            patient_phone = patient.phone_number if patient else ""
            appt_id = appointment.id
            appt_date = info["appointment_date"]
            appt_day = info["day"]
            threading.Thread(
                target=notify_appointment_event,
                args=("booked",),
                kwargs={
                    "appointment_id": appt_id,
                    "patient_id": patient_id,
                    "doctor_id": doctor_id,
                    "appointment_date": appt_date,
                    "patient_phone": patient_phone,
                    "message": _format_whatsapp_message("booked", patient, doctor_id, appt_day, appointment.appointment_date),
                },
                daemon=True,
            ).start()
            return {"success": True, "appointment": info}

    @mcp.tool()
    def get_patient_appointments(patient_id: int):
        """List a patient's upcoming appointments (today or later, not cancelled)."""
        with get_session() as db:
            # Past and cancelled ones can't be changed; the model used to offer them anyway.
            appointments = AppointmentService(db).get_upcoming_for_patient(patient_id, hospital_today())
            return {
                "success": True,
                "appointments": [_appointment_dict(a) for a in appointments],
            }

    @mcp.tool()
    def cancel_appointment(appointment_id: int):
        """Cancel an existing appointment (frees its slot)."""
        with get_session() as db:
            appointment = AppointmentService(db).cancel_appointment(appointment_id)
            if appointment is None:
                return {"success": False, "message": "Appointment not found."}
            patient = db.get(Patient, appointment.patient_id)
            notify_appointment_event(
                "cancelled",
                appointment_id=appointment.id,
                patient_id=appointment.patient_id,
                doctor_id=appointment.doctor_id,
                appointment_date=appointment.appointment_date.isoformat(),
                patient_phone=(patient.phone_number if patient else ""),
                message=_format_whatsapp_message(
                    "cancelled",
                    patient,
                    appointment.doctor_id,
                    day_name(appointment.appointment_date),
                    appointment.appointment_date,
                ),
            )
            return {"success": True, "status": appointment.status}

    @mcp.tool()
    def reschedule_appointment(
        appointment_id: int,
        new_slot_id: int,
        new_appointment_date: str = "",
    ):
        """Move an appointment to a new slot (and optionally a new date,
        'YYYY-MM-DD'). Frees the old slot and books the new one."""
        new_date = None
        if new_appointment_date:
            new_date = _parse_date(new_appointment_date)
            if new_date is None:
                return {
                    "success": False,
                    "message": "Invalid new_appointment_date. Use YYYY-MM-DD.",
                }
            problem = past_date_message(new_date.date())
            if problem:
                return {"success": False, "message": problem}

        with get_session() as db:
            result = AppointmentService(db).reschedule_appointment(
                appointment_id=appointment_id,
                new_slot_id=new_slot_id,
                new_appointment_date=new_date,
            )
            if not result["ok"]:
                message = RESCHEDULE_ERRORS.get(result["reason"], "Could not reschedule.")
                return {"success": False, "message": message}
            info = _appointment_dict(result["appointment"])
            appt = result["appointment"]
            patient = db.get(Patient, appt.patient_id)
            notify_appointment_event(
                "rescheduled",
                appointment_id=appt.id,
                patient_id=appt.patient_id,
                doctor_id=appt.doctor_id,
                appointment_date=info["appointment_date"],
                patient_phone=(patient.phone_number if patient else ""),
                message=_format_whatsapp_message(
                    "rescheduled",
                    patient,
                    appt.doctor_id,
                    info["day"],
                    appt.appointment_date,
                ),
            )
            return {
                "success": True,
                "appointment": info,
            }

    @mcp.tool()
    def cancel_all_appointments(patient_id: int):
        """Cancel ALL upcoming scheduled appointments for a patient in one call.
        Use only after the caller explicitly confirms cancelling all appointments."""
        from backend.models.appointments import Appointment

        today = hospital_today()
        with get_session() as db:
            service = AppointmentService(db)
            upcoming = (
                db.query(Appointment)
                .filter(
                    Appointment.patient_id == patient_id,
                    Appointment.status == "Scheduled",
                    Appointment.appointment_date >= datetime.combine(today, datetime.min.time()),
                )
                .all()
            )
            if not upcoming:
                return {"success": False, "message": "No upcoming scheduled appointments found.", "cancelled_count": 0}
            ids = [a.id for a in upcoming]
            cancelled_ids = []
            for appt_id in ids:
                res = service.cancel_appointment(appt_id)
                if res is not None:
                    cancelled_ids.append(appt_id)
            return {
                "success": bool(cancelled_ids),
                "cancelled_count": len(cancelled_ids),
                "cancelled_ids": cancelled_ids,
            }