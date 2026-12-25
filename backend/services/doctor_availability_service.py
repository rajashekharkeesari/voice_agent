from datetime import datetime

from backend.Repositories.doctor_availability_repository import (
    DoctorAvailabilityRepository,
)


class DoctorAvailabilityService:
    """Open appointment slots of a doctor."""

    def __init__(self, session):
        self.repository = DoctorAvailabilityRepository(session)

    def list_available_slots(self, doctor_id, date):
        """date can be a datetime.date or a 'YYYY-MM-DD' string.

        Raises ValueError if the string is not a valid date.
        """
        if isinstance(date, str):
            date = datetime.strptime(date, "%Y-%m-%d").date()
        return self.repository.get_available_slots(doctor_id, date)

    def next_free_date(self, doctor_id, after_date):
        """The doctor's next date with a free slot after after_date, or None."""
        return self.repository.next_date_with_free_slots(doctor_id, after_date)

    def doctors_with_free_slots(self, date, department_name="", after_time=None):
        """Doctors that have a free slot on date: [(doctor, [free slots])], by doctor name.

        after_time: leave out slots that start at or before this time (used for today).
        """
        by_doctor = {}
        for doctor, slot in self.repository.get_doctors_with_free_slots(date, department_name):
            if after_time is None or slot.start_time > after_time:
                by_doctor.setdefault(doctor.id, (doctor, []))[1].append(slot)
        return list(by_doctor.values())
