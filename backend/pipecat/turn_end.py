"""Ends the caller's turn as soon as a short answer has been transcribed.

Pipecat's end-of-turn model (Smart Turn) only listens to the sound of the voice. It often
takes a one-word answer ("Yes.", "Twelve.", "Cardiology.") for an unfinished sentence, and
then waits TURN_END_SILENCE_SECS of silence before the bot may answer. In the recorded
calls those answers waited up to 2.8 s, while full sentences waited about 0.01 s.

ShortAnswerTurnStop is pipecat's normal stop strategy plus one rule: when the caller has
stopped speaking and the final transcript is a short answer that does not end in the
middle of a phrase ("my name is", "book with"), the turn ends at once.
"""
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy

from backend.services.phone_number import spoken_digits

# A short answer is at most this many words; a complete question up to QUESTION_MAX_WORDS.
SHORT_ANSWER_MAX_WORDS = 3
QUESTION_MAX_WORDS = 6
QUESTION_STARTERS = {"how", "what", "when", "where", "who", "which", "is", "are", "can", "do", "does"}
# A sentence ending in one of these words is not finished ("My name is", "I want to").
DANGLING_WORDS = {
    "a", "an", "the", "is", "am", "are", "my", "to", "with", "for", "and", "or", "of", "at", "on", "in",
    "i", "want", "need", "book", "like", "doctor", "dr", "number", "name",
    "मेरा", "मेरी", "और", "का", "की", "के", "से", "को", "नाम", "నా", "మరియు", "పేరు",
}
_PUNCTUATION = ".,!?।॥;:\"'"

_PHONE_ASK_WORDS = (
    "phone", "mobile", "number", "10-digit", "ten-digit", "digit",
    "फ़ोन", "फोन", "मोबाइल", "नंबर", "ఫోన్", "మొబైల్", "నంబర్",
)
_NAME_ASK_WORDS = ("full name", "your name", "आपका नाम", "పేరు")
_DOCTOR_ASK_WORDS = ("which doctor", "doctor would you like", "कौन से डॉक्टर", "ఏ డాక్టర్")
_DEPT_ASK_WORDS = ("which department", "department", "विभाग", "విభాగం")
_TIME_ASK_WORDS = ("which time", "what time", "time suits", "कौन सा समय", "ఏ సమయం")
_DATE_ASK_WORDS = ("which date", "what date", "what day", "which day", "किस दिन", "ఏ తేదీ")
_CONFIRM_ASK_WORDS = (
    "is that right", "is that correct", "shall i", "should i", "confirm",
    "would you like", "సరి", "చేయమంటారా", "అవునా", "क्या मैं", "सही है",
)

# Configurable silence windows (ms) by expected answer type (used by pipeline & benchmarks).
import os

ENDPOINT_SILENCE_MS = {
    "confirm": int(os.getenv("ENDPOINT_CONFIRM_MS", "300")),
    "doctor": int(os.getenv("ENDPOINT_CHOICE_MS", "380")),
    "department": int(os.getenv("ENDPOINT_CHOICE_MS", "380")),
    "time": int(os.getenv("ENDPOINT_CHOICE_MS", "380")),
    "date": int(os.getenv("ENDPOINT_CHOICE_MS", "450")),
    "normal": int(os.getenv("ENDPOINT_NORMAL_MS", "550")),
    "name": int(os.getenv("ENDPOINT_NAME_MS", "850")),
    "locality": int(os.getenv("ENDPOINT_LOCALITY_MS", "700")),
    "budget": int(os.getenv("ENDPOINT_BUDGET_MS", "800")),
    "order_ref": int(os.getenv("ENDPOINT_ORDER_REF_MS", "1000")),
    "issue": int(os.getenv("ENDPOINT_ISSUE_MS", "950")),
    "open_ended": int(os.getenv("ENDPOINT_OPEN_MS", "850")),
    "phone": int(os.getenv("ENDPOINT_PHONE_MS", "1200")),
}

# Per-vertical conservative silence multipliers (never cut callers off mid-thought).
DEFAULT_ENDPOINTING_PROFILES: dict[str, dict[str, int]] = {
    "hospital": {"confirm": 300, "phone": 1200, "name": 850, "open_ended": 850},
    "clinic": {"confirm": 300, "phone": 1200, "name": 850, "open_ended": 850},
    "dental": {"confirm": 300, "phone": 1200, "name": 850, "open_ended": 850},
    "diagnostic_lab": {"confirm": 300, "phone": 1200, "name": 850, "open_ended": 850},
    "salon": {"confirm": 280, "phone": 1100, "time": 360, "open_ended": 750},
    "real_estate": {"confirm": 320, "phone": 1200, "locality": 750, "budget": 900, "open_ended": 950},
    "customer_support": {"confirm": 320, "phone": 1200, "order_ref": 1050, "issue": 1050, "open_ended": 1000},
    "service_desk": {"confirm": 300, "phone": 1200, "issue": 900, "open_ended": 850},
}


