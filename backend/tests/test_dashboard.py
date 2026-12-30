"""Phase 1 dashboard service: overview, bookings/cancel, callbacks, doctors & slots."""
from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.connection import Base
from backend.models.callback_request import CallbackRequest
from backend.models.doctor_slot import DoctorSlot
from backend.models.patients import Patient
from backend.services import dashboard_service
from backend.services.appointment_service import AppointmentService


def _memory_db(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    @contextmanager
    def fake_session():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr(dashboard_service, "get_session", fake_session)
    return fake_session


def test_dashboard_doctors_slots_bookings_and_callbacks(monkeypatch):
    fake_session = _memory_db(monkeypatch)

    dept = dashboard_service.create_department("Dermatology")
    doc = dashboard_service.create_doctor("Dr. Meera Iyer", dept["id"])
    today_str = dashboard_service.hospital_today().isoformat()

    gen = dashboard_service.generate_slots_for_date(doc["id"], today_str, "09:00", "10:30", 30)
    assert gen["created"] == 3
    # Re-running does not duplicate slots.
    assert dashboard_service.generate_slots_for_date(doc["id"], today_str, "09:00", "10:30", 30)["created"] == 0

    with fake_session() as db:
        patient = Patient(name="Raj", age=28, phone_number="9876543210")
        db.add(patient)
        db.flush()
        slot = db.query(DoctorSlot).filter(DoctorSlot.doctor_id == doc["id"]).first()
        appt = AppointmentService(db).book_appointment(
            patient_id=patient.id,
            doctor_id=doc["id"],
            appointment_date=datetime.combine(slot.date, slot.start_time),
            slot_id=slot.id,
        )
        cb = CallbackRequest(
            name="Anu",
            phone_number="9123456789",
            reason="Billing question",
            created_at="2026-12-30T10:00:00+00:00",
        )
        db.add(cb)
        db.commit()
        appt_id, slot_id, cb_id = appt.id, slot.id, cb.id

    overview = dashboard_service.get_overview()
    assert overview["today_bookings"] == 1
    assert overview["scheduled_bookings"] == 1
    assert overview["pending_callbacks"] == 1

    bookings = dashboard_service.list_bookings()
    assert len(bookings) == 1 and bookings[0]["doctor_name"] == "Dr. Meera Iyer"

    # Cancel booking -> slot becomes available again.
    cancelled = dashboard_service.cancel_booking(appt_id)
    assert cancelled["status"] == "Cancelled"
    with fake_session() as db:
        assert db.get(DoctorSlot, slot_id).status == "available"

    # Mark callback completed.
    updated_cb = dashboard_service.update_callback_status(cb_id, "completed")
    assert updated_cb["status"] == "completed"
    assert dashboard_service.get_overview()["pending_callbacks"] == 0
