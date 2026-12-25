"""Spoken phone numbers are searched as digits, and past dates are refused."""

from contextlib import contextmanager
from datetime import date, datetime, time

import pytest

from backend.mcp_server import appointment_tools, availability_tools, patients_tools
from backend.models.doctor_slot import DoctorSlot
from backend.services import hospital_clock
from backend.services.hospital_clock import next_date_with_day
from backend.services.patient_service import PatientService
from backend.services.phone_number import normalize_phone

TODAY = date(2026, 12, 19)


# ---------------------------------------------------------------------------
# Phone numbers
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "heard",
    [
        "nine three nine two five two three three nine three",
        "Nine, three, nine, two, five, two, three, three, nine, three.",
        "93925 23393",
        "939-252-3393",
        "+91 93925 23393",
        "09392523393",
        "nine three nine two five two double three nine three",
        "९३९२५२३३९३",  # Devanagari digits
        "नौ तीन नौ दो पांच दो तीन तीन नौ तीन",  # Hindi words
        "తొమ్మిది మూడు తొమ్మిది రెండు ఐదు రెండు మూడు మూడు తొమ్మిది మూడు",  # Telugu words
        "nine three nine two five 23393",  # words and digits mixed
    ],
)
def test_spoken_phone_numbers_become_digits(heard):
    assert normalize_phone(heard) == "9392523393"


def test_a_short_number_keeps_the_digits_it_has():
    assert normalize_phone("nine three nine two five") == "93925"
    assert normalize_phone("") == ""


def test_patient_is_found_from_spoken_digits(session):
    svc = PatientService(session)
    svc.register_patient("Raj Kumar", 30, "nine eight seven six five four three two one zero")
    assert svc.get_patient_by_phone("9876543210").name == "Raj Kumar"  # saved as digits
    result = svc.identify_patient("98765 43210", "Raj Kumar")
    assert result["found"] is True


def test_older_numbers_with_dashes_are_still_found(seeded, session):
    assert PatientService(session).get_patient_by_phone("555-0101").name == "Jane Doe"


class FakeMCP:
    """Collects the functions registered with @mcp.tool(), so they can be called directly."""

    def __init__(self):
        self.tools = {}

    def tool(self):
        def register(function):
            self.tools[function.__name__] = function
            return function

        return register


def tools_using(session, monkeypatch, module, register):
    @contextmanager
    def test_session():
        yield session

    monkeypatch.setattr(module, "get_session", test_session)
    mcp = FakeMCP()
    register(mcp)
    return mcp.tools


def test_tool_asks_again_when_digits_are_missing(session, monkeypatch):
    tools = tools_using(session, monkeypatch, patients_tools, patients_tools.register_patient_tools)
    result = tools["identify_patient"]("nine three nine two five", "Raj")
    assert result["reason"] == "invalid_phone" and result["digits_heard"] == "93925"
    assert tools["register_patient"]("Raj", 30, "4775 1436")["reason"] == "invalid_phone"


def test_tool_finds_a_patient_from_words(session, monkeypatch):
    PatientService(session).register_patient("Raj Kumar", 30, "9876543210")
    tools = tools_using(session, monkeypatch, patients_tools, patients_tools.register_patient_tools)
    result = tools["identify_patient"]("nine eight seven six five four three two one zero", "Raj Kumar")
    assert result["found"] is True


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------
def test_a_day_without_a_month_is_the_next_one():
    assert next_date_with_day(13, TODAY) == date(2027, 1, 13)  # the 13th has passed in December
    assert next_date_with_day(25, TODAY) == date(2026, 12, 25)
    assert next_date_with_day(19, TODAY) == date(2026, 12, 19)  # today itself
    assert next_date_with_day(30, date(2027, 2, 5)) == date(2027, 3, 30)  # February has no 30th


@pytest.fixture()
def frozen_today(monkeypatch):
    """Today is 19 December 2026, 15:00 at the hospital."""
    monkeypatch.setattr(hospital_clock, "hospital_now", lambda: datetime(2026, 12, 19, 15, 0))
    monkeypatch.setattr(availability_tools, "hospital_now", lambda: datetime(2026, 12, 19, 15, 0))
    monkeypatch.setattr(availability_tools, "hospital_today", lambda: TODAY)


def test_past_date_names_the_date_the_caller_meant(frozen_today):
    message = hospital_clock.past_date_message(date(2026, 12, 13))
    assert "in the past" in message and "2027-01-13" in message
    assert hospital_clock.past_date_message(TODAY) is None


def add_slot(session, doctor_id, day, hour):
    slot = DoctorSlot(doctor_id=doctor_id, date=day, start_time=time(hour), end_time=time(hour, 30), status="available")
    session.add(slot)
    session.commit()
    return slot


def test_slots_of_a_past_day_are_not_offered(seeded, session, monkeypatch, frozen_today):
    add_slot(session, seeded["doctor"].id, date(2026, 12, 14), 10)  # left over from an old seed
    tools = tools_using(session, monkeypatch, availability_tools, availability_tools.register_availability_tools)
    result = tools["list_available_slots"](seeded["doctor"].id, "2026-12-14")
    assert result["success"] is False and "2027-01-14" in result["message"]


