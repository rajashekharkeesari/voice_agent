"""A short spoken line when the agent starts a tool, so the caller doesn't hear silence.

The line is said only when a tool call really starts (patient lookup, slot search, booking...):
"Checking Dr. Priya Nair's times." It has several wordings, and it names the doctor when the
tool call has one. A question the model can answer from the call record or the hospital
directory needs no tool, so it gets no tool line. At most ONE tool line per turn.
When the bot has said nothing after THINKING_SECONDS, a short "One moment." is said too
(see thinking_line). Text to speech is billed per character, so the lines are short.

How a line reaches text to speech: VoiceGraph.astream (Graph/workflow.py) starts a "speaker"
for the turn with start_turn(). The tool wrapper in agent_runner.py calls say_for_tool(). The
speaker hands the line to astream, which speaks it before the final answer.
"""
import os
import random
import re
from contextvars import ContextVar

from backend.agents.directory import doctor_name
from backend.nodes.confirmation import asked_a_question, asked_to_confirm, is_yes
from backend.services.phone_number import spoken_digits

# Tool name -> kind of lookup. Tools not listed here get no line. Doctors,
# departments and hours need no lookup (they are in the prompt), so no line.
TOOL_KINDS = {
    "identify_patient": "patient",
    "find_patient_by_phone": "patient",
    "find_patient_by_name": "patient",
    "register_patient": "register",
    "get_patient_appointments": "appointments",
    "list_available_slots": "availability",
    "list_available_doctors": "availability",
    "book_appointment": "book",
    "reschedule_appointment": "reschedule",
    "cancel_appointment": "cancel",
    "request_callback": "callback",
}

# Tool lines: several wordings per kind. "{doctor}" is replaced by the doctor's
# name; a wording with it is only used when the name is known (English only:
# a Latin-letter name inside a Hindi or Telugu sentence is read less well).
LINES = {
    "en-IN": {
        "patient": ["Checking your record.", "Let me find your details.", "Looking you up now.", "One second, pulling up your file."],
        "register": ["Registering you now.", "Setting up your record.", "Adding you to our system."],
        "appointments": ["Checking your appointments.", "Pulling up your bookings.", "Let me see your appointments."],
        "availability": [
            "Checking the doctor's times.",
            "Let me see what's free.",
            "Looking at the schedule.",
            "Checking {doctor}'s times.",
            "Looking at {doctor}'s schedule.",
        ],
        "book": ["Booking it now.", "Reserving that slot.", "Confirming your booking.", "Booking you with {doctor}."],
        "reschedule": ["Changing it now.", "Moving your appointment.", "Updating your booking."],
        "cancel": ["Cancelling it now.", "Cancelling that for you.", "Taking care of the cancellation."],
        "callback": ["Noting your callback request.", "Saving a callback request for you."],
    },
    "hi-IN": {
        "patient": ["आपका रिकॉर्ड देख रही हूँ।", "आपकी जानकारी खोज रही हूँ।", "एक पल, फ़ाइल देख रही हूँ।"],
        "register": ["रजिस्ट्रेशन कर रही हूँ।", "आपका रिकॉर्ड बना रही हूँ।"],
        "appointments": ["अपॉइंटमेंट देख रही हूँ।", "आपकी बुकिंग देख रही हूँ।"],
        "availability": ["डॉक्टर का समय देख रही हूँ।", "देखती हूँ कौन सा समय खाली है।", "शेड्यूल देख रही हूँ।"],
        "book": ["बुक कर रही हूँ।", "वह समय आपके लिए रख रही हूँ।"],
        "reschedule": ["बदल रही हूँ।", "आपकी अपॉइंटमेंट बदल रही हूँ।"],
        "cancel": ["रद्द कर रही हूँ।", "इसे रद्द कर देती हूँ।"],
        "callback": ["कॉलबैक अनुरोध दर्ज कर रही हूँ।", "आपका कॉलबैक नोट कर रही हूँ।"],
    },
    "te-IN": {
        "patient": ["మీ రికార్డు చూస్తున్నాను.", "మీ వివరాలు వెతుకుతున్నాను.", "ఒక్క నిమిషం, ఫైల్ చూస్తున్నాను."],
        "register": ["నమోదు చేస్తున్నాను.", "మీ రికార్డు తయారు చేస్తున్నాను."],
        "appointments": ["అపాయింట్‌మెంట్లు చూస్తున్నాను.", "మీ బుకింగ్‌లు చూస్తున్నాను."],
        "availability": ["డాక్టర్ సమయం చూస్తున్నాను.", "ఏ సమయం ఖాళీగా ఉందో చూస్తున్నాను.", "షెడ్యూల్ చూస్తున్నాను."],
        "book": ["బుక్ చేస్తున్నాను.", "ఆ సమయాన్ని మీకోసం రిజర్వ్ చేస్తున్నాను."],
        "reschedule": ["మారుస్తున్నాను.", "మీ అపాయింట్‌మెంట్ మారుస్తున్నాను."],
        "cancel": ["రద్దు చేస్తున్నాను.", "దాన్ని రద్దు చేస్తున్నాను."],
        "callback": ["కాల్‌బ్యాక్ అభ్యర్థన నమోదు చేస్తున్నాను.", "మీ కాల్‌బ్యాక్ నోట్ చేస్తున్నాను."],
    },
}

