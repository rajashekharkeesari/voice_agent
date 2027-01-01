"""Idempotent, reversible migration from legacy hospital tables into the generic business model.

Leaves all legacy hospital tables intact (no drops, no deletes).
Every migrated row stores `legacy_source` (e.g. "doctor:3") so reruns skip existing
records and rollback_hospital_migration() can undo only migrated rows cleanly.
"""

from __future__ import annotations

import json

from backend.models.appointments import Appointment
from backend.models.business import (
    Booking,
    Business,
    BusinessClosure,
    BusinessHours,
    Category,
    Contact,
    Resource,
    Slot,
)
from backend.models.departments import Department
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor
from backend.models.hospital_closures import HospitalClosures
from backend.models.hospital_hours import HospitalHours
from backend.models.patients import Patient


def migrate_hospital_to_generic(db, *, owner_id: int | None = None, business_name: str = "Sunrise Hospital") -> dict:
    """Copy legacy hospital rows into generic tables idempotently. Returns counts created."""
    created = {
        "businesses": 0,
        "hours": 0,
        "closures": 0,
        "categories": 0,
        "resources": 0,
        "slots": 0,
        "contacts": 0,
        "bookings": 0,
    }

    biz_key = f"hospital:{owner_id if owner_id is not None else 'legacy'}"
    biz = db.query(Business).filter(Business.legacy_source == biz_key).first()
    if biz is None:
        biz = Business(
            owner_id=owner_id,
            name=business_name,
            business_type="hospital",
            timezone="Asia/Kolkata",
            currency="INR",
            default_language="en-IN",
            legacy_source=biz_key,
        )
        db.add(biz)
        db.flush()
        created["businesses"] += 1

    # Hours
    for row in db.query(HospitalHours).all():
        key = f"hospital_hours:{row.id}"
        if db.query(BusinessHours).filter(BusinessHours.legacy_source == key).first():
            continue
        db.add(
            BusinessHours(
                owner_id=row.owner_id or owner_id,
                business_id=biz.id,
                day_of_week=row.day_of_week,
                opening_time=row.opening_time,
                closing_time=row.closing_time,
                is_open=bool(row.is_open),
                legacy_source=key,
            )
        )
        created["hours"] += 1

    # Closures
    for row in db.query(HospitalClosures).all():
        key = f"hospital_closure:{row.id}"
        if db.query(BusinessClosure).filter(BusinessClosure.legacy_source == key).first():
            continue
        db.add(
            BusinessClosure(
                owner_id=row.owner_id or owner_id,
                business_id=biz.id,
                closure_day=row.closure_day,
                reason=row.reason,
                legacy_source=key,
            )
        )
        created["closures"] += 1

    # Categories (departments)
    dept_to_cat: dict[int, int] = {}
    for row in db.query(Department).all():
        key = f"department:{row.id}"
        existing = db.query(Category).filter(Category.legacy_source == key).first()
        if existing is None:
            existing = Category(
                owner_id=row.owner_id or owner_id,
                business_id=biz.id,
                name=row.name,
                legacy_source=key,
            )
            db.add(existing)
            db.flush()
            created["categories"] += 1
        dept_to_cat[row.id] = existing.id

    # Resources (doctors)
    doc_to_res: dict[int, int] = {}
    for row in db.query(Doctor).all():
        key = f"doctor:{row.id}"
        existing = db.query(Resource).filter(Resource.legacy_source == key).first()
        if existing is None:
            existing = Resource(
                owner_id=row.owner_id or owner_id,
                business_id=biz.id,
                category_id=dept_to_cat.get(row.department_id),
                name=row.name,
                resource_type="staff",
                legacy_source=key,
            )
            db.add(existing)
            db.flush()
            created["resources"] += 1
        doc_to_res[row.id] = existing.id

    # Slots
    legacy_to_slot: dict[int, int] = {}
    for row in db.query(DoctorSlot).all():
        res_id = doc_to_res.get(row.doctor_id)
        if res_id is None:
            continue
        key = f"doctor_slot:{row.id}"
        existing = db.query(Slot).filter(Slot.legacy_source == key).first()
        if existing is None:
            existing = Slot(
                owner_id=owner_id,
                business_id=biz.id,
                resource_id=res_id,
                date=row.date,
                start_time=row.start_time,
                end_time=row.end_time,
                status=row.status,
                capacity=1,
                legacy_source=key,
            )
            db.add(existing)
            db.flush()
            created["slots"] += 1
        legacy_to_slot[row.id] = existing.id

    # Contacts (patients)
    pat_to_contact: dict[int, int] = {}
    for row in db.query(Patient).all():
        key = f"patient:{row.id}"
        existing = db.query(Contact).filter(Contact.legacy_source == key).first()
        if existing is None:
            existing = Contact(
                owner_id=row.owner_id or owner_id,
                business_id=biz.id,
                name=row.name,
                phone_number=row.phone_number,
                extra_json=json.dumps({"age": row.age}),
                legacy_source=key,
            )
            db.add(existing)
            db.flush()
            created["contacts"] += 1
        pat_to_contact[row.id] = existing.id

    # Bookings (appointments)
    for row in db.query(Appointment).all():
        contact_id = pat_to_contact.get(row.patient_id)
        resource_id = doc_to_res.get(row.doctor_id)
        if contact_id is None or resource_id is None:
            continue
        key = f"appointment:{row.id}"
        if db.query(Booking).filter(Booking.legacy_source == key).first():
            continue
        db.add(
            Booking(
                owner_id=row.owner_id or owner_id,
                business_id=biz.id,
                agent_id=row.agent_id,
                contact_id=contact_id,
                resource_id=resource_id,
                slot_id=legacy_to_slot.get(row.slot_id),
                booking_date=row.appointment_date,
                status=row.status,
                legacy_source=key,
            )
        )
        created["bookings"] += 1

    db.commit()
    return created


def rollback_hospital_migration(db) -> dict:
    """Remove ONLY rows migrated from legacy hospital tables (legacy tables remain untouched)."""
    deleted = {}
    for model, prefix in (
        (Booking, "appointment:"),
        (Slot, "doctor_slot:"),
        (Contact, "patient:"),
        (Resource, "doctor:"),
        (Category, "department:"),
        (BusinessClosure, "hospital_closure:"),
        (BusinessHours, "hospital_hours:"),
        (Business, "hospital:"),
    ):
        count = db.query(model).filter(model.legacy_source.like(f"{prefix}%")).delete(synchronize_session=False)
        deleted[model.__tablename__] = count
    db.commit()
    return deleted
