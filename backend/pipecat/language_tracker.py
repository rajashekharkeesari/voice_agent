"""Remembers which language the caller spoke last.

Gnani speech-to-text detects the language of every sentence and puts it on the
transcript. The tracker copies it into a CallLanguage object, so the graph can
tell the AI model which language to answer in.
"""

from pipecat.frames.frames import Frame, TranscriptionFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from backend.services.phone_number import spoken_digits

DEFAULT_LANGUAGE = "en-IN"

# "name" in the languages the bot speaks. When the bot's last reply asked for
# the caller's name, the answer is usually just the name.
NAME_WORDS = ("name", "नाम", "పేరు", "பெயர்", "ಹೆಸರು", "പേര്", "नाव", "নাম", "નામ", "ਨਾਮ")
# A name answer is short ("Kesari Rajasekhar", "my name is Raj Kumar").
NAME_ANSWER_MAX_WORDS = 4
# Answers this short are often only a name ("Mehta", "Cardiology", "Rajasekhar").
SHORT_ANSWER_MAX_WORDS = 2

# Common short replies that really are Hindi or Telugu (not names). A short
# answer switches the language only if it has one of these. English is not
# listed: callers mix "yes" and "okay" into Hindi and Telugu all the time.
LANGUAGE_WORDS = {
    "en-IN": {
        "hello", "hi", "hey", "thanks", "thank", "please", "sorry", "bye", "goodbye", "english",
    },
    "hi-IN": {
        "हाँ", "हां", "जी", "हाँजी", "नहीं", "नही", "ना", "नमस्ते", "नमस्कार", "धन्यवाद", "शुक्रिया",
        "ठीक", "अच्छा", "क्या", "कब", "कहाँ", "कैसे", "बताइए", "बोलिए", "मुझे", "मेरा", "चाहिए",
    },
    "te-IN": {
        "అవును", "అవునండి", "ఔను", "కాదు", "లేదు", "వద్దు", "నమస్కారం", "నమస్తే", "నమస్కారమండి",
        "ధన్యవాదాలు", "సరే", "సరేనండి", "ఏమిటి", "ఏంటి", "ఎప్పుడు", "ఎక్కడ", "ఎలా", "చెప్పండి", "నాకు", "నా", "కావాలి",
    },
}
_PUNCTUATION = ".,!?।॥;:\"'()"


def _words(text: str) -> list[str]:
    return [word.strip(_PUNCTUATION) for word in (text or "").split() if word.strip(_PUNCTUATION)]


def reply_language(detected: str, current: str, last_bot_reply: str, caller_text: str) -> str:
    """The language for the bot's next reply.

    Normally the language the caller just spoke (detected). But speech-to-text
    tags a name by how it sounds: an English caller saying "Rajasekhar" or
    "Mehta" comes back as Telugu or Hindi. So the language stays the same when:
      - the bot asked for the caller's name and the answer is short (up to 4 words), or
      - the answer is 1-2 words and none of them is a common word of the new
        language (LANGUAGE_WORDS), so it is probably a name.
    A full sentence, or a short real reply like "हाँ" or "నమస్కారం", still switches.
    """
    if not detected or not current or detected == current:
        return detected or current
    words = _words(caller_text)

    asked_for_name = any(word in (last_bot_reply or "").lower() for word in NAME_WORDS)
    if asked_for_name and len(words) <= NAME_ANSWER_MAX_WORDS:
        return current

    known_words = LANGUAGE_WORDS.get(detected, set())
    if len(words) <= SHORT_ANSWER_MAX_WORDS and not any(word in known_words for word in words):
        return current
    if not mostly_written_in(detected, caller_text):
        # A mixed sentence: "I want to meet à°•à°¾à°µà±à°¯ à°°à±†à°¡à±à°¡à°¿" is English with a Telugu name, but
        # speech-to-text tagged it Telugu. Switching on it made the bot jump between languages.
        return current
    return detected


# The script each language is written in, as a range of Unicode characters.
SCRIPTS = {
    "hi-IN": ("\u0900", "\u097f"),  # Devanagari
    "te-IN": ("\u0c00", "\u0c7f"),  # Telugu
}
# Spoken numbers are not counted: "nine three nine two ..." is the same in every language.
NUMBER_WORDS_EXTRA = {"double", "triple"}


