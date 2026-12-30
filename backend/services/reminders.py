"""Outbound appointment reminder runner.

Run manually or from cron on EC2:
    python -m backend.services.reminders

Or trigger over HTTP via POST /api/reminders/run (with SESSIONS_API_KEY).
"""
from datetime import timedelta

from loguru import logger

from backend.db.connection import get_session
from backend.models.appointments import Appointment
from backend.models.doctors import Doctor
from backend.models.patients import Patient
from backend.services.hospital_clock import day_name, hospital_today
from backend.services.telephony import place_outbound_reminder


def find_upcoming_reminders(days_ahead: int = 1) -> list[dict]:
    """Return Scheduled appointments occurring on hospital_today() + days_ahead."""
    target_date = hospital_today() + timedelta(days=days_ahead)
    with get_session() as db:
        rows = (
            db.query(Appointment, Patient, Doctor)
            .join(Patient, Patient.id == Appointment.patient_id)
            .join(Doctor, Doctor.id == Appointment.doctor_id)
            .filter(Appointment.status == "Scheduled")
            .all()
        )
        reminders = []
        for appt, patient, doctor in rows:
            if appt.appointment_date.date() != target_date:
                continue
            when_text = f"{day_name(appt.appointment_date)} at {appt.appointment_date:%I:%M %p}"
            reminders.append(
                {
                    "appointment_id": appt.id,
                    "patient_id": patient.id,
                    "patient_name": patient.name,
                    "patient_phone": patient.phone_number,
                    "doctor_id": doctor.id,
                    "doctor_name": doctor.name,
                    "appointment_date": appt.appointment_date.isoformat(),
                    "message": (
                        f"Reminder: {patient.name}, you have an appointment with {doctor.name} "
                        f"on {when_text}. Reply or call us if you need to reschedule."
                    ),
                }
            )
        return reminders


def send_upcoming_reminders(days_ahead: int = 1) -> dict:
    """Find and trigger reminders for appointments on target date."""
    reminders = find_upcoming_reminders(days_ahead=days_ahead)
    results = []
    for item in reminders:
        outcome = place_outbound_reminder(
            to_phone=item["patient_phone"],
            message=item["message"],
            appointment_id=item["appointment_id"],
            patient_id=item["patient_id"],
            doctor_id=item["doctor_id"],
            appointment_date=item["appointment_date"],
        )
        results.append({"appointment_id": item["appointment_id"], **outcome})
    logger.info("Processed {} appointment reminders (days_ahead={}).", len(results), days_ahead)
    return {"count": len(results), "results": results}


if __name__ == "__main__":
    send_upcoming_reminders(days_ahead=1)