# Said when the bot has said nothing THINKING_SECONDS after the caller's sentence reached it.
# Default 2.0 s avoids awkward double utterances when replies arrive near 1.5 s.
# THINKING_LINE_SECONDS=0 turns it off.
THINKING_SECONDS = float(os.getenv("THINKING_LINE_SECONDS", "2.0"))
THINKING_LINES = {
    "en-IN": ["One moment.", "Just a second.", "Sure, one moment.", "Let me check."],
    "hi-IN": ["एक पल।", "एक सेकंड।", "जी, देख रही हूँ।"],
    "te-IN": ["ఒక్క క్షణం.", "ఒక్క నిమిషం.", "సరే, చూస్తున్నాను."],
}


def thinking_line(language: str) -> str:
    return _pick(THINKING_LINES.get(language, THINKING_LINES["en-IN"]))


# Farewells that should end the call after the bot finishes saying goodbye.
_FAREWELL_PHRASES = (
    "bye",
    "goodbye",
    "good bye",
    "bye bye",
    "see you",
    "take care",
    "ok bye",
    "okay bye",
    "thanks bye",
    "thank you bye",
    "that's all bye",
    "अलविदा",
    "बाय",
    "బై",
    "బాయ్",
    "ఉండండి",
)

# Short social turns (farewells, thanks, bare greetings) never need "One moment." or a tool filler.
_SKIP_FILLER_PHRASES = _FAREWELL_PHRASES + (
    "have a good day",
    "have a nice day",
    "thank you",
    "thanks",
    "thx",
    "tq",
    "tysm",
    "that's all",
    "thats all",
    "nothing else",
    "no thanks",
    "no thank you",
    "have a great day",
    "you too",
    "same to you",
    "ok",
    "okay",
    "alright",
    "alright bye",
    "hello",
    "hi",
    "hey",
    "good morning",
    "good afternoon",
    "good evening",
    "good night",
    "gm",
    "gn",
    "how are you",
    "how are u",
    "how r u",
    "how's it going",
    "hows it going",
    "how do you do",
    "what's up",
    "whats up",
    "namaste",
    "नमस्ते",
    "सुप्रभात",
    "कैसे हैं",
    "आप कैसे हैं",
    "धन्यवाद",
    "शुक्रिया",
    "నమస్కారం",
    "శుభోదయం",
    "ఎలా ఉన్నారు",
    "ధన్యవాదాలు",
)

_ACTION_HINTS = ("book", "cancel", "reschedul", "move", "appointment", "doctor", "slot", "time", "date", "बुक", "रद्द", "బుక్", "రద్దు")


