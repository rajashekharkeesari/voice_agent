"""Adds appointment slots up to a date, without touching what is there.

The slots come from the doctors' weekly schedules (the doctor_schedules table), the
same way db/seed.py makes them, and skip:
  - days the hospital is closed (hospital_hours, e.g. Sunday) and closure days (hospital_closures),
  - days a doctor is on leave (doctor_leaves),
  - slots that already exist (same doctor, day and start time), booked or not.
So it is safe to run again, and a day that already has slots only gets what is missing.

Run it from the project root:

    .\\voice_agent\\Scripts\\python.exe -m backend.db.add_slots --until 2027-01-01
    .\\voice_agent\\Scripts\\python.exe -m backend.db.add_slots --from 2027-01-04 --until 2027-01-15
"""

import argparse
from datetime import date, datetime, timedelta

from backend.db.connection import SessionLocal, init_db
from backend.models.doctor_leaves import DoctorLeaves
from backend.models.doctor_schedules import DoctorSchedules
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor
from backend.models.hospital_closures import HospitalClosures
from backend.models.hospital_hours import HospitalHours
from backend.services.hospital_clock import hospital_today


def _slot_times(start, end, minutes):
    """(start, end) of each slot between two times, e.g. 09:00-09:30, 09:30-10:00..."""
    current = datetime.combine(date.min, start)
    finish = datetime.combine(date.min, end)
    step = timedelta(minutes=minutes)
    while current + step <= finish:
        yield current.time(), (current + step).time()
        current += step


def add_slots(session, first_day: date, last_day: date) -> dict:
    """Add the missing slots from first_day to last_day (both included).

    Returns {"added": number of slots, "per_day": {date: number}}.
    """
    closed_weekdays = {row.day_of_week for row in session.query(HospitalHours).all() if not row.is_open}
    closure_days = {row.closure_day for row in session.query(HospitalClosures).all()}
    leaves = session.query(DoctorLeaves).all()
    schedules = session.query(DoctorSchedules).all()
    doctors = session.query(Doctor).all()

    existing = {
        (slot.doctor_id, slot.date, slot.start_time)
        for slot in session.query(DoctorSlot).filter(DoctorSlot.date >= first_day, DoctorSlot.date <= last_day)
    }

    per_day: dict[date, int] = {}
    day = first_day
    while day <= last_day:
        weekday = day.strftime("%A")
        if weekday not in closed_weekdays and day not in closure_days:
            for doctor in doctors:
                if any(leave.doctor_id == doctor.id and leave.start_date <= day <= leave.end_date for leave in leaves):
                    continue
                for schedule in schedules:
                    if schedule.doctor_id != doctor.id or schedule.schedule_day != weekday:
                        continue
                    for start, end in _slot_times(schedule.start_time, schedule.end_time, schedule.slot_duration):
                        if (doctor.id, day, start) in existing:
                            continue
                        session.add(DoctorSlot(doctor_id=doctor.id, date=day, start_time=start, end_time=end, status="available"))
                        per_day[day] = per_day.get(day, 0) + 1
        day += timedelta(days=1)

    session.commit()
    return {"added": sum(per_day.values()), "per_day": per_day}


def main():
    parser = argparse.ArgumentParser(description="Add the missing appointment slots up to a date.")
    parser.add_argument("--until", required=True, help="last day, YYYY-MM-DD (included)")
    parser.add_argument("--from", dest="first", help="first day, YYYY-MM-DD (default: tomorrow)")
    arguments = parser.parse_args()

    last_day = date.fromisoformat(arguments.until)
    first_day = date.fromisoformat(arguments.first) if arguments.first else hospital_today() + timedelta(days=1)

    init_db()
    session = SessionLocal()
    try:
        result = add_slots(session, first_day, last_day)
    finally:
        session.close()

    print(f"Added {result['added']} slots from {first_day} to {last_day}.")
    for day, count in sorted(result["per_day"].items()):
        print(f"  {day:%a %Y-%m-%d}: {count}")
    if not result["per_day"]:
        print("  Nothing to add: every day in that range already has its slots (or is closed).")


if __name__ == "__main__":
    main()