def test_earlier_times_today_are_not_offered(seeded, session, monkeypatch, frozen_today):
    add_slot(session, seeded["doctor"].id, TODAY, 10)  # 10:00, already gone at 15:00
    later = add_slot(session, seeded["doctor"].id, TODAY, 16)
    tools = tools_using(session, monkeypatch, availability_tools, availability_tools.register_availability_tools)
    result = tools["list_available_slots"](seeded["doctor"].id, "2026-12-19")
    assert [slot["slot_id"] for slot in result["slots"]] == [later.id]


def test_booking_or_moving_to_a_past_date_is_refused(seeded, session, monkeypatch, frozen_today):
    tools = tools_using(session, monkeypatch, appointment_tools, appointment_tools.register_appointment_tools)
    booked = tools["book_appointment"](seeded["patient"].id, seeded["doctor"].id, "2026-12-14", seeded["slot1"].id)
    assert booked["success"] is False and "in the past" in booked["message"]
    moved = tools["reschedule_appointment"](1, seeded["slot2"].id, "2026-12-13")
    assert moved["success"] is False and "2027-01-13" in moved["message"]


def test_a_full_day_points_to_the_next_free_date(seeded, session, monkeypatch, frozen_today):
    doctor_id = seeded["doctor"].id
    add_slot(session, doctor_id, date(2026, 12, 23), 9)
    tools = tools_using(session, monkeypatch, availability_tools, availability_tools.register_availability_tools)
    result = tools["list_available_slots"](doctor_id, "2026-12-21")
    assert result["slots"] == [] and result["next_free_date"] == "2026-12-23"
    after_the_last = tools["list_available_slots"](doctor_id, "2027-01-13")
    assert after_the_last["next_free_date"] is None  # no slots made that far ahead


def test_prompt_says_which_month_a_day_number_is_in():
    assert hospital_clock.day_numbers_text(TODAY) == "19-31 = December 2026; 1-18 = January 2027"
    assert hospital_clock.day_numbers_text(date(2027, 2, 1)) == "1-28 = February 2027"


def test_only_upcoming_appointments_are_listed(seeded, session, monkeypatch, frozen_today):
    from backend.models.appointments import Appointment

    monkeypatch.setattr(appointment_tools, "hospital_today", lambda: TODAY)
    patient_id, doctor_id = seeded["patient"].id, seeded["doctor"].id
    for when, status in (
        (datetime(2026, 12, 14, 9), "Scheduled"),  # past
        (datetime(2026, 12, 21, 9), "Cancelled"),
        (datetime(2026, 12, 22, 9), "Scheduled"),  # the only one that can be changed
    ):
        session.add(Appointment(patient_id=patient_id, doctor_id=doctor_id, appointment_date=when,
                                slot_id=seeded["slot1"].id, status=status))
    session.commit()
    tools = tools_using(session, monkeypatch, appointment_tools, appointment_tools.register_appointment_tools)
    listed = tools["get_patient_appointments"](patient_id)["appointments"]
    assert [a["appointment_date"][:10] for a in listed] == ["2026-12-22"]


def test_a_full_day_also_returns_the_times_of_the_next_free_day(seeded, session, monkeypatch, frozen_today):
    doctor_id = seeded["doctor"].id
    later = add_slot(session, doctor_id, date(2026, 12, 23), 9)
    tools = tools_using(session, monkeypatch, availability_tools, availability_tools.register_availability_tools)
    result = tools["list_available_slots"](doctor_id, "2026-12-21")
    assert [slot["slot_id"] for slot in result["next_free_slots"]] == [later.id]
    assert "2026-12-23" in result["message"]
    nothing_later = tools["list_available_slots"](doctor_id, "2027-01-13")
    assert "next_free_slots" not in nothing_later and "another doctor" in nothing_later["message"]


def test_list_available_doctors_names_who_is_free(seeded, session, monkeypatch, frozen_today):
    doctor_id = seeded["doctor"].id
    add_slot(session, doctor_id, date(2026, 12, 21), 9)
    add_slot(session, doctor_id, date(2026, 12, 21), 10)
    tools = tools_using(session, monkeypatch, availability_tools, availability_tools.register_availability_tools)
    result = tools["list_available_doctors"]("2026-12-21")
    assert result["doctors"] == [
        {"doctor_id": doctor_id, "name": "Dr. Smith", "free_times": 2, "first_times": ["09:00", "10:00"]}
    ]
    assert tools["list_available_doctors"]("2026-12-21", "cardio")["doctors"] == result["doctors"]
    assert tools["list_available_doctors"]("2026-12-21", "skin")["doctors"] == []


def test_list_available_doctors_points_to_the_next_day_with_a_free_doctor(seeded, session, monkeypatch, frozen_today):
    add_slot(session, seeded["doctor"].id, date(2026, 12, 23), 9)
    tools = tools_using(session, monkeypatch, availability_tools, availability_tools.register_availability_tools)
    empty_day = tools["list_available_doctors"]("2026-12-21")
    assert empty_day["doctors"] == [] and empty_day["next_free_date"] == "2026-12-23"
    assert tools["list_available_doctors"]("2026-12-14")["success"] is False  # a past day


def test_no_record_tells_the_model_to_say_so_and_offer_registering(seeded, session, monkeypatch, frozen_today):
    tools = tools_using(session, monkeypatch, patients_tools, patients_tools.register_patient_tools)
    for result in (
        tools["identify_patient"]("9000000001", "Nobody Here"),
        tools["find_patient_by_phone"]("9000000001"),
    ):
        assert result["found"] is False and result["reason"] == "no_phone_match"
        assert result["message"] == patients_tools.NO_RECORD_MESSAGE

