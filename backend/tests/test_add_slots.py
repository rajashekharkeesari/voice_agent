"""add_slots builds the missing slots from the doctors' schedules, and leaves everything else alone."""

from datetime import date, time

import pytest

from backend.db.add_slots import _slot_times, add_slots
from backend.models.departments import Department
from backend.models.doctor_leaves import DoctorLeaves
from backend.models.doctor_schedules import DoctorSchedules
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor
from backend.models.hospital_closures import HospitalClosures
from backend.models.hospital_hours import HospitalHours

# 2026-12-25 is a Friday (Christmas, a closure), 26 Saturday, 27 Sunday, 28 Monday, 29 Tuesday.
FRIDAY, SATURDAY, SUNDAY, MONDAY, TUESDAY = (date(2026, 12, day) for day in (25, 26, 27, 28, 29))


@pytest.fixture()
def hospital(session):
    """One hospital with Sunday closed and Christmas a closure, and two doctors with weekly schedules."""
    for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"):
        session.add(HospitalHours(hospital_id=1, day_of_week=day, opening_time=time(8), closing_time=time(20), is_open=True))
    session.add(HospitalHours(hospital_id=1, day_of_week="Sunday", opening_time=time(0), closing_time=time(0), is_open=False))
    session.add(HospitalClosures(hospital_id=1, closure_day=FRIDAY, reason="Christmas"))
    department = Department(name="General Medicine")
    session.add(department)
    session.commit()

    morning = Doctor(name="Dr. Morning", department_id=department.id)
    child = Doctor(name="Dr. Child", department_id=department.id)
    session.add_all([morning, child])
    session.commit()
    for day in ("Monday", "Tuesday", "Friday", "Saturday", "Sunday"):  # Friday is a closure, Sunday closed
        session.add(DoctorSchedules(doctor_id=morning.id, schedule_day=day, start_time=time(9), end_time=time(11), slot_duration=30))
    session.add(DoctorSchedules(doctor_id=child.id, schedule_day="Monday", start_time=time(9), end_time=time(10), slot_duration=20))
    session.commit()
    return {"morning": morning, "child": child}


def slots_of(session, doctor, day):
    rows = session.query(DoctorSlot).filter(DoctorSlot.doctor_id == doctor.id, DoctorSlot.date == day).order_by(DoctorSlot.start_time).all()
    return [(row.start_time, row.end_time, row.status) for row in rows]


def test_slot_times_follow_the_length_of_a_slot():
    assert list(_slot_times(time(9), time(10), 20)) == [(time(9), time(9, 20)), (time(9, 20), time(9, 40)), (time(9, 40), time(10))]
    assert list(_slot_times(time(9), time(10), 30)) == [(time(9), time(9, 30)), (time(9, 30), time(10))]
    assert list(_slot_times(time(9), time(9, 40), 30)) == [(time(9), time(9, 30))]  # no half slot at the end


def test_slots_come_from_each_doctors_schedule(session, hospital):
    result = add_slots(session, MONDAY, TUESDAY)
    assert [start for start, _, _ in slots_of(session, hospital["morning"], MONDAY)] == [time(9), time(9, 30), time(10), time(10, 30)]
    assert [start for start, _, _ in slots_of(session, hospital["child"], MONDAY)] == [time(9), time(9, 20), time(9, 40)]  # 20-minute slots
    assert slots_of(session, hospital["child"], TUESDAY) == []  # not on the child doctor's schedule
    assert len(slots_of(session, hospital["morning"], TUESDAY)) == 4
    assert all(status == "available" for _, _, status in slots_of(session, hospital["morning"], MONDAY))
    assert result["added"] == 4 + 3 + 4 and result["per_day"][MONDAY] == 7


def test_closed_days_and_closures_get_no_slots(session, hospital):
    result = add_slots(session, FRIDAY, SUNDAY)
    assert slots_of(session, hospital["morning"], FRIDAY) == []  # Christmas
    assert slots_of(session, hospital["morning"], SUNDAY) == []  # the hospital is closed on Sunday
    assert len(slots_of(session, hospital["morning"], SATURDAY)) == 4
    assert set(result["per_day"]) == {SATURDAY}


def test_a_doctor_on_leave_gets_no_slots(session, hospital):
    session.add(DoctorLeaves(doctor_id=hospital["morning"].id, start_date=MONDAY, end_date=MONDAY, reason="Conference"))
    session.commit()
    add_slots(session, MONDAY, TUESDAY)
    assert slots_of(session, hospital["morning"], MONDAY) == []
    assert len(slots_of(session, hospital["morning"], TUESDAY)) == 4  # back the next day
    assert len(slots_of(session, hospital["child"], MONDAY)) == 3  # the other doctors are not affected


def test_running_it_again_adds_nothing(session, hospital):
    first = add_slots(session, MONDAY, TUESDAY)["added"]
    again = add_slots(session, MONDAY, TUESDAY)
    assert first > 0 and again == {"added": 0, "per_day": {}}
    assert session.query(DoctorSlot).count() == first


def test_existing_slots_are_kept_and_only_the_missing_ones_are_added(session, hospital):
    """A booked 09:30 slot stays booked; the rest of that morning is filled in around it."""
    session.add(DoctorSlot(doctor_id=hospital["morning"].id, date=MONDAY, start_time=time(9, 30), end_time=time(10), status="booked"))
    session.commit()
    add_slots(session, MONDAY, MONDAY)
    morning = slots_of(session, hospital["morning"], MONDAY)
    assert [start for start, _, _ in morning] == [time(9), time(9, 30), time(10), time(10, 30)]  # no duplicate 09:30
    assert [status for _, _, status in morning] == ["available", "booked", "available", "available"]


def test_days_outside_the_range_are_not_touched(session, hospital):
    add_slots(session, TUESDAY, TUESDAY)
    assert slots_of(session, hospital["morning"], MONDAY) == []
    assert len(slots_of(session, hospital["morning"], TUESDAY)) == 4
