"""Decides which graph node answers each turn.

A turn goes to the appointment node when
  1. the caller's sentence is about appointments ("book", "cancel", ...), or
  2. a book / reschedule / cancel flow is already running. This keeps replies
     like "Raj, 9876543210" or "yes, confirm" in the flow even though they
     have no appointment keywords.

The running flow is read from the graph state (call_type + stage). The
code keeps it up to date: it starts here, it ends when a booking, move or
cancellation goes through (auto_save.py) or the caller drops it. Everything
else goes to the supervisor.
"""

from langgraph.graph import END
from loguru import logger

from backend.nodes.call_details import record
from backend.nodes.turn_state import ends_flow, reason_from

APPOINTMENT_KEYWORDS = (
    "appointment",
    "appointments",
    "book",
    "booking",
    "schedule",
    "reschedule",
    "rescheduling",
    "move",
    "change",
    "postpone",
    "cancel",
    "slot",
    "slots",
    "available",
    "availability",
    "doctor",
    "visit",
)

# The same idea in Hindi and Telugu, written the way speech-to-text writes them.
# Only the main words: any other sentence goes to the supervisor, and the agent
# saves the call type itself.
BOOK_WORDS_HI_TE = (
    "अपॉइंटमेंट", "अपॉइंटमेन्ट", "अपॉयंटमेंट", "बुक",  # Hindi: appointment, book
    "అపాయింట్‌మెంట్", "అపాయింట్మెంట్", "బుక్",  # Telugu: appointment, book
)
CANCEL_WORDS_HI_TE = (
    "कैंसल", "रद्द",  # Hindi: cancel
    "క్యాన్సిల్", "రద్దు",  # Telugu: cancel
)
DOCTOR_WORDS_HI_TE = ("डॉक्टर", "డాక్టర్")

APPOINTMENT_KEYWORDS += BOOK_WORDS_HI_TE + CANCEL_WORDS_HI_TE + DOCTOR_WORDS_HI_TE

APPOINTMENT_CALL_TYPES = {"book", "reschedule", "cancel"}

# A flow with one of these stages is finished.
FINISHED_STAGES = {"done", "completed", "complete", "finished", "closed"}

# Checked in this order, so "reschedule" wins over "schedule" and "book".
CALL_TYPE_KEYWORDS = (
    ("cancel", ("cancel",) + CANCEL_WORDS_HI_TE),
    ("reschedule", ("reschedule", "rescheduling", "postpone", "move", "change")),
    ("book", ("book", "booking", "appointment", "schedule", "visit") + BOOK_WORDS_HI_TE),
)


def _clean(text) -> str:
    return (text or "").strip().lower()


def mentions_appointment(text: str) -> bool:
    return any(keyword in _clean(text) for keyword in APPOINTMENT_KEYWORDS)


def detect_call_type(text: str) -> str:
    """"book", "reschedule" or "cancel" if the sentence asks for it, else ""."""
    text = _clean(text)
    for call_type, keywords in CALL_TYPE_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            return call_type
    return ""


def is_flow_running(call_type: str, stage: str) -> bool:
    """True while a book / reschedule / cancel flow is in progress."""
    return _clean(call_type) in APPOINTMENT_CALL_TYPES and _clean(stage) not in FINISHED_STAGES


def decide_route(user_text: str, call_type: str = "", stage: str = "") -> str:
    """Return "appointment" or "supervisor" for this turn."""
    if mentions_appointment(user_text) or is_flow_running(call_type, stage):
        return "appointment"
    return "supervisor"


def route_for(state) -> tuple[str, dict]:
    """The route for this turn, and the call details to record with it.

    It reads the call type and stage from the graph state. The code does the
    bookkeeping, not the model (it has no tool for it): a new request starts
    a flow, a dropped request ends it, and the first real request becomes the
    reason for the call.
    """
    call_type, stage = state.call_type, state.stage
    details = {"language": state.language}
    if not state.reason_for_call:
        details["reason_for_call"] = reason_from(state.input)

    requested = detect_call_type(state.input)
    if requested and not is_flow_running(call_type, stage):
        call_type, stage = requested, "in_progress"
        details.update(call_type=call_type, stage=stage)
    elif is_flow_running(call_type, stage) and ends_flow(state.input):
        stage = "done"  # the caller drops the request ("never mind"): the flow is over
        details["stage"] = stage

    route = decide_route(state.input, call_type, stage)
    logger.info("route={} (call_type={!r}, stage={!r}, input={!r})", route, call_type, stage, state.input)
    return route, details


async def choose_route(thread_id: str, state) -> str:
    """Route for this turn, and record the details that go with it (see call_details.py).

    thread_id is not needed any more (nothing is read or written for the call here);
    it stays so that the nodes and their tests call it as before.
    """
    route, details = route_for(state)
    record(details)  # memory only: the node returns it as a state update
    return route


def supervisor_to_appointment_condition(state):
    """Graph edge after the supervisor: "appointment" or END.

    The supervisor stores this turn's route in state.route. After the
    appointment node has answered (state.handled) the turn ends, so the graph
    never loops.
    """
    if state.handled:
        return END
    return "appointment" if state.route == "appointment" else END