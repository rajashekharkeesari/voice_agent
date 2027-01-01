from sqlalchemy import Column, Integer, String, Text

from backend.db.connection import Base


class CallState(Base):
    """Per-conversation receptionist state, keyed by thread_id (the caller's
    session). Updated from both patient utterances and AI decisions as the
    call progresses, so the flow has structured slots and can resume."""

    __tablename__ = "call_states"

    id = Column(Integer, primary_key=True, index=True)
    thread_id = Column(String, unique=True, index=True, nullable=False)

    # Identity
    patient_id = Column(Integer, nullable=True)
    patient_name = Column(String, default="")
    patient_phone_number = Column(String, default="")
    existing_patient = Column(String, default="")  # "yes" | "no" | ""

    # Call intent
    reason_for_call = Column(Text, default="")
    call_type = Column(String, default="")  # book|reschedule|cancel|availability|other

    # Appointment working slots
    doctor_name = Column(String, default="")
    doctor_id = Column(Integer, nullable=True)
    preferred_date = Column(String, default="")
    preferred_time = Column(String, default="")
    slot_id = Column(Integer, nullable=True)
    appointment_id = Column(Integer, nullable=True)
    # What the last booking, move or cancellation was, written by nodes/auto_save.py, e.g.
    # "booked: Dr. Priya Nair on 2026-12-24 09:00 (appointment_id 17)".
    booking_status = Column(Text, default="")
    # The language of the caller's latest sentence ("en-IN"), written every turn.
    language = Column(String, default="")
    # The patient's upcoming appointments with their ids, loaded by the code as soon as the
    # patient is verified and refreshed after every booking, move or cancellation.
    upcoming_appointments = Column(Text, default="")
    # The ids the caller was just offered (free times), written by
    # nodes/auto_save.py. A confirmation turn comes between the offer and the booking,
    # and the model does not see tool results of earlier turns.
    offered = Column(Text, default="")

    # Flow bookkeeping
    stage = Column(String, default="greeting")
    confirmed = Column(String, default="")  # "yes" | "no" | ""
    # Multi-tenant neutral slot layer (additive safe columns; legacy columns remain untouched).
    owner_id = Column(Integer, nullable=True, index=True)
    slots_json = Column(Text, default="{}")
    last_updated = Column(String, default="")
