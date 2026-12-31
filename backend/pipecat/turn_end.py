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
_CONFIRM_ASK_WORDS = (
    "is that right", "is that correct", "shall i", "should i", "confirm",
    "would you like", "which department", "which doctor", "which time",
    "సరి", "చేయమంటారా", "అవునా", "क्या मैं", "सही है",
)


def expected_answer_type(last_bot_reply: str) -> str:
    """Infer what the bot just asked for without an LLM call:
    'phone' | 'confirm' | 'normal'."""
    lowered = (last_bot_reply or "").lower()
    if any(w in lowered for w in _PHONE_ASK_WORDS):
        return "phone"
    if any(w in lowered for w in _CONFIRM_ASK_WORDS):
        return "confirm"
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
        return True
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
    if expected_type == "confirm" and len(words) <= 4:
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

    def __init__(self, *args, get_last_bot_reply=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._get_last_bot_reply = get_last_bot_reply

    async def _handle_transcription(self, frame):
        await super()._handle_transcription(frame)
        await self._end_short_answer()

    async def _handle_vad_user_stopped_speaking(self, frame):
        await super()._handle_vad_user_stopped_speaking(frame)
        await self._end_short_answer()  # the transcript may have arrived first

    async def _end_short_answer(self):
        last_reply = self._get_last_bot_reply() if self._get_last_bot_reply else ""
        expected = expected_answer_type(last_reply)
        if (
            self._vad_stopped
            and not self._vad_user_speaking
            and not self._turn_complete
            and self._transcript_finalized
            and is_short_answer(self._text, expected_type=expected)
        ):
            self._turn_complete = True  # Smart Turn said "unfinished"; the words say otherwise
            await self._maybe_trigger_user_turn_stopped()