def _written_in(word: str) -> str:
    """The language whose script the word is written in: "te-IN", "hi-IN", "en-IN" or ""."""
    for language, (first, last) in SCRIPTS.items():
        if any(first <= char <= last for char in word):
            return language
    if word.isascii() and any(char.isalpha() for char in word):
        return "en-IN"
    return ""


def mostly_written_in(language: str, caller_text: str) -> bool:
    """True when more than half of the caller's words are written in this language's script.

    Numbers do not count. A language whose script is not checked (not English, Hindi or
    Telugu) is always True, so speech-to-text decides alone, as before.
    """
    if language not in SCRIPTS and language != "en-IN":
        return True
    counted = [
        _written_in(word)
        for word in _words(caller_text)
        if not spoken_digits(word) and word.lower() not in NUMBER_WORDS_EXTRA and _written_in(word)
    ]
    if not counted:
        return True
    return counted.count(language) * 2 > len(counted)


class CallLanguage:
    """The language of the caller's latest sentence, as a code like "te-IN"."""

    def __init__(self, code: str = DEFAULT_LANGUAGE):
        self.code = code
        self.locked = False
        self._streak = 0
        self._last_detected = code


_EXPLICIT_SWITCH = {
    "en-IN": (
        "speak in english", "in english", "english please", "english lo",
        "ఇంగ్లీష్ లో", "ఇంగ్లీష్‌లో", "ఇంగ్లీషులో", "इंग्लिश में", "अंग्रेजी में", "अंग्रेज़ी में",
    ),
    "hi-IN": (
        "speak in hindi", "in hindi", "hindi me", "hindi mein", "hindi lo",
        "हिंदी में", "हिन्दी में", "హిందీమే", "హిందీలో", "హిందీ లో", "హిందీ మాట్లాడ",
    ),
    "te-IN": (
        "speak in telugu", "in telugu", "telugu lo", "telugu me", "telugu mein",
        "తెలుగులో", "తెలుగు లో", "తెలుగు మాట్లాడ", "तेलुगु में", "तेलुगू में",
    ),
}


def _explicit_language_switch(text: str) -> str:
    lowered = (text or "").lower()
    for code, phrases in _EXPLICIT_SWITCH.items():
        if any(p in lowered for p in phrases):
            return code
    return ""


class LanguageTracker(FrameProcessor):
    """Place it right after speech-to-text. It passes every frame on unchanged.

    Set LOCK_CALL_LANGUAGE=on to lock the call language after 2 matching sentences
    (explicit switch requests like 'speak in Telugu' always unlock and switch).
    """

    def __init__(self, call_language: CallLanguage):
        import os

        super().__init__()
        self._call_language = call_language
        self._lock_enabled = os.getenv("LOCK_CALL_LANGUAGE", "off").strip().lower() in ("on", "1", "true", "yes")

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        # Opt-in speculative cache warmup on interim transcripts (zero LLM/tool execution).
        if type(frame).__name__ == "InterimTranscriptionFrame" and getattr(frame, "text", ""):
            import os

            if os.getenv("SPECULATIVE_PREFILL", "off").strip().lower() in ("on", "1", "true", "yes"):
                text = frame.text.strip()
                if len(text.split()) >= 3:
                    from backend.agents.directory import get_directory

                    get_directory()

        if isinstance(frame, TranscriptionFrame) and frame.language:
            detected = str(frame.language)
            text = (frame.text or "").strip()
            explicit = _explicit_language_switch(text)
            if explicit:
                self._call_language.code = explicit
                self._call_language.locked = True
                self._call_language._last_detected = explicit
                self._call_language._streak = 2
            elif self._lock_enabled and self._call_language.locked:
                pass
            elif self._lock_enabled:
                next_code = reply_language(
                    detected=detected,
                    current=self._call_language.code,
                    last_bot_reply="",
                    caller_text=text,
                )
                self._call_language.code = next_code
                if next_code == self._call_language._last_detected and len(_words(text)) >= 3:
                    self._call_language._streak += 1
                    if self._call_language._streak >= 2:
                        self._call_language.locked = True
                else:
                    self._call_language._last_detected = next_code
                    self._call_language._streak = 1
            else:
                self._call_language.code = reply_language(
                    detected=detected,
                    current=self._call_language.code,
                    last_bot_reply="",
                    caller_text=text,
                )

        await self.push_frame(frame, direction)
