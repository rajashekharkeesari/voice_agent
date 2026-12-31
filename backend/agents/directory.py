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

# The second model copied "Dr. Arjun Mehta (4)" into its spoken answers, so the header says not to.
DIRECTORY_HEADER = "Departments and their doctors (the number in brackets is the doctor_id for tools; never say it aloud):"

_cache = {"text": "", "loaded_at": 0.0}
_doctor_names: dict[int, str] = {}  # doctor id -> "Dr. Priya Nair", filled with the directory


def doctor_names() -> list[str]:
    """The names of all doctors ("Dr. Priya Nair"), once the directory has been read."""
    return list(_doctor_names.values())


def doctor_name(doctor_id) -> str:
    """The doctor's name for a spoken line, or "" if unknown (or not read yet)."""
    try:
        return _doctor_names.get(int(doctor_id), "")
    except (TypeError, ValueError):
        return ""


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


def _read_directory() -> str:
    with get_session() as db:
        departments = db.query(Department).order_by(Department.name).all()
        doctors = db.query(Doctor).order_by(Doctor.name).all()
        hours = db.query(HospitalHours).filter(HospitalHours.hospital_id == 1).order_by(HospitalHours.id).all()
        closures = (
            db.query(HospitalClosures)
            .filter(HospitalClosures.closure_day >= hospital_today())
            .order_by(HospitalClosures.closure_day)
            .limit(MAX_CLOSURES)
            .all()
        )

    _doctor_names.update({doctor.id: doctor.name for doctor in doctors})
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


def invalidate_directory_cache() -> None:
    """Clear the cached directory so newly added departments/doctors appear on the very next turn."""
    _cache["text"] = ""
    _cache["loaded_at"] = 0.0
    _doctor_names.clear()


def get_directory() -> str:
    """The directory text (from the cache when it is fresh). "" if the database fails."""
    if _cache["text"] and time.monotonic() - _cache["loaded_at"] < CACHE_SECONDS:
        return _cache["text"]
    try:
        _cache["text"] = _read_directory()
        _cache["loaded_at"] = time.monotonic()
    except Exception as error:  # noqa: BLE001 - the agent can still use its tools
        logger.warning("Could not read the hospital directory ({}).", error)
    return _cache["text"]
