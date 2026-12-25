from backend.models.departments import Department
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor


class DoctorAvailabilityRepository:
    """Reads and updates a doctor's bookable time slots."""

    def __init__(self, session):
        self.session = session

    def get_available_slots(self, doctor_id, date):
        return (
            self.session.query(DoctorSlot)
            .filter(
                DoctorSlot.doctor_id == doctor_id,
                DoctorSlot.date == date,
                DoctorSlot.status == "available",
            )
            .order_by(DoctorSlot.start_time)
            .all()
        )

    def next_date_with_free_slots(self, doctor_id, after_date):
        """The first date after after_date with an available slot, or None."""
        row = (
            self.session.query(DoctorSlot.date)
            .filter(
                DoctorSlot.doctor_id == doctor_id,
                DoctorSlot.date > after_date,
                DoctorSlot.status == "available",
            )
            .order_by(DoctorSlot.date)
            .first()
        )
        return row[0] if row else None

    def get_doctors_with_free_slots(self, date, department_name=""):
        """(doctor, free slots of that day) for every doctor with a free slot on date.

        department_name is a part of a department name ("cardio"); empty = all departments.
        """
        query = (
            self.session.query(Doctor, DoctorSlot)
            .join(DoctorSlot, DoctorSlot.doctor_id == Doctor.id)
            .filter(DoctorSlot.date == date, DoctorSlot.status == "available")
        )
        if department_name:
            query = query.join(Department, Department.id == Doctor.department_id).filter(
                Department.name.ilike(f"%{department_name}%")
            )
        return query.order_by(Doctor.name, DoctorSlot.start_time).all()

    def get_slot_by_id(self, slot_id):
        return self.session.get(DoctorSlot, slot_id)

    def book_slot(self, slot_id):
        """Mark an available slot as booked. Returns None if it can't be booked."""
        slot = self.get_slot_by_id(slot_id)
        if slot is None or slot.status != "available":
            return None
        return self._set_status(slot, "booked")

    def release_slot(self, slot_id):
        """Make a slot available again (used when cancelling or moving)."""
        slot = self.get_slot_by_id(slot_id)
        if slot is None:
            return None
        return self._set_status(slot, "available")

    def _set_status(self, slot, status):
        slot.status = status
        self.session.commit()
        self.session.refresh(slot)
        return slot