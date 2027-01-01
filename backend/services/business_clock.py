"""Generic clock/date helpers (canonical module name for multi-domain code)."""

from backend.services.hospital_clock import (
    HOSPITAL_TIMEZONE as BUSINESS_TIMEZONE,
    day_name,
    day_numbers_text,
    upcoming_days,
)

__all__ = ["BUSINESS_TIMEZONE", "day_name", "day_numbers_text", "upcoming_days"]
