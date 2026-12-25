"""Seed the database with sample hospital data for local testing.

Run from the project root:
    python -m backend.db.seed

Creates (only if the database has no doctors yet, so it's safe to re-run):
  - 1 hospital with weekly opening hours and upcoming closure days
  - 6 departments and 8 doctors
  - weekly schedules, plus one doctor on leave
  - bookable slots for the next 14 days, generated from the schedules
    (skipping Sundays, closure days and leave days)
  - 4 sample patients and 2 existing appointments

All dates are relative to today, so the data stays usable over time.
"""

from datetime import date, datetime, time, timedelta

from backend.db.connection import SessionLocal, init_db
from backend.models.appointments import Appointment
from backend.models.departments import Department
from backend.models.doctor_leaves import DoctorLeaves
from backend.models.doctor_schedules import DoctorSchedules
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor
from backend.models.hospital_closures import HospitalClosures
from backend.models.hospital_details import HospitalService
from backend.models.hospital_hours import HospitalHours
from backend.models.patients import Patient

SLOT_DAYS = 14  # how many days ahead to create slots for

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]

HOSPITAL = {"name": "City Care Hospital", "contact": "+91 80 4567 8900"}

# day_of_week -> (opening, closing, is_open)
HOSPITAL_HOURS = {
    "Monday": (time(8, 0), time(20, 0), True),
    "Tuesday": (time(8, 0), time(20, 0), True),
    "Wednesday": (time(8, 0), time(20, 0), True),
    "Thursday": (time(8, 0), time(20, 0), True),
    "Friday": (time(8, 0), time(20, 0), True),
    "Saturday": (time(9, 0), time(17, 0), True),
    "Sunday": (time(0, 0), time(0, 0), False),
}

DEPARTMENTS = [
    "General Medicine",
    "Cardiology",
    "Pediatrics",
    "Orthopedics",
    "Dermatology",
    "ENT",
]

# name, department, [(days, start, end, slot_minutes), ...]
DOCTORS = [
    ("Dr. Ananya Sharma", "General Medicine", [(WEEKDAYS, time(9, 0), time(13, 0), 30)]),
    ("Dr. Rahul Verma", "General Medicine", [(WEEKDAYS, time(14, 0), time(18, 0), 30), (["Saturday"], time(9, 0), time(13, 0), 30)]),
    ("Dr. Priya Nair", "Cardiology", [(["Monday", "Wednesday", "Friday"], time(10, 0), time(14, 0), 30)]),
    ("Dr. Arjun Mehta", "Cardiology", [(["Tuesday", "Thursday", "Saturday"], time(9, 0), time(12, 0), 30)]),
    ("Dr. Kavya Reddy", "Pediatrics", [(WEEKDAYS, time(9, 0), time(12, 0), 20), (["Saturday"], time(10, 0), time(13, 0), 20)]),
    ("Dr. Sanjay Gupta", "Orthopedics", [(["Monday", "Tuesday", "Thursday"], time(15, 0), time(19, 0), 30)]),
    ("Dr. Meera Iyer", "Dermatology", [(["Wednesday", "Friday", "Saturday"], time(11, 0), time(15, 0), 30)]),
    ("Dr. Vikram Singh", "ENT", [(["Monday", "Thursday"], time(9, 0), time(13, 0), 30)]),
]

PATIENTS = [
    ("Raj Kumar", 34, "9876543210"),
    ("Priya Patel", 28, "9123456780"),
    ("Amit Shah", 45, "9988776655"),
    ("Sunita Rao", 62, "9012345678"),
]


def _upcoming_closures(today: date) -> list[tuple[date, str]]:
    """Fixed public holidays that fall within the next year."""
    holidays = [
        ((1, 26), "Republic Day"),
        ((8, 15), "Independence Day"),
        ((10, 2), "Gandhi Jayanti"),
        ((12, 25), "Christmas"),
    ]
    closures = []
    for (month, day), reason in holidays:
        when = date(today.year, month, day)
        if when < today:
            when = date(today.year + 1, month, day)
        closures.append((when, reason))
    return sorted(closures)


def _time_slots(start: time, end: time, minutes: int):
    current = datetime.combine(date.min, start)
    finish = datetime.combine(date.min, end)
    step = timedelta(minutes=minutes)
    while current + step <= finish:
        yield current.time(), (current + step).time()
        current += step


