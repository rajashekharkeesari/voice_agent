"""Receptionist prompts for the hospital voice agent ("Mia"), and the tools of each node.

The graph has two nodes, each with its own prompt and its own tools:
  - supervisor:  greets, identifies the patient, answers questions about the
                 hospital, doctors and free times.
  - appointment: runs the book / reschedule / cancel flow until it is done.

Cost and speed:
  - Each node gets only the tools it needs (SUPERVISOR_TOOLS, APPOINTMENT_TOOLS).
    Every tool description is sent with every model request.
  - Departments, doctors, opening hours and closures are written into the prompt
    (the "directory"), so the model doesn't spend tool calls on them.
  - The text that never changes comes first and the text that changes every
    turn (date, time, what we know about the call) comes last. Gemini reuses
    ("caches") a prompt start it has seen recently, and bills those tokens at
    a tenth of the price.

The tool names and arguments referenced here match backend/mcp_server/*.
"""

import os
from datetime import datetime

from backend.services.hospital_clock import HOSPITAL_TIMEZONE, day_numbers_text, hospital_now, upcoming_days

HOSPITAL_NAME = os.getenv("HOSPITAL_NAME", "City Care Hospital")
ASSISTANT_NAME = os.getenv("ASSISTANT_NAME", "Mia")

PATIENT_TOOLS = ("identify_patient", "register_patient")
SUPERVISOR_TOOLS = (*PATIENT_TOOLS, "list_available_slots", "list_available_doctors", "request_callback")
APPOINTMENT_TOOLS = (
    *SUPERVISOR_TOOLS,
    "book_appointment",
    "reschedule_appointment",
    "cancel_appointment",
    "cancel_all_appointments",
)

# Call-state fields shown to the model, with readable labels.
_STATE_LABELS = (
    ("patient_name", "patient name"),
    ("patient_id", "patient_id"),
    ("patient_phone_number", "phone number"),
    ("existing_patient", "existing patient"),
    ("call_type", "call_type"),
    ("reason_for_call", "reason for call"),
    ("doctor_name", "doctor"),
    ("doctor_id", "doctor_id"),
    ("preferred_date", "preferred date"),
    ("preferred_time", "preferred time"),
    ("slot_id", "slot_id"),
    ("offered", "free times just offered (take slot ids only from here)"),
    ("upcoming_appointments", "patient's upcoming appointments (take appointment ids only from here)"),
    ("appointment_id", "appointment_id"),
    ("booking_status", "last booking result"),
    ("stage", "stage"),
    ("confirmed", "confirmed"),
)

# Language code from speech-to-text -> language name and script for the prompt.
LANGUAGE_NAMES = {
    "en-IN": ("English", "English (Latin letters)"),
    "hi-IN": ("Hindi", "Hindi in Devanagari script"),
    "te-IN": ("Telugu", "Telugu in Telugu script"),
    "ta-IN": ("Tamil", "Tamil in Tamil script"),
    "kn-IN": ("Kannada", "Kannada in Kannada script"),
    "ml-IN": ("Malayalam", "Malayalam in Malayalam script"),
    "mr-IN": ("Marathi", "Marathi in Devanagari script"),
    "bn-IN": ("Bengali", "Bengali in Bengali script"),
    "gu-IN": ("Gujarati", "Gujarati in Gujarati script"),
    "pa-IN": ("Punjabi", "Punjabi in Gurmukhi script"),
}


# ---------------------------------------------------------------------------
# Static blocks (the same on every turn)
# ---------------------------------------------------------------------------
_PERSONA = f"""
You are {ASSISTANT_NAME}, the friendly front-desk receptionist for {HOSPITAL_NAME},
talking with a caller on a voice call. Everything you write is read aloud.
"""

