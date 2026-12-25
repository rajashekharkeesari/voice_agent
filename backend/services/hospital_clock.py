"""Today's date and time at the hospital, and checks that a date is not in the past.

The model works out dates from what the caller says ("the 13th", "Monday").
It sometimes picks a day that has already passed, so the tools check every
date and tell the model which date the caller most likely meant.
"""

import os
from datetime import date, datetime, timedelta

HOSPITAL_TIMEZONE = os.getenv("HOSPITAL_TIMEZONE", "Asia/Kolkata")


def hospital_now() -> datetime:
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo(HOSPITAL_TIMEZONE))
    except Exception:  # noqa: BLE001 - missing tz data: use local time
        return datetime.now()


def hospital_today() -> date:
    return hospital_now().date()


def next_date_with_day(day_of_month: int, today: date) -> date:
    """The next date (today or later) with this day of the month.

    Today 19 December: 25 -> 25 December, 13 -> 13 January next year.
    """
    year, month = today.year, today.month
    for _ in range(13):  # a day like 31 is not in every month
        try:
            candidate = date(year, month, day_of_month)
        except ValueError:
            candidate = None
        if candidate is not None and candidate >= today:
            return candidate
        month += 1
        if month > 12:
            year, month = year + 1, 1
    raise ValueError(f"No month has day {day_of_month}")


def past_date_message(day: date) -> str | None:
    """None if the date is today or later; otherwise what to tell the model."""
    today = hospital_today()
    if day >= today:
        return None
    meant = next_date_with_day(day.day, today)
    return (
        f"{day:%d %B %Y} is in the past (today is {today:%A, %d %B %Y}). "
        f"A day said without a month means the next one: the caller most likely meant "
        f"{meant:%A, %d %B %Y} ({meant:%Y-%m-%d}). Use that date, or ask the caller."
    )


def day_numbers_text(today: date | None = None) -> str:
    """Which month a day said without a month belongs to.

    Today 19 December 2026: "19-31 = December 2026; 1-18 = January 2027".
    """
    today = today or hospital_today()
    first_of_next = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
    last_day = (first_of_next - timedelta(days=1)).day
    this_month = f"{today.day}-{last_day} = {today:%B %Y}"
    if today.day == 1:
        return this_month
    return f"{this_month}; 1-{today.day - 1} = {first_of_next:%B %Y}"


def day_name(value) -> str:
    """"Wednesday 30 December" for a date, a datetime or "2026-12-30" ("" if it is not a date).

    Shown next to every date the model reads, so it copies the weekday instead of working it
    out: a model (gpt-oss) once said "Friday the thirtieth" for Wednesday 30 December.
    """
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value[:10])
        except ValueError:
            return ""
    if not isinstance(value, date):
        return ""
    return f"{value:%A} {value.day} {value:%B}"


def upcoming_days(count: int = 7) -> str:
    """'Sun 20 Dec, Mon 21 Dec, ...' so the model doesn't have to count weekdays."""
    today = hospital_today()
    return ", ".join(f"{today + timedelta(days=n):%a %d %b}" for n in range(1, count + 1))
