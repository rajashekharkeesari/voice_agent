"""Booking writes the appointment and marks the chosen slot as occupied, and only a matching slot can be chosen."""

from datetime import date, datetime, time

import pytest

from backend.mcp_server import appointment_tools, availability_tools
from backend.models.appointments import Appointment
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor
from backend.services import hospital_clock
from backend.services.appointment_service import AppointmentService
from backend.services.doctor_availability_service import DoctorAvailabilityService
from backend.tests.test_phone_and_dates import tools_using

DAY = datetime(2026, 10, 10)


@pytest.fixture()
def today_is_before_the_slots(monkeypatch):
    """The seeded slots are on 10 Oct 2026; pretend today is the day before."""
    monkeypatch.setattr(hospital_clock, "hospital_now", lambda: datetime(2026, 10, 9, 12, 0))
    monkeypatch.setattr(availability_tools, "hospital_now", lambda: datetime(2026, 10, 9, 12, 0))
    monkeypatch.setattr(availability_tools, "hospital_today", lambda: date(2026, 10, 9))


def status_of(session, slot):
    session.refresh(slot)
    return slot.status


def test_the_chosen_slot_becomes_occupied_and_the_appointment_gets_its_time(session, seeded):
    appointment = AppointmentService(session).book_appointment(
        seeded["patient"].id, seeded["doctor"].id, DAY, seeded["slot2"].id  # 09:30
    )
    assert status_of(session, seeded["slot2"]) == "booked"
    assert status_of(session, seeded["slot1"]) == "available"  # the other slot is untouched
    assert appointment.appointment_date == datetime(2026, 10, 10, 9, 30)  # the slot's own time
    assert appointment.slot_id == seeded["slot2"].id


def test_a_slot_of_another_doctor_is_refused_and_stays_free(session, seeded):
    other = Doctor(name="Dr. Other", department_id=seeded["dept"].id)
    session.add(other)
    session.commit()
    others_slot = DoctorSlot(doctor_id=other.id, date=date(2026, 10, 10), start_time=time(11), end_time=time(11, 30), status="available")
    session.add(others_slot)
    session.commit()

    service = AppointmentService(session)
    assert service.slot_problem(seeded["doctor"].id, DAY, others_slot.id) == "wrong_doctor"
    assert service.book_appointment(seeded["patient"].id, seeded["doctor"].id, DAY, others_slot.id) is None
    assert status_of(session, others_slot) == "available"  # the wrong slot is NOT marked occupied
    assert session.query(Appointment).count() == 0


def test_a_slot_of_another_day_is_refused_and_stays_free(session, seeded):
    next_day = DoctorSlot(doctor_id=seeded["doctor"].id, date=date(2026, 10, 11), start_time=time(9), end_time=time(9, 30), status="available")
    session.add(next_day)
    session.commit()

    service = AppointmentService(session)
    assert service.slot_problem(seeded["doctor"].id, DAY, next_day.id) == "wrong_date"
    assert service.book_appointment(seeded["patient"].id, seeded["doctor"].id, DAY, next_day.id) is None
    assert status_of(session, next_day) == "available"


def test_an_unknown_slot_is_refused(session, seeded):
    service = AppointmentService(session)
    assert service.slot_problem(seeded["doctor"].id, DAY, 9999) == "slot_not_found"
    assert service.book_appointment(seeded["patient"].id, seeded["doctor"].id, DAY, 9999) is None
    assert session.query(Appointment).count() == 0  # used to write an appointment for a slot that doesn't exist


def test_a_slot_is_occupied_for_the_next_caller(session, seeded):
    service = AppointmentService(session)
    service.book_appointment(seeded["patient"].id, seeded["doctor"].id, DAY, seeded["slot1"].id)
    assert service.slot_problem(seeded["doctor"].id, DAY, seeded["slot1"].id) == "slot_taken"


def test_the_slot_is_freed_if_the_appointment_cannot_be_written(session, seeded, monkeypatch):
    service = AppointmentService(session)

    def fail(**kwargs):
        raise RuntimeError("database error")

    monkeypatch.setattr(service.appointment_repository, "create", fail)
    with pytest.raises(RuntimeError):
        service.book_appointment(seeded["patient"].id, seeded["doctor"].id, DAY, seeded["slot1"].id)
    assert status_of(session, seeded["slot1"]) == "available"


