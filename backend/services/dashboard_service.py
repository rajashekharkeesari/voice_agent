"""Dashboard CRUD & analytics service: overview KPIs, bookings, callbacks, doctors & slots."""
from datetime import datetime, time, timedelta

from sqlalchemy import func

from backend.agents.directory import invalidate_directory_cache
from backend.db.connection import get_session
from backend.models.appointments import Appointment
from backend.models.callback_request import CallbackRequest
from backend.models.departments import Department
from backend.models.doctor_leaves import DoctorLeaves
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctors import Doctor
from backend.models.patients import Patient
from backend.models.voice_session import VoiceSession
from backend.services.appointment_service import AppointmentService
from backend.services.hospital_clock import hospital_today


def _parse_hhmm(value: str) -> time:
    return datetime.strptime((value or "").strip(), "%H:%M").time()


def get_overview(owner_id: int | None = None) -> dict:
    today = hospital_today()
    day_start = datetime.combine(today, time.min)
    day_end = day_start + timedelta(days=1)
    with get_session() as db:
        sched_q = db.query(func.count(Appointment.id)).filter(Appointment.status == "Scheduled")
        today_q = db.query(func.count(Appointment.id)).filter(
            Appointment.status == "Scheduled",
            Appointment.appointment_date >= day_start,
            Appointment.appointment_date < day_end,
        )
        cb_q = db.query(func.count(CallbackRequest.id)).filter(CallbackRequest.status == "pending")
        call_q = db.query(
            func.count(VoiceSession.id),
            func.coalesce(func.sum(VoiceSession.total_rupees), 0.0),
        )
        if owner_id is not None:
            sched_q = sched_q.filter(Appointment.owner_id == owner_id)
            today_q = today_q.filter(Appointment.owner_id == owner_id)
            cb_q = cb_q.filter(CallbackRequest.owner_id == owner_id)
            call_q = call_q.filter(VoiceSession.owner_id == owner_id)
        scheduled_bookings = sched_q.scalar() or 0
        today_bookings = today_q.scalar() or 0
        pending_callbacks = cb_q.scalar() or 0
        total_calls, total_cost = call_q.one()
        return {
            "today_bookings": int(today_bookings),
            "scheduled_bookings": int(scheduled_bookings),
            "pending_callbacks": int(pending_callbacks),
            "total_calls": int(total_calls or 0),
            "total_rupees": round(float(total_cost or 0.0), 2),
        }


def list_bookings(
    status: str = "",
    doctor_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
    owner_id: int | None = None,
) -> list[dict]:
    with get_session() as db:
        query = (
            db.query(Appointment, Patient, Doctor, Department)
            .join(Patient, Patient.id == Appointment.patient_id)
            .join(Doctor, Doctor.id == Appointment.doctor_id)
            .join(Department, Department.id == Doctor.department_id)
        )
        if owner_id is not None:
            query = query.filter(Appointment.owner_id == owner_id)
        if status:
            query = query.filter(Appointment.status == status)
        if doctor_id is not None:
            query = query.filter(Appointment.doctor_id == doctor_id)
        rows = (
            query.order_by(Appointment.id.desc())
            .offset(max(0, offset))
            .limit(max(1, min(limit, 200)))
            .all()
        )
        return [
            {
                "id": a.id,
                "doctor_id": d.id,
                "patient_name": p.name,
                "patient_phone": p.phone_number,
                "doctor_name": d.name,
                "department_name": dept.name,
                "appointment_date": a.appointment_date.isoformat(),
                "slot_id": a.slot_id,
                "status": a.status,
            }
            for a, p, d, dept in rows
        ]


def count_bookings(status: str = "", doctor_id: int | None = None, owner_id: int | None = None) -> int:
    with get_session() as db:
        query = db.query(Appointment)
        if owner_id is not None:
            query = query.filter(Appointment.owner_id == owner_id)
        if status:
            query = query.filter(Appointment.status == status)
        if doctor_id is not None:
            query = query.filter(Appointment.doctor_id == doctor_id)
        return query.count()


def cancel_booking(booking_id: int, owner_id: int | None = None) -> dict | None:
    with get_session() as db:
        existing = db.get(Appointment, booking_id)
        if existing is None or (owner_id is not None and existing.owner_id != owner_id):
            return None
        appt = AppointmentService(db).cancel_appointment(booking_id)
        if appt is None:
            return None
        return {"id": appt.id, "status": appt.status, "slot_id": appt.slot_id}


def update_callback_status(callback_id: int, status: str, owner_id: int | None = None) -> dict | None:
    if status not in ("pending", "completed"):
        raise ValueError("status must be 'pending' or 'completed'")
    with get_session() as db:
        row = db.get(CallbackRequest, callback_id)
        if row is None or (owner_id is not None and row.owner_id != owner_id):
            return None
        row.status = status
        db.commit()
        return {"id": row.id, "status": row.status}


