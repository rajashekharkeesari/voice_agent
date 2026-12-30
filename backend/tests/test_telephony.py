"""Telephony helpers: SIP Caller ID extraction, returning-caller lookup, transfer, reminders."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.connection import Base
from backend.models.appointments import Appointment
from backend.models.departments import Department
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor
from backend.models.patients import Patient
from backend.services import reminders, telephony


def test_extract_caller_phone_web_returns_empty():
    assert telephony.extract_caller_phone(SimpleNamespace(id="User-1234", attributes={})) == ""
    assert telephony.extract_caller_phone(None) == ""


def test_extract_caller_phone_from_sip_attribute():
    client = SimpleNamespace(id="caller-1", attributes={"sip.phoneNumber": "+919876543210"})
    assert telephony.extract_caller_phone(client) == "9876543210"


def test_extract_caller_phone_from_sip_identity():
    client = SimpleNamespace(id="sip_+919392523393", attributes={})
    assert telephony.extract_caller_phone(client) == "9392523393"


def test_transfer_sip_call_reports_missing_config(monkeypatch):
    monkeypatch.delenv("TRANSFER_PHONE_NUMBER", raising=False)
    result = asyncio.run(telephony.transfer_sip_call("room-1", "sip_123"))
    assert result["ok"] is False
    assert "TRANSFER_PHONE_NUMBER" in result["message"]


def test_lookup_and_reminders(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    from contextlib import contextmanager

    @contextmanager
    def fake_session():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr(telephony, "get_session", fake_session)
    monkeypatch.setattr(reminders, "get_session", fake_session)

    tomorrow = reminders.hospital_today() + timedelta(days=1)
    with fake_session() as db:
        dept = Department(name="Cardiology")
        db.add(dept)
        db.flush()
        doc = Doctor(name="Dr. Priya Nair", department_id=dept.id)
        pat = Patient(name="Rajasekhar", age=30, phone_number="9876543210")
        db.add_all([doc, pat])
        db.flush()
        slot = DoctorSlot(
            doctor_id=doc.id,
            date=tomorrow,
            start_time=datetime.strptime("10:00", "%H:%M").time(),
            end_time=datetime.strptime("10:30", "%H:%M").time(),
            status="booked",
        )
        db.add(slot)
        db.flush()
        db.add(
            Appointment(
                patient_id=pat.id,
                doctor_id=doc.id,
                appointment_date=datetime.combine(tomorrow, slot.start_time),
                slot_id=slot.id,
                status="Scheduled",
            )
        )
        db.commit()

    found = telephony.lookup_returning_caller("+919876543210")
    assert found is not None and found["patient_name"] == "Rajasekhar"

    items = reminders.find_upcoming_reminders(days_ahead=1)
    assert len(items) == 1
    assert items[0]["doctor_name"] == "Dr. Priya Nair"
    assert items[0]["patient_phone"] == "9876543210"
