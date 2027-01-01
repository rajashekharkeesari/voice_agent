from pydantic import BaseModel, Field


class HospitalState(BaseModel):
    """What the graph keeps for one call (one conversation thread).

    The LangGraph checkpointer carries it from turn to turn. The nodes read the
    call details from here and return the changes, so the model never has to
    call a tool to remember something about the call.
    """

    # Set for every turn. Pipecat gives us the caller's sentence in `input`
    # and speaks whatever we put in `output`.
    input: str = ""
    output: str = ""

    # Language of the caller's latest sentence, e.g. "te-IN". The reply uses it.
    language: str = "en-IN"

    # Past turns as {"role": "user" | "assistant", "content": text}.
    messages_list: list = Field(default_factory=list)

    # Who answers this turn: "appointment" or "supervisor".
    route: str = ""

    # True once the appointment node has answered this turn.
    handled: bool = False

    # ---- The record of the call ------------------------------------------------
    # The same names as the columns of the call_states table (see nodes/call_details.py).
    # An empty value means "not known yet". The code fills it in; the database gets it
    # when a booking goes through and once more when the call ends.

    # Who is calling (set after identify_patient or register_patient)
    patient_id: int | None = None
    patient_name: str = ""
    patient_phone_number: str = ""
    existing_patient: str = ""  # "yes" | "no" | ""

    # What they want
    reason_for_call: str = ""  # their first real request, in their own words
    call_type: str = ""  # "book" | "reschedule" | "cancel" | ""
    stage: str = ""  # "in_progress" while a request runs, "done" when it ends

    # The appointment being worked on
    doctor_id: int | None = None
    doctor_name: str = ""
    preferred_date: str = ""  # "2026-12-24"
    preferred_time: str = ""
    slot_id: int | None = None
    appointment_id: int | None = None

    # The patient's upcoming appointments with their ids, e.g. "appointment_id 16 =
    # Dr. Meera Iyer on 2026-12-26 11:30". Loaded by the code when the patient is
    # verified and refreshed after every booking, move or cancellation, so the model
    # never has to look them up.
    upcoming_appointments: str = ""

    # The free times just offered, with their slot ids ("-" once used up).
    # The model does not see tool results of earlier turns, so this is how it
    # finds the id of the time the caller picks.
    offered: str = ""

    # What the last booking, move or cancellation was:
    # "booked: Dr. Priya Nair on 2026-12-24 09:00 (appointment_id 17)"
    booking_status: str = ""
    confirmed: str = ""  # "yes" once an appointment tool went through

    # Explicit expected answer type for dynamic endpointing (no LLM call needed):
    # "confirm" | "phone" | "name" | "doctor" | "department" | "time" | "date" | "open_ended" | ""
    expected_answer_type: str = ""

    # Domain-specific call facts stored in graph state memory without separate state classes:
    # e.g. real estate {"catalog_locality": "Gachibowli", "catalog_max_price": 12000000},
    # salon {"service": "Haircut"}, support {"callback_id": 42}.
    # Multi-tenant neutral slot layer (additive safe fields matching call_states table).
    owner_id: int | None = None
    slots_json: str = "{}"
    extra: dict = Field(default_factory=dict)


# Vertical-neutral alias so non-hospital code can refer to the shared call state cleanly.
CallState = HospitalState