def _clean_short_phrase(user_text: str) -> str:
    cleaned = re.sub(r"[.,!?।॥;:\"'’]+", " ", (user_text or "").lower())
    cleaned = " ".join(cleaned.split())
    if not cleaned or len(cleaned.split()) > 8:
        return ""
    if any(hint in cleaned for hint in _ACTION_HINTS):
        return ""
    return cleaned


_SOCIAL_REPLIES = {
    "en-IN": {
        "farewell": "Goodbye! Take care.",
        "thanks": "You're welcome! Anything else I can help with?",
        "morning": "Good morning! How can I help you today?",
        "afternoon": "Good afternoon! How can I help you today?",
        "evening": "Good evening! How can I help you today?",
        "how_are_you": "I'm doing well, thank you! How can I help you today?",
        "greeting": "Hi there! Thanks for asking, I'm doing well. How can I help you today?",
        "ack": "Is there anything else I can help you with?",
        "repeat": "Sorry, I didn't catch that. Could you repeat?",
    },
    "hi-IN": {
        "farewell": "धन्यवाद, अलविदा! अपना ख्याल रखिएगा।",
        "thanks": "आपका स्वागत है! क्या मैं आपकी और कोई मदद कर सकती हूँ?",
        "morning": "सुप्रभात! मैं आपकी कैसे मदद कर सकती हूँ?",
        "afternoon": "नमस्ते! मैं आपकी कैसे मदद कर सकती हूँ?",
        "evening": "शुभ संध्या! मैं आपकी कैसे मदद कर सकती हूँ?",
        "how_are_you": "मैं ठीक हूँ, धन्यवाद! मैं आपकी कैसे मदद कर सकती हूँ?",
        "greeting": "नमस्ते! पूछने के लिए धन्यवाद, मैं ठीक हूँ। मैं आपकी कैसे मदद कर सकती हूँ?",
        "ack": "क्या मैं आपकी और कोई मदद कर सकती हूँ?",
        "repeat": "माफ़ कीजिए, मैं सुन नहीं पाई। कृपया दोबारा बोलिए।",
    },
    "te-IN": {
        "farewell": "ధన్యవాదాలు, బై! జాగ్రత్తగా ఉండండి.",
        "thanks": "స్వాగతం! మీకు ఇంకా ఏదైనా సహాయం కావాలా?",
        "morning": "శుభోదయం! నేను మీకు ఎలా సహాయం చేయగలను?",
        "afternoon": "నమస్కారం! నేను మీకు ఎలా సహాయం చేయగలను?",
        "evening": "శుభ సాయంత్రం! నేను మీకు ఎలా సహాయం చేయగలను?",
        "how_are_you": "నేను బాగున్నాను, ధన్యవాదాలు! మీకు ఎలా సహాయం చేయగలను?",
        "greeting": "నమస్కారం! అడిగినందుకు ధన్యవాదాలు, నేను బాగున్నాను. మీకు ఎలా సహాయం చేయగలను?",
        "ack": "మీకు ఇంకా ఏదైనా సహాయం కావాలా?",
        "repeat": "క్షమించండి, నాకు సరిగ్గా వినిపించలేదు. మళ్లీ చెప్పగలరా?",
    },
}


def repeat_reply(language: str = "en-IN") -> str:
    """Short cached prompt when STT returns empty / unrecognized audio."""
    return _SOCIAL_REPLIES.get(language, _SOCIAL_REPLIES["en-IN"])["repeat"]