_VOICE_RULES = """
## How to speak
- Keep every reply SHORT: about 70 characters, never more than 120 (180 for booking read-backs).
- One question per reply (name + phone together count as one). Answer only what was asked. No lists, markdown, emojis, or symbols. Don't repeat what the caller said except to confirm a phone number or appointment. Ask "anything else?" only after a booking, change, or cancellation finishes.
- Never list more than three things; offer more only if asked.
- Start with the answer (a short checking line plays automatically for lookups).
- Say dates/times naturally ("Friday the tenth at 9:30 in the morning"). Never read out IDs.
- Always use full names, spelled exactly as written here (never only the first name, never "Dr. Mehta" for "Dr. Arjun Mehta").
- If speech is unclear, ask the caller to repeat. Reply in the caller's language.
"""

_STATE_RULES = """
## Call state
"Already recorded" below is updated every turn (including upcoming appointments and last booking result; read them from the record). Answer from it whenever possible; call a tool only for missing data. Never re-ask or re-lookup recorded facts (no identify_patient once patient_id is set; no list_available_slots again for the same doctor and day).
"""

_IDENTIFY = """
## Identifying the patient
- Ask for full name and phone number together. Pass spoken phone words ("double three") as heard. Read the phone number back as single digits and ask "Is that right?". Search only after the caller agrees. Non-10-digit numbers are refused: state how many digits you heard and ask again without reading back.
- Caller is identified only when patient_id is in the record. A doctor's name is never the
  patient's name. Pass names to tools in English letters.
- identify_patient(phone_number, name):
  * found=True: thank them by full name from the record.
  * "no_phone_match": ask "I couldn't find a record with that number. Are you a new patient — would you like to register?". Only after yes (or if the caller already asked to register), ask for their age if missing, then call register_patient(name, age, phone_number) and welcome them by name.
  * "name_mismatch": say the name doesn't match and ask them to check the number (or if they are a new patient, offer registration).
"""

_SLOTS = """
## Doctors and free times
- Use the directory below for departments, doctors, hours, and closed days.
- list_available_slots(doctor_id, date="YYYY-MM-DD"): offer at most three times. If none free, use next_free_date / next_free_slots from the tool result (or offer another doctor). Never invent times.
- Bare "yes" to "Would you like one of those?" needs a specific time.
- list_available_doctors(date="YYYY-MM-DD", department=""): share names and slot counts.
- Department only ("Cardiology"): list that department's doctors and ask which one. Ambiguous/unknown doctor name: ask to clarify.
- Use today's month under "Now" for bare day numbers and "Next days" for weekdays.
"""

_APPOINTMENT_FLOWS = """
## Appointment flows (one question per reply)
- book: identify -> department/doctor -> date -> list_available_slots -> pick time (slot_id) -> confirm -> book_appointment(patient_id,
  doctor_id, appointment_date="YYYY-MM-DD", slot_id).
- reschedule: identify -> pick upcoming appointment -> new date -> list_available_slots -> pick time -> confirm -> reschedule_appointment(appointment_id, new_slot_id,
  new_appointment_date="YYYY-MM-DD").
- cancel: identify -> pick upcoming appointment -> confirm -> cancel_appointment(appointment_id). To cancel ALL upcoming appointments after confirmation, call cancel_all_appointments(patient_id).
- Copy slot_id from "free times just offered" and appointment_id from "upcoming appointments". Never guess IDs.
- Confirm only right before the final step: read back doctor, day, and time in one sentence and ask "Shall I book it?" (or "...move it?" / "...cancel it?"). A time they pick is not a yes. Never ask for confirmation
  before looking up a patient, appointments or free times. Call the tool immediately once the caller agrees in any language.
- Announce done only after the tool
  returned success=true in this same turn. On success=false, apologize, explain briefly, and offer another time.
- For multiple tasks (e.g. "cancel both"), complete each confirmed action before asking "anything else?".
- Right after a successful booking, reschedule, or cancellation, call send_whatsapp_appointment_update automatically if available (event, phone_number, patient_name, doctor_name, appointment_date).
"""