def list_departments_and_doctors(owner_id: int | None = None) -> dict:
    today = hospital_today()
    with get_session() as db:
        dept_q = db.query(Department)
        doc_q = db.query(Doctor)
        if owner_id is not None:
            dept_q = dept_q.filter(Department.owner_id == owner_id)
            doc_q = doc_q.filter(Doctor.owner_id == owner_id)
        depts = dept_q.order_by(Department.name).all()
        doctors = doc_q.order_by(Doctor.name).all()
        doc_ids = [doc.id for doc in doctors]
        slots = (
            db.query(DoctorSlot)
            .filter(DoctorSlot.date >= today, DoctorSlot.status == "available", DoctorSlot.doctor_id.in_(doc_ids))
            .all()
            if doc_ids
            else []
        )
        slot_counts: dict[int, int] = {}
        for s in slots:
            slot_counts[s.doctor_id] = slot_counts.get(s.doctor_id, 0) + 1

        appt_q = db.query(Appointment).filter(Appointment.status == "Scheduled")
        if owner_id is not None:
            appt_q = appt_q.filter(Appointment.owner_id == owner_id)
        appts = appt_q.all()
        appt_counts: dict[int, int] = {}
        for a in appts:
            appt_counts[a.doctor_id] = appt_counts.get(a.doctor_id, 0) + 1

        leaves = (
            db.query(DoctorLeaves)
            .filter(DoctorLeaves.end_date >= today, DoctorLeaves.doctor_id.in_(doc_ids))
            .order_by(DoctorLeaves.start_date)
            .all()
            if doc_ids
            else []
        )
        leaves_map: dict[int, list[dict]] = {}
        on_leave_today: set[int] = set()
        for lv in leaves:
            leaves_map.setdefault(lv.doctor_id, []).append(
                {
                    "id": lv.id,
                    "start_date": lv.start_date.isoformat(),
                    "end_date": lv.end_date.isoformat(),
                    "reason": lv.reason,
                }
            )
            if lv.start_date <= today <= lv.end_date:
                on_leave_today.add(lv.doctor_id)

        dept_map = {d.id: d.name for d in depts}
        return {
            "departments": [{"id": d.id, "name": d.name} for d in depts],
            "doctors": [
                {
                    "id": doc.id,
                    "name": doc.name,
                    "department_id": doc.department_id,
                    "department_name": dept_map.get(doc.department_id, ""),
                    "available_slots": slot_counts.get(doc.id, 0),
                    "scheduled_appointments": appt_counts.get(doc.id, 0),
                    "on_leave_today": doc.id in on_leave_today,
                    "leaves": leaves_map.get(doc.id, []),
                }
                for doc in doctors
            ],
        }


def update_doctor(
    doctor_id: int,
    *,
    name: str | None = None,
    department_id: int | None = None,
    owner_id: int | None = None,
) -> dict | None:
    with get_session() as db:
        doc = db.get(Doctor, doctor_id)
        if doc is None or (owner_id is not None and doc.owner_id != owner_id):
            return None
        if name is not None:
            clean = name.strip()
            if not clean:
                raise ValueError("Doctor name cannot be empty.")
            doc.name = clean
        if department_id is not None:
            dept = db.get(Department, department_id)
            if dept is None or (owner_id is not None and dept.owner_id != owner_id):
                raise LookupError("Department not found.")
            doc.department_id = department_id
        db.commit()
        dept = db.get(Department, doc.department_id)
        invalidate_directory_cache(doc.owner_id)
        return {
            "id": doc.id,
            "name": doc.name,
            "department_id": doc.department_id,
            "department_name": dept.name if dept else "",
        }


def delete_doctor(doctor_id: int, owner_id: int | None = None) -> bool:
    with get_session() as db:
        doc = db.get(Doctor, doctor_id)
        if doc is None or (owner_id is not None and doc.owner_id != owner_id):
            return False
        scheduled_count = (
            db.query(Appointment)
            .filter(Appointment.doctor_id == doctor_id, Appointment.status == "Scheduled")
            .count()
        )
        if scheduled_count > 0:
            raise ValueError(
                f"Cannot delete doctor with {scheduled_count} scheduled appointment(s). Cancel or reschedule them first."
            )
        doc_owner = doc.owner_id
        db.query(DoctorLeaves).filter(DoctorLeaves.doctor_id == doctor_id).delete()
        db.query(DoctorSlot).filter(DoctorSlot.doctor_id == doctor_id).delete()
        db.query(Appointment).filter(Appointment.doctor_id == doctor_id).delete()
        db.delete(doc)
        db.commit()
        invalidate_directory_cache(doc_owner)
        return True