def endpoint_silence_ms(expected_type: str, business_type: str = "") -> int:
    if business_type:
        profile = DEFAULT_ENDPOINTING_PROFILES.get(business_type.strip().lower(), {})
        if expected_type in profile:
            return profile[expected_type]
    return ENDPOINT_SILENCE_MS.get(expected_type, ENDPOINT_SILENCE_MS["normal"])


def expected_answer_type(last_bot_reply: str, explicit_state_type: str = "") -> str:
    """Use explicit call-state expected_answer_type first; fall back to lightweight keyword check.

    Returns one of: confirm | phone | name | doctor | department | time | date | open_ended | normal.
    """
    if explicit_state_type in ENDPOINT_SILENCE_MS:
        return explicit_state_type
    lowered = (last_bot_reply or "").lower()
    if any(w in lowered for w in _PHONE_ASK_WORDS):
        return "phone"
    if any(w in lowered for w in _CONFIRM_ASK_WORDS):
        return "confirm"
    if any(w in lowered for w in _DOCTOR_ASK_WORDS):
        return "doctor"
    if any(w in lowered for w in _DEPT_ASK_WORDS):
        return "department"
    if any(w in lowered for w in _TIME_ASK_WORDS):
        return "time"
    if any(w in lowered for w in _DATE_ASK_WORDS):
        return "date"
    if any(w in lowered for w in _NAME_ASK_WORDS):
        return "name"
    return "normal"


def is_short_answer(text: str, expected_type: str = "normal") -> bool:
    """State-aware completeness check for short/complete answers.

    - 'phone': never finalize early unless 10 digits are already heard (avoids cutting off
      mid-phone-number pauses). Empty transcripts still finalize immediately.
    - 'confirm': finalize short yes/no, department, or doctor picks immediately.
    - 'normal': short finished answers or complete sentences/questions ending in ?/!/।.
    """
    raw = (text or "").strip()
    if not raw:
        return False
    if expected_type == "phone":
        digits = spoken_digits(raw)
        if 1 <= len(digits) < 10:
            return False
        if len(digits) >= 10:
            return True
    words = [word.strip(_PUNCTUATION).lower() for word in raw.split()]
    words = [word for word in words if word]
    if not words or words[-1] in DANGLING_WORDS:
        return False
    if expected_type in ("confirm", "doctor", "department", "time") and len(words) <= 4:
        return True
    if len(words) <= SHORT_ANSWER_MAX_WORDS:
        return True
    if raw.endswith(("?", "!", "।")):
        return True
    return len(words) <= QUESTION_MAX_WORDS and words[0] in QUESTION_STARTERS


class ShortAnswerTurnStop(TurnAnalyzerUserTurnStopStrategy):
    """TurnAnalyzerUserTurnStopStrategy that uses state-aware dynamic endpointing.

    Reads the strategy's own state (pipecat 1.12): _vad_user_speaking, _vad_stopped,
    _turn_complete, _transcript_finalized and _text, all set by the parent class.
    """

    def __init__(self, *args, get_last_bot_reply=None, get_expected_type=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._get_last_bot_reply = get_last_bot_reply
        self._get_expected_type = get_expected_type

    async def _handle_transcription(self, frame):
        await super()._handle_transcription(frame)
        await self._end_short_answer()

    async def _handle_vad_user_stopped_speaking(self, frame):
        await super()._handle_vad_user_stopped_speaking(frame)
        await self._end_short_answer()  # the transcript may have arrived first

    async def _end_short_answer(self):
        last_reply = self._get_last_bot_reply() if self._get_last_bot_reply else ""
        explicit_type = self._get_expected_type() if self._get_expected_type else ""
        expected = expected_answer_type(last_reply, explicit_state_type=explicit_type)
        text_ready = not (self._text or "").strip() or is_short_answer(self._text, expected_type=expected)
        if (
            self._vad_stopped
            and not self._vad_user_speaking
            and not self._turn_complete
            and self._transcript_finalized
            and text_ready
        ):
            self._turn_complete = True  # Smart Turn said "unfinished"; the words say otherwise
            await self._maybe_trigger_user_turn_stopped()
