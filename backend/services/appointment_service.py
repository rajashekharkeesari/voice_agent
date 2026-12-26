from datetime import datetime

from backend.Repositories.appointment_repository import AppointmentRepository
from backend.Repositories.doctor_availability_repository import (
    DoctorAvailabilityRepository,
)


# slot_problem() reason -> reschedule_appointment() reason
RESCHEDULE_REASONS = {"slot_not_found": "slot_unavailable", "slot_taken": "slot_unavailable"}


def _slot_start(slot) -> datetime:
    """The date and start time of a slot, as stored on the appointment."""
    return datetime.combine(slot.date, slot.start_time)


class AppointmentService:
    def __init__(self, session):
        self.session = session
        self.appointment_repository = AppointmentRepository(session)
        self.availability_repository = DoctorAvailabilityRepository(session)

    def slot_problem(self, doctor_id, appointment_date, slot_id, exclude_appointment_id=None, slot=None):
        """Why this slot can't be used for this doctor and date, or None if it can.

        One of: "slot_not_found", "wrong_doctor", "wrong_date", "slot_taken".
        Pass an already-fetched `slot` to avoid an extra DB round-trip.
        """
        if slot is None:
            slot = self.availability_repository.get_slot_by_id(slot_id)
        if slot is None:
            return "slot_not_found"
        if slot.doctor_id != doctor_id:
            return "wrong_doctor"
        if slot.date != appointment_date.date():
            return "wrong_date"
        if slot.status != "available":
            return "slot_taken"
        taken_by_other = self.appointment_repository.get_slot_appointment(
            doctor_id=doctor_id,
            appointment_date=_slot_start(slot),
            slot_id=slot_id,
            exclude_appointment_id=exclude_appointment_id,
        )
        return "slot_taken" if taken_by_other is not None else None

    def book_appointment(
        self, patient_id, doctor_id, appointment_date, slot_id, status="Scheduled"
    ):
        """Write the appointment and mark its slot as booked (occupied).

        The appointment gets the slot's own date and start time. Returns the
        Appointment, or None if the slot can't be used (see slot_problem).
        """
        slot = self.availability_repository.get_slot_by_id(slot_id)
        if self.slot_problem(doctor_id, appointment_date, slot_id, slot=slot) is not None:
            return None

        # Run slot update and appointment insert in ONE atomic DB transaction (saves ~3-4 round-trips).
        if self.availability_repository.book_slot(slot_id, commit=False) is None:
            return None  # someone booked it a moment ago

        try:
            appointment = self.appointment_repository.create(
                patient_id=patient_id,
                doctor_id=doctor_id,
                appointment_date=_slot_start(slot),
                slot_id=slot_id,
                status=status,
                commit=False,
            )
            self.session.commit()
            return appointment
        except Exception:
            self.session.rollback()
            raise

    def get_appointments_for_patient(self, patient_id):
        return self.appointment_repository.get_by_patient_id(patient_id)

    def get_upcoming_for_patient(self, patient_id, today):
        """The patient's appointments that can still be changed: today or later, not cancelled."""
        return [
            appointment
            for appointment in self.get_appointments_for_patient(patient_id)
            if appointment.status != "Cancelled" and appointment.appointment_date.date() >= today
        ]

    def get_patient_id_of(self, appointment_id):
        """The patient an appointment belongs to, or None if there is no such appointment."""
        appointment = self.appointment_repository.get_by_id(appointment_id)
        return appointment.patient_id if appointment is not None else None

    def cancel_appointment(self, appointment_id):
        """Cancel an appointment and free its slot. Returns None if not found."""
        appointment = self.appointment_repository.get_by_id(appointment_id)
        if appointment is None:
            return None

        # Free the slot only the first time. An already cancelled appointment no
        # longer owns it: someone else may have booked it since.
        if appointment.slot_id is not None and appointment.status != "Cancelled":
            self.availability_repository.release_slot(appointment.slot_id, commit=False)
        return self.appointment_repository.update(appointment, status="Cancelled", commit=True)

    def reschedule_appointment(
        self, appointment_id, new_slot_id, new_appointment_date=None
    ):
        """Move an appointment to a new slot (and optionally a new date).

        Returns {"ok": True, "appointment": <Appointment>} on success, or
        {"ok": False, "reason": <why>} where reason is one of:
        "not_found", "bad_date", "slot_unavailable", "wrong_doctor", "wrong_date".
        """
        appointment = self.appointment_repository.get_by_id(appointment_id)
        if appointment is None:
            return {"ok": False, "reason": "not_found"}

        new_slot = self.availability_repository.get_slot_by_id(new_slot_id)
        if new_appointment_date is None:
            # No date given: the day of the chosen slot (or the old date if there is no such slot).
            target_date = _slot_start(new_slot) if new_slot is not None else appointment.appointment_date
        elif isinstance(new_appointment_date, datetime):
            target_date = new_appointment_date
        else:
            return {"ok": False, "reason": "bad_date"}

        # The new slot must be this doctor's, on the target date, and free.
        problem = self.slot_problem(
            appointment.doctor_id,
            target_date,
            new_slot_id,
            exclude_appointment_id=appointment_id,
            slot=new_slot,
        )
        if problem is not None:
            return {"ok": False, "reason": RESCHEDULE_REASONS.get(problem, problem)}

        # Occupy the new slot, free the old one, and update the appointment in ONE transaction.
        if self.availability_repository.book_slot(new_slot_id, commit=False) is None:
            return {"ok": False, "reason": "slot_unavailable"}
        old_slot_id = appointment.slot_id
        if old_slot_id is not None and old_slot_id != new_slot_id and appointment.status != "Cancelled":
            self.availability_repository.release_slot(old_slot_id, commit=False)

        try:
            updated = self.appointment_repository.update(
                appointment,
                slot_id=new_slot_id,
                appointment_date=_slot_start(new_slot),
                status="Scheduled",
                commit=True,
            )
            return {"ok": True, "appointment": updated}
        except Exception:
            self.session.rollback()
            raise