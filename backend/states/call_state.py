"""Generic call state shared across all business domains (canonical module).

Canonical fields are domain-neutral (`contact_*`, `resource_*`, `booking_*`, `slots`).
Legacy hospital field names (`patient_*`, `doctor_*`, `appointment_*`) remain supported
strictly as transparent read/write compatibility aliases for existing checkpoints and
the `call_states` SQLite/Postgres columns.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

_LEGACY_TO_NEUTRAL = {
    "patient_id": "contact_id",
    "patient_name": "contact_name",
    "patient_phone_number": "contact_phone_number",
    "existing_patient": "existing_contact",
    "doctor_id": "resource_id",
    "doctor_name": "resource_name",
    "appointment_id": "booking_id",
    "upcoming_appointments": "upcoming_bookings",
}


def normalize_state_keys(data: dict) -> dict:
    """Return a copy with legacy hospital keys mapped to canonical neutral CallState keys."""
    out: dict = {}
    for k, v in (data or {}).items():
        target = _LEGACY_TO_NEUTRAL.get(k, k)
        if target not in out or out[target] in (None, ""):
            out[target] = v
    return out


class CallState(BaseModel):
    """Per-call state carried by the LangGraph checkpointer from turn to turn."""

    # Turn I/O
    input: str = ""
    output: str = ""
    language: str = "en-IN"
    messages_list: list = Field(default_factory=list)
    route: str = ""
    handled: bool = False

    # ---- Canonical domain-neutral core fields -----------------------------------
    contact_id: int | None = None
    contact_name: str = ""
    contact_phone_number: str = ""
    existing_contact: str = ""  # "yes" | "no" | ""

    reason_for_call: str = ""
    call_type: str = ""  # "book" | "reschedule" | "cancel" | "inquiry" | ""
    stage: str = ""  # pack-defined stage (e.g. identify, find, choose, confirm, done)

    resource_id: int | None = None
    resource_name: str = ""
    preferred_date: str = ""  # "YYYY-MM-DD"
    preferred_time: str = ""
    slot_id: int | None = None
    booking_id: int | None = None

    upcoming_bookings: str = ""
    offered: str = ""
    booking_status: str = ""
    confirmed: str = ""  # "yes" once an action tool went through

    # Expected answer type for dynamic endpointing (no extra LLM call needed)
    expected_answer_type: str = ""

    # Multi-tenant & dynamic domain-pack slots (validated per pack.json)
    owner_id: int | None = None
    slots: dict = Field(default_factory=dict)
    slots_json: str = "{}"
    extra: dict = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _accept_legacy_keys(cls, data):
        """Map legacy hospital keys in old checkpoints/kwargs onto canonical neutral fields."""
        if not isinstance(data, dict):
            return data
        mapped = dict(data)
        for legacy, neutral in _LEGACY_TO_NEUTRAL.items():
            if legacy in mapped:
                val = mapped.pop(legacy)
                if neutral not in mapped or mapped[neutral] in (None, ""):
                    mapped[neutral] = val
        return mapped

    # ---- Backward-compatible legacy property aliases ----------------------------
    @property
    def patient_id(self) -> int | None:
        return self.contact_id

    @patient_id.setter
    def patient_id(self, value: int | None) -> None:
        self.contact_id = value

    @property
    def patient_name(self) -> str:
        return self.contact_name

    @patient_name.setter
    def patient_name(self, value: str) -> None:
        self.contact_name = value

    @property
    def patient_phone_number(self) -> str:
        return self.contact_phone_number

    @patient_phone_number.setter
    def patient_phone_number(self, value: str) -> None:
        self.contact_phone_number = value

    @property
    def existing_patient(self) -> str:
        return self.existing_contact

    @existing_patient.setter
    def existing_patient(self, value: str) -> None:
        self.existing_contact = value

    @property
    def doctor_id(self) -> int | None:
        return self.resource_id

    @doctor_id.setter
    def doctor_id(self, value: int | None) -> None:
        self.resource_id = value

    @property
    def doctor_name(self) -> str:
        return self.resource_name

    @doctor_name.setter
    def doctor_name(self, value: str) -> None:
        self.resource_name = value

    @property
    def appointment_id(self) -> int | None:
        return self.booking_id

    @appointment_id.setter
    def appointment_id(self, value: int | None) -> None:
        self.booking_id = value

    @property
    def upcoming_appointments(self) -> str:
        return self.upcoming_bookings

    @upcoming_appointments.setter
    def upcoming_appointments(self, value: str) -> None:
        self.upcoming_bookings = value