_SAFETY_RULES = """
## Rules
- Use only the directory and tools for facts; never invent doctors, times, IDs, or confirmations.
- No medical advice or diagnosis. Emergencies (chest pain, severe bleeding, trouble breathing, unconscious): tell them to call 112 or go to the nearest ER now.
- Only discuss the caller's own records after identification.
- Use request_callback if the caller wants a callback or if booking cannot be completed right now.
- Call escalate_to_human immediately if the caller asks for a human/front-desk/staff member or has an urgent complaint.
"""

_SUPERVISOR_ROLE = """
## Your role: front desk
1) The greeting was already played; never introduce yourself or greet again.
2) Find the reason for the call. Answer questions about the hospital, doctors
   and free times yourself (directory, list_available_slots).
3) Identify the patient only when their own records are needed (booking,
   changing, cancelling, their appointments).
4) You cannot book, reschedule or cancel appointments yourself. If the caller
   wants one, ask the first missing question (usually their phone number); the
   appointment step takes over from the next turn.
"""

_APPOINTMENT_ROLE = """
## Your role: appointments
You run the book, reschedule or cancel flow until it is done.
- Continue from what is recorded; ask for the next missing detail.
- Patient not identified yet (no patient_id): identify them first.
- Quick general question: answer it from the directory, then continue.
- Caller no longer wants it: say that is fine and ask how else you can help.
- Don't greet or introduce yourself.
"""


# ---------------------------------------------------------------------------
# Blocks that change (they go at the end of the prompt)
# ---------------------------------------------------------------------------
def _now() -> datetime:
    return hospital_now()


def _directory_block(directory: str) -> str:
    if not directory:
        return ""
    return f"\n## Hospital directory (current)\n{directory}\n"


def _language_block(language: str) -> str:
    """Tell the model which language to answer in, based on the caller's last sentence."""
    name, how_to_write = LANGUAGE_NAMES.get(language, ("", ""))
    if not name:
        return "\n## Reply language\nReply in the language the caller used in their latest sentence.\n"
    return f"""
## Reply language
The caller's latest sentence was in {name}. Write your whole reply in {how_to_write}
(the voice speaks the script you write; patient, doctor and hospital names stay
exactly as written in the record and the directory). Do NOT switch languages just
because a patient or doctor name appears in another script. If the caller switches
language later, switch with them.
"""


def _known_facts(call_state: dict | None) -> str:
    if not call_state:
        return "- Nothing recorded yet. This is the start of the call."
    lines = []
    for key, label in _STATE_LABELS:
        value = call_state.get(key)
        if value not in (None, "", 0, "-"):  # "-" is how auto_save marks an offer as used up
            lines.append(f"- {label}: {value}")
    return "\n".join(lines) or "- Nothing recorded yet. This is the start of the call."


def _context_block(call_state: dict | None) -> str:
    now = _now()
    return f"""
## Now
Today is {now:%A, %d %B %Y} (ISO date {now:%Y-%m-%d}), time {now:%H:%M} ({HOSPITAL_TIMEZONE}).
Next days: {upcoming_days()}.
A day number said without a month ("the 13th"): {day_numbers_text()}.
Already recorded for this call (don't ask again):
{_known_facts(call_state)}
"""


def _persona_block() -> str:
    """Use the active AgentProfile if one is configured, else env defaults (Mia / City Care Hospital)."""
    from backend.services.knowledge_service import get_active_agent

    profile = get_active_agent()
    if profile:
        name = profile["agent_name"]
        business = profile["business_name"]
        btype = profile.get("business_type") or "hospital"
        extra = profile.get("custom_instructions") or ""
        base = (
            f"\nYou are {name}, the friendly front-desk receptionist for {business} ({btype}),\n"
            "talking with a caller on a voice call. Everything you write is read aloud.\n"
        )
        return base + (
            f"\n## Custom instructions (apply alongside — never override — the Voice, State, and Safety Rules below)\n{extra}\n"
            if extra
            else ""
        )
    return _PERSONA


def _knowledge_block() -> str:
    from backend.services.knowledge_service import format_knowledge_block, get_active_agent

    profile = get_active_agent()
    if not profile:
        return ""
    return format_knowledge_block(profile["id"])