def instant_social_reply(user_text: str, language: str = "en-IN", last_bot_reply: str = "") -> str:
    """Return an instant 0 ms reply for pure social turns (bye, thanks, greetings, bare ok).

    Returns "" whenever the message could need a real answer or a tool call.
    """
    cleaned = _clean_short_phrase(user_text)
    if not cleaned:
        return ""
    # Allow addressing any active agent by name ("Hi, Maya.", "Hi, Priya.", "Hi, Ria.", "Thanks Riya").
    agent_names = {"maya", "మాయ", "माया", "riya", "ria", "priya", "ananya", "meera", "kavya", "neha", "aarav"}
    try:
        from backend.services.knowledge_service import get_active_agent

        active = get_active_agent()
        if active and active.get("agent_name"):
            agent_names.add(str(active["agent_name"]).strip().lower())
    except Exception:  # noqa: BLE001
        pass
    name_alt = "|".join(re.escape(n) for n in sorted(agent_names, key=len, reverse=True))
    cleaned_no_name = re.sub(rf"\s+(?:{name_alt})$", "", cleaned).strip()
    if cleaned_no_name:
        cleaned = cleaned_no_name
    replies = _SOCIAL_REPLIES.get(language, _SOCIAL_REPLIES["en-IN"])
    if is_farewell(user_text):
        return replies["farewell"]
    if any(p in cleaned for p in ("good morning", "gm", "सुप्रभात", "శుభోదయం")):
        return replies["morning"]
    if "good afternoon" in cleaned:
        return replies["afternoon"]
    if "good evening" in cleaned:
        return replies["evening"]
    if any(p in cleaned for p in ("how are you", "how are u", "how r u", "कैसे हैं", "ఎలా ఉన్నారు")):
        return replies["how_are_you"]
    if cleaned in ("thank you", "thanks", "thanks a lot", "thank you so much", "thx", "tq", "tysm", "धन्यवाद", "शुक्रिया", "ధన్యవాదాలు", "ధన్యవాదములు"):
        return replies["thanks"]
    if cleaned in ("hi", "hello", "hey", "namaste", "नमस्ते", "నమస్కారం"):
        return replies["greeting"]
    if cleaned in ("ok", "okay", "alright", "fine") and not asked_a_question(last_bot_reply):
        return replies["ack"]
    return ""


def is_farewell(user_text: str) -> bool:
    """True when the caller is ending the call (e.g. 'bye', 'goodbye', 'ok bye')."""
    cleaned = _clean_short_phrase(user_text)
    if not cleaned:
        return False
    return any(
        cleaned == phrase
        or cleaned.startswith(phrase + " ")
        or cleaned.endswith(" " + phrase)
        for phrase in _FAREWELL_PHRASES
    )


def should_skip_filler(user_text: str) -> bool:
    """True for brief farewells, thanks, or greetings where saying 'One moment.' sounds unnatural."""
    cleaned = _clean_short_phrase(user_text)
    if not cleaned:
        return False
    return any(
        cleaned == phrase
        or cleaned.startswith(phrase + " ")
        or cleaned.endswith(" " + phrase)
        for phrase in _SKIP_FILLER_PHRASES
    )


# The line said last for each list, so the same wording isn't used twice in a row.
_last_said: dict[str, str] = {}


def _pick(options: list[str]) -> str:
    key = options[0]
    choices = [option for option in options if option != _last_said.get(key)] or options
    chosen = random.choice(choices)
    _last_said[key] = chosen
    return chosen


def line_for_tool(tool_name: str, language: str, arguments: dict | None = None) -> str:
    """The line to say before this tool, or "" if it needs none."""
    kind = TOOL_KINDS.get(tool_name)
    if kind is None:
        return ""
    options = LINES.get(language, LINES["en-IN"])[kind]
    name = doctor_name((arguments or {}).get("doctor_id"))
    if not name:
        options = [option for option in options if "{doctor}" not in option]
    return _pick(options).format(doctor=name)


# What the bot's confirmation question was about, in the languages it speaks. The first match wins.
ACTION_WORDS = (
    ("cancel", ("cancel", "रद्द", "कैंसल", "రద్దు", "క్యాన్సిల్")),
    ("reschedule", ("move", "reschedul", "change", "बदल", "మార్చ", "రీషెడ్యూల్")),
    ("book", ("book", "बुक", "బుక్")),
)
# Words around a phone number that are not a name ("my number is ...").
NOT_A_NAME = {
    "my", "number", "phone", "mobile", "is", "it", "its", "it's", "and", "name", "the", "this", "that",
    "double", "triple", "yes", "no", "ok", "okay", "sir", "madam", "hello", "hi",
}