def add_doctor_leave(
    doctor_id: int,
    *,
    start_date: str,
    end_date: str,
    reason: str = "On Leave",
    owner_id: int | None = None,
) -> dict:
    s_date = datetime.strptime((start_date or "").strip(), "%Y-%m-%d").date()
    e_date = datetime.strptime((end_date or start_date or "").strip(), "%Y-%m-%d").date()
    if e_date < s_date:
        raise ValueError("end_date cannot be before start_date.")
    clean_reason = (reason or "On Leave").strip() or "On Leave"

    with get_session() as db:
        doc = db.get(Doctor, doctor_id)
        if doc is None or (owner_id is not None and doc.owner_id != owner_id):
            raise LookupError("Doctor not found.")
        row = DoctorLeaves(
            doctor_id=doctor_id,
            start_date=s_date,
            end_date=e_date,
            reason=clean_reason,
        )
        db.add(row)
        db.commit()
        invalidate_directory_cache(doc.owner_id)
        return {
            "id": row.id,
            "doctor_id": row.doctor_id,
            "start_date": row.start_date.isoformat(),
            "end_date": row.end_date.isoformat(),
            "reason": row.reason,
        }


def delete_doctor_leave(leave_id: int, owner_id: int | None = None) -> bool:
    with get_session() as db:
        row = db.get(DoctorLeaves, leave_id)
        if row is None:
            return False
        doc = db.get(Doctor, row.doctor_id)
        if owner_id is not None and (doc is None or doc.owner_id != owner_id):
            return False
        doc_owner = doc.owner_id if doc is not None else None
        db.delete(row)
        db.commit()
        invalidate_directory_cache(doc_owner)
        return True


def create_department(name: str, owner_id: int | None = None) -> dict:
    clean = (name or "").strip()
    if not clean:
        raise ValueError("Department name is required")
    with get_session() as db:
        q = db.query(Department).filter(Department.name.ilike(clean))
        if owner_id is not None:
            q = q.filter(Department.owner_id == owner_id)
        existing = q.first()
        if existing is not None:
            return {"id": existing.id, "name": existing.name}
        dept = Department(name=clean, owner_id=owner_id)
        db.add(dept)
        db.commit()
        invalidate_directory_cache(owner_id)
        return {"id": dept.id, "name": dept.name}


def create_doctor(name: str, department_id: int, owner_id: int | None = None) -> dict:
    clean = (name or "").strip()
    if not clean:
        raise ValueError("Doctor name is required")
    with get_session() as db:
        dept = db.get(Department, department_id)
        if dept is None or (owner_id is not None and dept.owner_id != owner_id):
            raise LookupError("Department not found")
        doc = Doctor(name=clean, department_id=department_id, owner_id=owner_id)
        db.add(doc)
        db.commit()
        invalidate_directory_cache(owner_id)
        return {
            "id": doc.id,
            "name": doc.name,
            "department_id": doc.department_id,
            "department_name": dept.name,
        }


def generate_slots_for_date(
    doctor_id: int,
    date_str: str,
    start_time: str = "09:00",
    end_time: str = "12:00",
    slot_minutes: int = 30,
    owner_id: int | None = None,
) -> dict:
    if slot_minutes < 5 or slot_minutes > 240:
        raise ValueError("slot_minutes must be between 5 and 240")
    target_date = datetime.strptime((date_str or "").strip(), "%Y-%m-%d").date()
    start_t = _parse_hhmm(start_time)
    end_t = _parse_hhmm(end_time)
    start_dt = datetime.combine(target_date, start_t)
    end_dt = datetime.combine(target_date, end_t)
    if end_dt <= start_dt:
        raise ValueError("end_time must be after start_time")

    with get_session() as db:
        doc = db.get(Doctor, doctor_id)
        if doc is None or (owner_id is not None and doc.owner_id != owner_id):
            raise LookupError("Doctor not found")
        existing = {
            s.start_time
            for s in db.query(DoctorSlot)
            .filter(DoctorSlot.doctor_id == doctor_id, DoctorSlot.date == target_date)
            .all()
        }
        created = 0
        cursor = start_dt
        step = timedelta(minutes=slot_minutes)
        while cursor + step <= end_dt:
            t_start = cursor.time()
            t_end = (cursor + step).time()
            if t_start not in existing:
                db.add(
                    DoctorSlot(
                        doctor_id=doctor_id,
                        date=target_date,
                        start_time=t_start,
                        end_time=t_end,
                        status="available",
                    )
                )
                created += 1
            cursor += step
        db.commit()
        return {"doctor_id": doctor_id, "date": date_str, "created": created}