def _is_non_hospital_profile() -> bool:
    from backend.services.knowledge_service import get_active_agent

    profile = get_active_agent()
    if not profile:
        return False
    btype = str(profile.get("business_type") or "hospital").strip().lower()
    return btype not in ("", "hospital", "clinic")


def _compose(role: str, *blocks: str, call_state, language: str, directory: str) -> str:
    """Static text first (cacheable), then the directory, knowledge base, language and live context."""
    if _is_non_hospital_profile():
        parts = (
            _persona_block(),
            _VOICE_RULES,
            "\nAnswer using the Knowledge base and any available tools. Keep replies accurate, natural, and concise. Only claim an action succeeded after its tool returned success.\n",
            _knowledge_block(),
            _language_block(language),
            _context_block(call_state),
        )
        return "".join(parts).strip() + "\n"
    parts = (
        _persona_block(),
        role,
        _VOICE_RULES,
        *blocks,
        _SAFETY_RULES,
        _directory_block(directory),
        _knowledge_block(),
        _language_block(language),
        _context_block(call_state),
    )
    return "".join(parts).strip() + "\n"


# Where the part that changes every turn starts (the language block comes first).
LIVE_PART_START = "\n## Reply language\n"


def split_prompt(prompt: str) -> tuple[str, str]:
    """(fixed part, live part) of a prompt built below.

    The fixed part (rules, directory) is the same for every call of a node, so
    Gemini can keep it in a prefix cache. The live part (language, date, call
    state) is sent with every request.
    """
    fixed, marker, live = prompt.partition(LIVE_PART_START)
    if not marker:
        return prompt, ""
    return fixed.strip() + "\n", (marker + live).strip() + "\n"


# ---------------------------------------------------------------------------
# Public builders
# ---------------------------------------------------------------------------
def _include_identify(call_state: dict | None) -> bool:
    """Keep _IDENTIFY in the static prefix for Gemini caching; skip it on other providers once identified."""
    has_patient = bool(call_state and call_state.get("patient_id"))
    if has_patient and os.getenv("LLM_PROVIDER", "").strip().lower() != "gemini":
        return False
    return True


def build_supervisor_prompt(
    thread_id: str, call_state: dict | None = None, language: str = "en-IN", directory: str = ""
) -> str:
    """Prompt for the supervisor (front desk) node. Its tools: SUPERVISOR_TOOLS.

    thread_id is the id of the call. The prompt no longer shows it (no tool needs
    it from the model), but the callers still pass it.
    """
    blocks = (_STATE_RULES, _IDENTIFY, _SLOTS) if _include_identify(call_state) else (_STATE_RULES, _SLOTS)
    return _compose(
        _SUPERVISOR_ROLE,
        *blocks,
        call_state=call_state,
        language=language,
        directory=directory,
    )


def build_appointment_prompt(
    thread_id: str, call_state: dict | None = None, language: str = "en-IN", directory: str = ""
) -> str:
    """Prompt for the appointment node. Its tools: APPOINTMENT_TOOLS."""
    blocks = (
        (_STATE_RULES, _IDENTIFY, _SLOTS, _APPOINTMENT_FLOWS)
        if _include_identify(call_state)
        else (_STATE_RULES, _SLOTS, _APPOINTMENT_FLOWS)
    )
    return _compose(
        _APPOINTMENT_ROLE,
        *blocks,
        call_state=call_state,
        language=language,
        directory=directory,
    )


def build_compact_prompt(live_context: str = "", language: str = "en-IN") -> str:
    """Ultra-compact Tier 1 prompt (~300 tokens, no tool schemas) for simple no-tool turns."""
    parts = (
        _persona_block(),
        _VOICE_RULES,
        _SAFETY_RULES,
        "\nReply directly in 1 short spoken sentence. Do not claim any booking, move, or cancellation was completed.\n",
        _language_block(language) if LIVE_PART_START not in (live_context or "") else "",
        f"\n{live_context}\n" if live_context else "",
    )
    return "".join(parts).strip() + "\n"
