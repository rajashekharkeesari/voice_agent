from datetime import datetime, timedelta

from backend.db.connection import get_session
from backend.services.doctor_availability_service import DoctorAvailabilityService
from backend.services.hospital_clock import day_name, hospital_now, hospital_today, past_date_message
from backend.services.hospital_availability_service import (
    HospitalAvailabilityService,
)


def _time_text(value):
    """'09:30:00' for a time, or None if there is no time."""
    return value.isoformat() if value else None


def _free_slots(service, doctor_id, day):
    """The doctor's free slots of a day. Times earlier today are gone, even if nobody booked them."""
    slots = service.list_available_slots(doctor_id, day)
    if day == hospital_today():
        now = hospital_now().time()
        slots = [slot for slot in slots if slot.start_time > now]
    return slots


def _slot_list(slots):
    return [
        {
            "slot_id": slot.id,
            "start_time": _time_text(slot.start_time),
            "end_time": _time_text(slot.end_time),
            "status": slot.status,
        }
        for slot in slots
    ]


MAX_DAYS_AHEAD = 30


def _next_day_with_doctors(service, day, department):
    """The next date (within MAX_DAYS_AHEAD days) on which any doctor has a free slot, or None."""
    for offset in range(1, MAX_DAYS_AHEAD + 1):
        later = day + timedelta(days=offset)
        if service.doctors_with_free_slots(later, department):
            return later
    return None


def register_availability_tools(mcp):
    @mcp.tool()
    def list_available_slots(doctor_id: int, date: str):
        """List a doctor's available appointment slots for a date
        (date = 'YYYY-MM-DD', today or later). Returns slot ids to use when booking.
        With no free slot that day, next_free_date and next_free_slots are the doctor's
        next day with free slots (null/empty if there is none)."""
        try:
            day = datetime.strptime(date, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return {"success": False, "message": "Invalid date. Use YYYY-MM-DD."}
        problem = past_date_message(day)
        if problem:
            return {"success": False, "message": problem}
        with get_session() as db:
            service = DoctorAvailabilityService(db)
            slots = _free_slots(service, doctor_id, day)
            # "day" is how to say the date: the model copies the weekday instead of working it out.
            result = {"success": True, "date": day.isoformat(), "day": day_name(day), "slots": _slot_list(slots)}
            if not slots:
                # So the model offers a day that really has free times, not a guess.
                next_date = service.next_free_date(doctor_id, day)
                result["next_free_date"] = next_date.isoformat() if next_date else None
                if next_date:
                    result["next_free_day"] = day_name(next_date)
                    result["next_free_slots"] = _slot_list(_free_slots(service, doctor_id, next_date))
                    result["message"] = (
                        f"No free times on {day_name(day)}. The next day with free times is "
                        f"{day_name(next_date)} ({next_date.isoformat()}); "
                        "offer it and its times. Do not look for other days."
                    )
                else:
                    result["message"] = (
                        f"No free times on {date} and none later. Say so and offer another doctor."
                    )
            return result

    @mcp.tool()
    def list_available_doctors(date: str, department: str = ""):
        """List the doctors who have free appointment slots on a date
        (date = 'YYYY-MM-DD', today or later), with how many free times each has and the
        first ones. department (optional) is a part of a department name, e.g. "cardio".
        If nobody is free, next_free_date is the next day any of them has a free slot."""
        try:
            day = datetime.strptime(date, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return {"success": False, "message": "Invalid date. Use YYYY-MM-DD."}
        problem = past_date_message(day)
        if problem:
            return {"success": False, "message": problem}
        with get_session() as db:
            service = DoctorAvailabilityService(db)
            after_time = hospital_now().time() if day == hospital_today() else None
            found = service.doctors_with_free_slots(day, department, after_time)
            result = {
                "success": True,
                "date": date,
                "day": day_name(day),
                "doctors": [
                    {
                        "doctor_id": doctor.id,
                        "name": doctor.name,
                        "free_times": len(slots),
                        "first_times": [_time_text(slot.start_time)[:5] for slot in slots[:3]],
                    }
                    for doctor, slots in found
                ],
            }
            if not found:
                next_day = _next_day_with_doctors(service, day, department)
                result["next_free_date"] = next_day.isoformat() if next_day else None
                if next_day:
                    result["next_free_day"] = day_name(next_day)
            return result

    @mcp.tool()
    def get_hospital_hours(hospital_id: int = 1):
        """Get the weekly opening hours for the hospital."""
        with get_session() as db:
            hours = HospitalAvailabilityService(db).get_weekly_hours(hospital_id)
            return {
                "success": True,
                "hours": [
                    {
                        "day_of_week": h.day_of_week,
                        "opening_time": _time_text(h.opening_time),
                        "closing_time": _time_text(h.closing_time),
                        "is_open": h.is_open,
                    }
                    for h in hours
                ],
            }

    @mcp.tool()
    def get_hospital_closures(hospital_id: int = 1):
        """List upcoming/known closure days for the hospital."""
        with get_session() as db:
            closures = HospitalAvailabilityService(db).get_closures(hospital_id)
            return {
                "success": True,
                "closures": [
                    {"closure_day": c.closure_day.isoformat(), "reason": c.reason}
                    for c in closures
                ],
            }