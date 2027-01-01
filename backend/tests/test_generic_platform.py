"""Phase 2 & 3 tests: templates, migration, generic tenant-scoped service, and vocabulary isolation."""

from datetime import date, datetime, time
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.agents.prompts import MAX_CUSTOM_INSTRUCTIONS_CHARS, build_supervisor_prompt
from backend.db.connection import Base
from backend.models.appointments import Appointment
from backend.models.business import (
    Booking,
    Business,
    CatalogItem,
    Category,
    Contact,
    Resource,
    Slot,
)
from backend.models.departments import Department
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor
from backend.models.patients import Patient
from backend.models.user import User
from backend.nodes.filler import filler_for_business
from backend.services.business_migration import migrate_hospital_to_generic, rollback_hospital_migration
from backend.services.generic_business_service import GenericBusinessService
from backend.services.template_service import get_template, get_vocabulary, list_templates, reload_templates


def _sqlite_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


def test_all_eight_templates_valid():
    templates = reload_templates()
    expected = {
        "hospital", "clinic", "dental", "diagnostic_lab",
        "salon", "real_estate", "customer_support", "service_desk",
    }
    assert expected.issubset(set(templates.keys()))
    assert len(list_templates()) >= 8
    assert get_template("customer_support")["has_bookings"] is False
    assert get_template("salon")["identification_rule"] == "phone_only"
    assert get_vocabulary("real_estate", "en-IN")["booking"] == "site visit"


def test_hospital_migration_idempotent_and_reversible():
    db = _sqlite_db()
    u = User(email="h@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
    db.add(u)
    db.flush()
    dept = Department(name="Cardiology", owner_id=u.id)
    db.add(dept)
    db.flush()
    doc = Doctor(name="Dr. Priya Nair", department_id=dept.id, owner_id=u.id)
    pat = Patient(name="Raj Kumar", age=32, phone_number="9876543210", owner_id=u.id)
    db.add_all([doc, pat])
    db.flush()
    slot = DoctorSlot(doctor_id=doc.id, date=date(2027, 1, 5), start_time=time(9, 0), end_time=time(9, 30), status="booked")
    db.add(slot)
    db.flush()
    appt = Appointment(owner_id=u.id, patient_id=pat.id, doctor_id=doc.id, appointment_date=datetime(2027, 1, 5, 9, 0), slot_id=slot.id, status="Scheduled")
    db.add(appt)
    db.commit()

    first = migrate_hospital_to_generic(db, owner_id=u.id)
    assert first["businesses"] == 1
    assert first["categories"] == 1
    assert first["resources"] == 1
    assert first["slots"] == 1
    assert first["contacts"] == 1
    assert first["bookings"] == 1

    # Running a second time creates zero duplicates.
    second = migrate_hospital_to_generic(db, owner_id=u.id)
    assert all(v == 0 for v in second.values())

    # Rollback removes only migrated rows; legacy tables stay intact.
    rollback_hospital_migration(db)
    assert db.query(Booking).count() == 0
    assert db.query(Business).count() == 0
    assert db.query(Appointment).count() == 1
    assert db.query(Doctor).count() == 1


def test_generic_service_tenant_isolation_and_catalog_cap():
    db = _sqlite_db()
    u1 = User(email="t1@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
    u2 = User(email="t2@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
    db.add_all([u1, u2])
    db.flush()
    b1 = Business(owner_id=u1.id, name="Glow Salon", business_type="salon")
    b2 = Business(owner_id=u2.id, name="Prime Estates", business_type="real_estate")
    db.add_all([b1, b2])
    db.flush()
    c1 = Category(owner_id=u1.id, business_id=b1.id, name="Hair")
    db.add(c1)
    db.flush()
    r1 = Resource(owner_id=u1.id, business_id=b1.id, category_id=c1.id, name="Riya")
    db.add(r1)
    db.flush()
    s1 = Slot(owner_id=u1.id, business_id=b1.id, resource_id=r1.id, date=date(2027, 1, 6), start_time=time(10, 0), end_time=time(10, 45), status="available")
    ct1 = Contact(owner_id=u1.id, business_id=b1.id, name="Anil", phone_number="9999988888")
    db.add_all([s1, ct1])
    for i in range(5):
        db.add(CatalogItem(owner_id=u2.id, business_id=b2.id, item_type="listing", title=f"Flat {i}", locality="Gachibowli", price=1000000 + i))
    db.commit()

    svc1 = GenericBusinessService(db, owner_id=u1.id)
    svc2 = GenericBusinessService(db, owner_id=u2.id)

    # Tenant 2 cannot see or book tenant 1's resources/slots/contacts.
    assert svc2.list_categories()["categories"] == []
    assert svc2.list_resources()["resources"] == []
    assert svc2.list_available_slots(r1.id, date(2027, 1, 6))["success"] is False
    assert svc2.create_booking(ct1.id, r1.id, s1.id, datetime(2027, 1, 6, 10, 0))["success"] is False

    # Tenant 1 can book, then tenant 2 cannot cancel it.
    booked = svc1.create_booking(ct1.id, r1.id, s1.id, datetime(2027, 1, 6, 10, 0))
    assert booked["success"] is True
    bid = booked["booking"]["id"]
    assert svc2.cancel_booking(bid)["success"] is False
    assert svc1.cancel_booking(bid)["success"] is True

    # Real estate search_catalog returns at most 3 results.
    hits = svc2.search_catalog(locality="Gachibowli")
    assert hits["success"] is True and len(hits["items"]) == 3
    assert svc1.search_catalog(locality="Gachibowli")["items"] == []


@pytest.mark.parametrize("btype", ["salon", "real_estate", "customer_support"])
def test_non_hospital_prompts_and_fillers_have_no_hospital_words(btype):
    profile = {
        "id": 99,
        "agent_name": "Tara",
        "business_name": f"Demo {btype}",
        "business_type": btype,
        "custom_instructions": "x" * (MAX_CUSTOM_INSTRUCTIONS_CHARS + 500),
    }
    with (
        patch("backend.services.knowledge_service.get_active_agent", return_value=profile),
        patch("backend.services.knowledge_service.format_knowledge_block", return_value=""),
    ):
        prompt = build_supervisor_prompt("t-test", None, "en-IN", "Cardiology: Dr. Priya Nair (3)")
    for forbidden in ("Dr. Priya Nair", "Cardiology", "doctor_id", "Opening hours"):
        assert forbidden not in prompt
    assert "x" * (MAX_CUSTOM_INSTRUCTIONS_CHARS + 1) not in prompt
    assert "Safety" in prompt or "never" in prompt.lower()

    for lang in ("en-IN", "hi-IN", "te-IN"):
        line = filler_for_business(btype, "availability", lang)
        assert line and "doctor" not in line.lower() and "डॉक्टर" not in line and "డాక్టర్" not in line
