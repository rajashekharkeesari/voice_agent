"""Generic call state shared across all business domains (canonical module).

Legacy code importing `backend.states.hospital_state.HospitalState` continues to work
via a backward-compatible alias re-export.
"""

from pydantic import BaseModel, Field


class CallState(BaseModel):
    """Per-call state carried by the LangGraph checkpointer from turn to turn."""

    # Set for every turn. Pipecat gives us the caller's sentence in `input`
    # and speaks whatever we put in `output`.
    input: str = ""
    output: str = ""

    # Language of the caller's latest sentence, e.g. "te-IN". The reply uses it.
    language: str = "en-IN"

    # Past turns as {"role": "user" | "assistant", "content": text}.
    messages_list: list = Field(default_factory=list)

    # Who answers this turn: "appointment" (booking node) or "supervisor" (front desk).
    route: str = ""

    # True once the booking node has answered this turn.
    handled: bool = False

    # ---- Core record of the call ------------------------------------------------
    # Legacy column names are kept here for 100% compatibility with call_states table;
    # domain packs map them to neutral names via backend/services/slot_state.py.
    patient_id: int | None = None
    patient_name: str = ""
    patient_phone_number: str = ""
    existing_patient: str = ""  # "yes" | "no" | ""

    reason_for_call: str = ""
    call_type: str = ""  # "book" | "reschedule" | "cancel" | ""
    stage: str = ""  # "in_progress" while a request runs, "done" when it ends

    doctor_id: int | None = None
    doctor_name: str = ""
    preferred_date: str = ""  # "2026-12-24"
    preferred_time: str = ""
    slot_id: int | None = None
    appointment_id: int | None = None

    upcoming_appointments: str = ""
    offered: str = ""
    booking_status: str = ""
    confirmed: str = ""  # "yes" once an action tool went through

    # Explicit expected answer type for dynamic endpointing (no LLM call needed).
    expected_answer_type: str = ""

    # Multi-tenant neutral slot layer (additive safe fields matching call_states table).
    owner_id: int | None = None
    slots_json: str = "{}"
    extra: dict = Field(default_factory=dict)