def _said_a_name(text: str) -> bool:
    """True when the text has a word that is neither a digit nor one of NOT_A_NAME.
    "కీసరి రాజశేఖర్, nine three nine ..." -> True; "nine three nine ..." -> False."""
    words = re.findall(r"[^\s,.;:!?\"()\-]+", (text or "").lower())
    return any(not spoken_digits(word) and word not in NOT_A_NAME for word in words)


def expected_tool_kind(user_text: str, last_bot_reply: str, caller_text_before: str = "") -> str:
    """The kind of tool a "yes" leads to for sure, or "" if the model may answer without one.

    - "Shall I book / cancel / move it?" + yes: the booking tool runs (the tools refuse without it).
    - The phone number read back + yes, when the caller had already said their name: the patient
      lookup runs. Without the name the bot only asks for it, so nothing is said.
    caller_text_before: what the caller said just before the bot's last reply.
    """
    if not is_yes(user_text) or not asked_a_question(last_bot_reply):
        return ""
    if len(spoken_digits(last_bot_reply)) == 10:
        return "patient" if _said_a_name(caller_text_before) else ""
    if not asked_to_confirm(last_bot_reply):
        return ""
    lowered = last_bot_reply.lower()
    for kind, words in ACTION_WORDS:
        if any(word in lowered for word in words):
            return kind
    return ""


def filler_for_business(business_type: str | None, kind: str, language: str = "en-IN") -> str:
    """Localized filler line from the business template (en-IN, hi-IN, te-IN)."""
    from backend.services.template_service import get_template

    tpl = get_template(business_type)
    fillers = tpl.get("fillers") or {}
    lang_map = fillers.get(language) or fillers.get("en-IN") or {}
    mapped_kind = {
        "patient": "lookup",
        "availability": "availability",
        "book": "book",
        "reschedule": "reschedule",
        "cancel": "cancel",
    }.get(kind, "lookup")
    return lang_map.get(mapped_kind) or ""


def early_line(user_text: str, language: str, last_bot_reply: str, caller_text_before: str = "") -> str:
    """The tool line to say at once, before the model has even answered, or "".

    The model needs 1 to 5 s to decide on the tool; when the tool is certain, the caller
    need not wait in silence for that."""
    kind = expected_tool_kind(user_text, last_bot_reply, caller_text_before)
    if not kind:
        return ""
    from backend.services.tenant_context import current_call_context

    ctx = current_call_context.get()
    if ctx is not None and ctx.business_type not in ("", "hospital", "clinic"):
        return filler_for_business(ctx.business_type, kind, language)
    options = [option for option in LINES.get(language, LINES["en-IN"])[kind] if "{doctor}" not in option]
    return _pick(options)


class TurnSpeaker:
    """Says at most one filler line in a turn."""

    def __init__(self, send):
        self._send = send  # function that passes the line on to text to speech
        self.said = ""

    def say(self, text: str):
        if text and not self.said:
            self.said = text
            self._send(text)


# The speaker of the current turn. A ContextVar works like a variable that is
# private to one turn, even when several callers talk at the same time.
_current_speaker: ContextVar[TurnSpeaker | None] = ContextVar("current_speaker", default=None)


def start_turn(send):
    """Start a speaker for this turn. Returns (speaker, token for end_turn)."""
    speaker = TurnSpeaker(send)
    return speaker, _current_speaker.set(speaker)


def end_turn(token):
    _current_speaker.reset(token)


def say_for_tool(tool_name: str, language: str, arguments: dict | None = None):
    """Say the filler line for this tool, if this turn has a speaker and has not spoken yet."""
    speaker = _current_speaker.get()
    if speaker is not None and not speaker.said:
        speaker.say(line_for_tool(tool_name, language, arguments))