def seed(session) -> dict:
    """Insert the sample data. Returns counts of what was created."""
    today = date.today()

    hospital = HospitalService(Hospital_name=HOSPITAL["name"], contact_no=HOSPITAL["contact"], is_active=True)
    session.add(hospital)
    session.flush()

    for day, (opening, closing, is_open) in HOSPITAL_HOURS.items():
        session.add(HospitalHours(hospital_id=hospital.id, day_of_week=day, opening_time=opening, closing_time=closing, is_open=is_open))

    closures = _upcoming_closures(today)
    closure_days = {when for when, _ in closures}
    for when, reason in closures:
        session.add(HospitalClosures(hospital_id=hospital.id, closure_day=when, reason=reason))

    departments = {}
    for name in DEPARTMENTS:
        departments[name] = Department(name=name)
        session.add(departments[name])
    session.flush()

    doctors = {}
    for name, department, schedules in DOCTORS:
        doctor = Doctor(name=name, department_id=departments[department].id)
        session.add(doctor)
        session.flush()
        doctors[name] = (doctor, schedules)
        for days, start, end, minutes in schedules:
            for day in days:
                session.add(DoctorSchedules(doctor_id=doctor.id, schedule_day=day, start_time=start, end_time=end, slot_duration=minutes))

    # One doctor on leave for three days later this week, to exercise "no slots".
    leave_doctor = doctors["Dr. Arjun Mehta"][0]
    leave_start = today + timedelta(days=4)
    leave_end = leave_start + timedelta(days=2)
    session.add(DoctorLeaves(doctor_id=leave_doctor.id, start_date=leave_start, end_date=leave_end, reason="Conference"))

    # Slots for the next SLOT_DAYS days, starting tomorrow.
    slot_count = 0
    first_slots = {}  # doctor name -> first slot (for sample appointments)
    for offset in range(1, SLOT_DAYS + 1):
        day = today + timedelta(days=offset)
        weekday = day.strftime("%A")
        if day in closure_days or not HOSPITAL_HOURS[weekday][2]:
            continue
        for name, (doctor, schedules) in doctors.items():
            if doctor.id == leave_doctor.id and leave_start <= day <= leave_end:
                continue
            for days, start, end, minutes in schedules:
                if weekday not in days:
                    continue
                for slot_start, slot_end in _time_slots(start, end, minutes):
                    slot = DoctorSlot(doctor_id=doctor.id, date=day, start_time=slot_start, end_time=slot_end, status="available")
                    session.add(slot)
                    slot_count += 1
                    first_slots.setdefault(name, slot)
    session.flush()

    patients = {}
    for name, age, phone in PATIENTS:
        patients[name] = Patient(name=name, age=age, phone_number=phone)
        session.add(patients[name])
    session.flush()

    # Existing appointments, so reschedule/cancel can be tried right away.
    appointment_count = 0
    for patient_name, doctor_name in (("Raj Kumar", "Dr. Ananya Sharma"), ("Sunita Rao", "Dr. Priya Nair")):
        slot = first_slots.get(doctor_name)
        if slot is None:
            continue
        slot.status = "booked"
        session.add(
            Appointment(
                patient_id=patients[patient_name].id,
                doctor_id=doctors[doctor_name][0].id,
                appointment_date=datetime.combine(slot.date, slot.start_time),
                slot_id=slot.id,
                status="Scheduled",
            )
        )
        appointment_count += 1

    session.commit()
    return {
        "hospitals": 1,
        "hospital_hours": len(HOSPITAL_HOURS),
        "hospital_closures": len(closures),
        "departments": len(departments),
        "doctors": len(doctors),
        "doctor_leaves": 1,
        "doctor_slots": slot_count,
        "patients": len(patients),
        "appointments": appointment_count,
    }


def main():
    init_db()  # make sure all tables exist
    session = SessionLocal()
    try:
        if session.query(Doctor).count() > 0:
            print("Database already has doctors; skipping seed (nothing changed).")
            return
        counts = seed(session)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    print("Sample data added:")
    for table, count in counts.items():
        print(f"  {table}: {count}")


if __name__ == "__main__":
    main()
