"""Loads what we know about the patient into the call record, so the model needn't look it up.

Once the caller is verified (identify_patient found them, or register_patient
made them), the code reads their upcoming appointments and puts them in the
record of the call (HospitalState.upcoming_appointments). After every booking,
move or cancellation the list is read again. So "cancel my appointment" needs
no lookup tool: the model finds the appointment and its id in the record.

The model keeps no get_patient_appointments tool for this. In the recorded
sessions it ran 24 times, and 11 of those repeated an earlier lookup; each one
cost a model request (1 to 3 seconds).

The lookup runs only after the name has been checked (identify_patient found),
never on a phone number alone: the appointments are the patient's private data.
"""

from backend.agents.directory import doctor_name
from backend.db.connection import get_session
from backend.nodes.confirmation import ACTION_TOOLS
from backend.services.appointment_service import AppointmentService
from backend.services.hospital_clock import day_name, hospital_today

MAX_LISTED = 8  # a voice call reads out three at most; this only bounds the prompt
NONE_UPCOMING = "none"


def upcoming_text(appointments: list) -> str:
    """"appointment_id 12 = Dr. Priya Nair on 2026-12-23 10:00; appointment_id 14 = ..." """
    if not appointments:
        return NONE_UPCOMING
    lines = []
    for appointment in appointments[:MAX_LISTED]:
        doctor = doctor_name(appointment.doctor_id) or f"doctor_id {appointment.doctor_id}"
        lines.append(
            f"appointment_id {appointment.id} = {doctor} on {day_name(appointment.appointment_date)}, "
            f"{appointment.appointment_date:%Y-%m-%d %H:%M}"
        )
    return "; ".join(lines)


def load_upcoming(patient_id: int) -> dict:
    """The record entries for this patient's upcoming appointments."""
    with get_session() as db:
        appointments = AppointmentService(db).get_upcoming_for_patient(patient_id, hospital_today())
    details = {"upcoming_appointments": upcoming_text(appointments)}
    if len(appointments) == 1:  # only one: "cancel it" can only mean this one
        details["appointment_id"] = appointments[0].id
    return details


def patient_of(tool_name: str, arguments: dict, details: dict):
    """The patient whose appointments changed or were verified, or None."""
    if tool_name in ("identify_patient", "register_patient"):
        return details.get("patient_id")
    if tool_name == "book_appointment":
        return arguments.get("patient_id")
    if tool_name in ACTION_TOOLS and arguments.get("appointment_id"):
        with get_session() as db:  # a move or a cancellation names the appointment, not the patient
            return AppointmentService(db).get_patient_id_of(arguments["appointment_id"])
    return None


def context_after(tool_name: str, arguments: dict, details: dict) -> dict:
    """Extra record entries to save after this tool: the patient's upcoming appointments."""
    patient_id = patient_of(tool_name, arguments, details)
    return load_upcoming(patient_id) if patient_id else {}