def test_cancelling_twice_does_not_free_a_slot_somebody_else_booked(session, seeded):
    service = AppointmentService(session)
    first = service.book_appointment(seeded["patient"].id, seeded["doctor"].id, DAY, seeded["slot1"].id)
    service.cancel_appointment(first.id)
    assert status_of(session, seeded["slot1"]) == "available"

    service.book_appointment(seeded["patient"].id, seeded["doctor"].id, DAY, seeded["slot1"].id)  # a new caller takes it
    service.cancel_appointment(first.id)  # the old appointment is cancelled again
    assert status_of(session, seeded["slot1"]) == "booked"  # still occupied


def test_reschedule_needs_a_slot_of_the_same_doctor(session, seeded):
    other = Doctor(name="Dr. Other", department_id=seeded["dept"].id)
    session.add(other)
    session.commit()
    others_slot = DoctorSlot(doctor_id=other.id, date=date(2026, 10, 10), start_time=time(11), end_time=time(11, 30), status="available")
    session.add(others_slot)
    session.commit()

    service = AppointmentService(session)
    appointment = service.book_appointment(seeded["patient"].id, seeded["doctor"].id, DAY, seeded["slot1"].id)
    result = service.reschedule_appointment(appointment.id, others_slot.id)
    assert result == {"ok": False, "reason": "wrong_doctor"}
    assert status_of(session, seeded["slot1"]) == "booked"  # the appointment keeps its own slot
    assert status_of(session, others_slot) == "available"


def test_reschedule_without_a_date_moves_to_the_day_of_the_new_slot(session, seeded):
    next_day = DoctorSlot(doctor_id=seeded["doctor"].id, date=date(2026, 10, 11), start_time=time(14), end_time=time(14, 30), status="available")
    session.add(next_day)
    session.commit()

    service = AppointmentService(session)
    appointment = service.book_appointment(seeded["patient"].id, seeded["doctor"].id, DAY, seeded["slot1"].id)
    result = service.reschedule_appointment(appointment.id, next_day.id)
    assert result["ok"] is True
    assert result["appointment"].appointment_date == datetime(2026, 10, 11, 14, 0)
    assert status_of(session, seeded["slot1"]) == "available" and status_of(session, next_day) == "booked"


def test_booking_through_the_tool_occupies_the_slot(session, seeded, monkeypatch, today_is_before_the_slots):
    tools = tools_using(session, monkeypatch, appointment_tools, appointment_tools.register_appointment_tools)
    availability = tools_using(session, monkeypatch, availability_tools, availability_tools.register_availability_tools)

    before = availability["list_available_slots"](seeded["doctor"].id, "2026-10-10")
    assert [s["slot_id"] for s in before["slots"]] == [seeded["slot1"].id, seeded["slot2"].id]

    result = tools["book_appointment"](seeded["patient"].id, seeded["doctor"].id, "2026-10-10", seeded["slot1"].id)
    assert result["success"] is True and result["appointment"]["appointment_date"] == "2026-10-10T09:00:00"

    after = availability["list_available_slots"](seeded["doctor"].id, "2026-10-10")
    assert [s["slot_id"] for s in after["slots"]] == [seeded["slot2"].id]  # slot1 is occupied now


def test_the_tool_tells_the_model_why_a_slot_was_refused(session, seeded, monkeypatch, today_is_before_the_slots):
    tools = tools_using(session, monkeypatch, appointment_tools, appointment_tools.register_appointment_tools)
    taken = tools["book_appointment"](seeded["patient"].id, seeded["doctor"].id, "2026-10-10", seeded["slot1"].id)
    again = tools["book_appointment"](seeded["patient"].id, seeded["doctor"].id, "2026-10-10", seeded["slot1"].id)
    assert taken["success"] is True and again["success"] is False and "already booked" in again["message"]

    wrong_doctor = tools["book_appointment"](seeded["patient"].id, 999, "2026-10-10", seeded["slot2"].id)
    assert wrong_doctor["success"] is False and "another doctor" in wrong_doctor["message"]

    wrong_day = tools["book_appointment"](seeded["patient"].id, seeded["doctor"].id, "2026-10-12", seeded["slot2"].id)
    assert wrong_day["success"] is False and "different day" in wrong_day["message"]
