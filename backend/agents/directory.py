"""The hospital directory for the prompt: departments, doctors, hours, closures.

This data almost never changes, but the model used to look it up with tools on
almost every turn (list_departments, then get_doctors_by_department, ...). Each
tool call costs one more model request: about 1 second and 4,000 input tokens.
Now it is read from the database once, kept for CACHE_SECONDS, and written into
the prompt, so the model can answer at once.
"""

import time

from loguru import logger

from backend.db.connection import get_session
from backend.models.departments import Department
from backend.models.doctors import Doctor
from backend.models.hospital_closures import HospitalClosures
from backend.models.hospital_hours import HospitalHours
from backend.services.hospital_clock import hospital_today

CACHE_SECONDS = 600  # read the directory again after 10 minutes
MAX_CLOSURES = 3  # only the next few closure days
MAX_CACHED_TENANTS = 128

# The second model copied "Dr. Arjun Mehta (4)" into its spoken answers, so the header says not to.
DIRECTORY_HEADER = "Departments and their doctors (the number in brackets is the doctor_id for tools; never say it aloud):"

# Tenant-scoped caches: owner_id -> {"text": str, "loaded_at": float} and owner_id -> {doctor_id: name}.
_caches: dict[int | None, dict] = {}
_doctor_names_by_owner: dict[int | None, dict[int, str]] = {}


def _current_owner_id(owner_id: int | None = None) -> int | None:
    if owner_id is not None:
        return owner_id
    from backend.services.tenant_context import current_call_context

    ctx = current_call_context.get()
    return ctx.owner_id if ctx is not None else None


def doctor_names(owner_id: int | None = None) -> list[str]:
    """The names of all doctors for this tenant ("Dr. Priya Nair"), once the directory has been read."""
    oid = _current_owner_id(owner_id)
    if oid in _doctor_names_by_owner:
        return list(_doctor_names_by_owner[oid].values())
    if oid is None and None in _doctor_names_by_owner:
        return list(_doctor_names_by_owner[None].values())
    return []


def doctor_name(doctor_id, owner_id: int | None = None) -> str:
    """The doctor's name for a spoken line, or "" if unknown (or not read yet)."""
    oid = _current_owner_id(owner_id)
    try:
        did = int(doctor_id)
    except (TypeError, ValueError):
        return ""
    return _doctor_names_by_owner.get(oid, {}).get(did, "")


def _hours_text(rows) -> str:
    """Collapse consecutive days with identical hours: 'Mon-Sat 09:00-20:00, Sun closed'."""
    entries = []
    for row in rows:
        label = f"{row.opening_time:%H:%M}-{row.closing_time:%H:%M}" if row.is_open else "closed"
        entries.append((row.day_of_week[:3], label))
    if not entries:
        return ""
    groups = []
    start_day, prev_day, cur_label = entries[0][0], entries[0][0], entries[0][1]
    for day, label in entries[1:]:
        if label == cur_label:
            prev_day = day
        else:
            groups.append(f"{start_day}-{prev_day} {cur_label}" if start_day != prev_day else f"{start_day} {cur_label}")
            start_day = prev_day = day
            cur_label = label
    groups.append(f"{start_day}-{prev_day} {cur_label}" if start_day != prev_day else f"{start_day} {cur_label}")
    return ", ".join(groups)


def _read_directory(owner_id: int | None = None) -> str:
    with get_session() as db:
        dept_q = db.query(Department)
        doc_q = db.query(Doctor)
        hours_q = db.query(HospitalHours).filter(HospitalHours.hospital_id == 1)
        closures_q = db.query(HospitalClosures).filter(HospitalClosures.closure_day >= hospital_today())
        if owner_id is not None:
            dept_q = dept_q.filter(Department.owner_id == owner_id)
            doc_q = doc_q.filter(Doctor.owner_id == owner_id)
            hours_q = hours_q.filter(HospitalHours.owner_id == owner_id)
            closures_q = closures_q.filter(HospitalClosures.owner_id == owner_id)
        departments = dept_q.order_by(Department.name).all()
        doctors = doc_q.order_by(Doctor.name).all()
        hours = hours_q.order_by(HospitalHours.id).all()
        closures = closures_q.order_by(HospitalClosures.closure_day).limit(MAX_CLOSURES).all()

    _doctor_names_by_owner[owner_id] = {doctor.id: doctor.name for doctor in doctors}
    lines = [DIRECTORY_HEADER]
    for department in departments:
        names = [f"{d.name} ({d.id})" for d in doctors if d.department_id == department.id]
        lines.append(f"- {department.name}: {', '.join(names) or 'no doctors'}")
    lines.append("There is no other department. For anything else (for example teeth or eyes),")
    lines.append("say so and suggest General Medicine.")
    if hours:
        lines.append(f"Opening hours: {_hours_text(hours)}.")
    if closures:
        days = ", ".join(f"{c.closure_day:%Y-%m-%d} ({c.reason})" for c in closures)
        lines.append(f"Closed on: {days}.")
    return "\n".join(lines)


def invalidate_directory_cache(owner_id: int | None = None) -> None:
    """Clear the cached directory for one tenant (or all tenants when owner_id is None)."""
    if owner_id is None:
        _caches.clear()
        _doctor_names_by_owner.clear()
        return
    _caches.pop(owner_id, None)
    _doctor_names_by_owner.pop(owner_id, None)


def get_directory(owner_id: int | None = None) -> str:
    """The tenant-scoped directory text (from the cache when fresh). "" if the database fails."""
    oid = _current_owner_id(owner_id)
    entry = _caches.get(oid)
    if entry and entry["text"] and time.monotonic() - entry["loaded_at"] < CACHE_SECONDS:
        return entry["text"]
    try:
        text = _read_directory(oid)
        if len(_caches) >= MAX_CACHED_TENANTS and oid not in _caches:
            oldest = min(_caches, key=lambda k: _caches[k]["loaded_at"])
            _caches.pop(oldest, None)
            _doctor_names_by_owner.pop(oldest, None)
        _caches[oid] = {"text": text, "loaded_at": time.monotonic()}
        return text
    except Exception as error:  # noqa: BLE001 - the agent can still use its tools
        logger.warning("Could not read the hospital directory ({}).", error)
        return entry["text"] if entry else ""
