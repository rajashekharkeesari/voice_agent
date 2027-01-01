"""Makes sure the caller said "yes" before the bot acts on a phone number or an appointment.

The prompt tells the model to read a phone number back and to ask "Shall I book
it?" first. A model does not always do it (it once booked and cancelled on the
first mention). So the tools check it too: until the caller has confirmed,
the tool does nothing and tells the model to ask.

  - Phone tools (identify_patient, find_patient_by_phone, register_patient) run
    only for a number that the bot has read back and the caller has confirmed.
    A confirmed number is remembered for the rest of the call.
  - Appointment tools (book, reschedule, cancel) run only when the bot's last
    message was a question and the caller's answer is "yes".
"""

import re
from difflib import SequenceMatcher

from backend.agents.directory import doctor_names
from backend.nodes.call_details import so_far
from backend.services.name_match import skeleton
from backend.services.phone_number import is_valid_phone, normalize_phone
from backend.services.tool_registry import action_tools, phone_tools

PHONE_TOOLS = phone_tools()
ACTION_TOOLS = action_tools()

# English, Hindi and Telugu, written the way speech-to-text writes them.
# Only words that mean "yes" by themselves. Words that also appear in ordinary
# requests ("please", "right", "कर") are left out: "can you please book..." is not a yes.
YES_WORDS = {
    "yes", "yeah", "yep", "yup", "ya", "ok", "okay", "sure", "correct", "confirm", "confirmed",
    "alright", "absolutely", "definitely",
    "haan", "han", "ji", "हाँ", "हां", "जी", "ठीक", "सही", "बिल्कुल", "अवश्य",
    "avunu", "అవును", "ఔను", "సరే", "సరేనండి", "అలాగే", "కరెక్ట్", "కరెక్టే", "కన్ఫర్మ్",
    # Telugu "do it" ("book చేయండి"). Booking, moving and cancelling also need the bot to have asked
    # to confirm, so "cancel చేయండి" after "Which appointment?" is still only a request.
    # A caller said "చేయండి" four times to "Shall I book it?" and nothing was booked.
    "చేయండి", "చెయ్యండి", "చేయి", "చెయ్యి", "చేసేయండి", "చేసెయ్యండి", "కానివ్వండి", "cheyandi", "cheyyandi",
}
# Speech-to-text often writes "yeah" or "okay" in Telugu/Hindi letters. These count only
# when they are nearly the whole answer (up to 3 words), so a longer sentence is not a yes.
YES_SOUNDS = {"యా", "యాహ్", "యెస్", "ఎస్", "యప్", "ఓకే", "या", "याह", "यस", "येस", "ओके"}
# Same rule for English words that also appear in other sentences ("my right knee"). A caller
# said "Right." twice to a read-back phone number and the bot kept reading it back.
YES_SOUNDS |= {"right", "exactly", "perfect", "రైట్", "राइट"}
YES_PHRASES = (
    "go ahead", "do it", "book it", "book that", "cancel it", "cancel that", "move it", "change it",
    "reschedule it", "confirm it", "that's right", "that is right", "sounds good",
    "you can", "please do", "do that",
)

# What the bot's last question must contain, in English, to count as asking for a confirmation.
# "Cancel it." after "Which appointment?" is a request, not a yes; after "Shall I cancel it?" it is.
# A reply in Hindi or Telugu is accepted as it is (the words are not checked).
CONFIRM_QUESTION_WORDS = (
    "shall i", "should i", "do you want me to", "would you like me to", "confirm", "go ahead", "proceed",
    "is that right", "is that correct",
)
NO_WORDS = {
    "no", "nope", "nah", "not", "don't", "dont", "wrong", "incorrect", "stop", "wait",
    "नहीं", "नही", "गलत", "रुकिए", "కాదు", "వద్దు", "లేదు", "నో", "తప్పు",
}

# Said to the model when a tool is not run.
# {count} = how many digits the number has. Nothing is searched with a wrong-length number.
PHONE_WRONG_LENGTH = (
    "That phone number has {count} digits, not 10, so nothing was searched. Tell the caller how many "
    "digits you heard and ask for the full 10-digit number again. Do not read it back."
)

# Sentences that say an appointment is done, in English, Hindi and Telugu.
# Wording that can only mean "I did it": blocked on any turn where no appointment tool ran.
_DONE = r"(booked|cancell?ed|rescheduled|confirmed|scheduled|moved)"
CLAIM_DONE = re.compile(
    rf"\b(has|have|had) been {_DONE}\b|\bI(?:'ve| have) {_DONE}\b|\bis now {_DONE}\b|\ball set\b"
    r"|बुक हो गई|बुक हो गया|बुक कर दी|बुक कर दिया|रद्द हो गई|रद्द हो गया|रद्द कर दी|रद्द कर दिया|बदल दी|कन्फर्म हो|कंफर्म हो"
    r"|బుక్ అయింది|బుక్ అయ్యింది|బుక్ చేశాను|బుక్ చేసాను|బుక్ చేయబడింది|బుక్ చేయడం జరిగింది|రద్దు అయింది|రద్దు చేశాను|రద్దు చేసాను|రద్దు చేయబడ్డాయి|రద్దు చేయబడింది|రద్దు చేయడం జరిగింది|క్యాన్సిల్ అయింది|క్యాన్సిల్ అయ్యాయి|క్యాన్సిల్ చేయబడ్డాయి|మార్చాను|మార్చడం జరిగింది|కన్ఫర్మ్ అయింది|నిర్ధారించాను",
    re.IGNORECASE,
)
# Looser wording ("Your appointment is confirmed"). It can also appear when listing an existing
# appointment, so it is only blocked on a turn where the caller has just said yes.
CLAIM_LOOSE = re.compile(r"\b(booked|cancell?ed|rescheduled|confirmed)\b", re.IGNORECASE)

NOT_DONE_REPLIES = {
    "en-IN": "Sorry, I haven't completed that yet. Shall I go ahead?",
    "hi-IN": "माफ़ कीजिए, यह अभी पूरा नहीं हुआ है। क्या मैं आगे बढ़ूँ?",
    "te-IN": "క్షమించండి, ఇది ఇంకా పూర్తి కాలేదు. ముందుకు వెళ్లమంటారా?",
}


def says_it_is_done(sentence: str) -> bool:
    """Plain wording: "has been cancelled", "I've booked it", "बुक हो गई"."""
    return bool(CLAIM_DONE.search(sentence or ""))


# Said when a booking, move or cancellation really went through but the model wrote no text after it
# (it sometimes sends an empty last message, and the caller would hear "Could you repeat that?").
ACTION_DONE_REPLIES = {
    "book_appointment": {
        "en-IN": "Your appointment is booked. Is there anything else?",
        "hi-IN": "आपकी अपॉइंटमेंट बुक हो गई है। क्या और कुछ?",
        "te-IN": "మీ అపాయింట్‌మెంట్ బుక్ అయింది. ఇంకేమైనా?",
    },
    "reschedule_appointment": {
        "en-IN": "Your appointment is moved. Is there anything else?",
        "hi-IN": "आपकी अपॉइंटमेंट बदल दी गई है। क्या और कुछ?",
        "te-IN": "మీ అపాయింట్‌మెంట్ మార్చబడింది. ఇంకేమైనా?",
    },
    "cancel_appointment": {
        "en-IN": "Your appointment is cancelled. Is there anything else?",
        "hi-IN": "आपकी अपॉइंटमेंट रद्द हो गई है। क्या और कुछ?",
        "te-IN": "మీ అపాయింట్‌మెంట్ రద్దు అయింది. ఇంకేమైనా?",
    },
}
ACTION_FAILED_REPLIES = {
    "en-IN": "Sorry, I couldn't do that. Shall I try another time?",
    "hi-IN": "माफ़ कीजिए, यह नहीं हो पाया। क्या हम दूसरा समय देखें?",
    "te-IN": "క్షమించండి, అది కుదరలేదు. మరో సమయం చూద్దామా?",
}


def action_reply(tool_name: str, succeeded: bool, language: str) -> str:
    """What to say after an appointment/booking tool when the model said nothing."""
    if not succeeded:
        return ACTION_FAILED_REPLIES.get(language, ACTION_FAILED_REPLIES["en-IN"])
    alias = {
        "create_booking": "book_appointment",
        "reschedule_booking": "reschedule_appointment",
        "cancel_booking": "cancel_appointment",
        "cancel_all_bookings": "cancel_appointment",
        "cancel_all_appointments": "cancel_appointment",
    }.get(tool_name, tool_name)
    lines = ACTION_DONE_REPLIES.get(alias, ACTION_DONE_REPLIES["book_appointment"])
    return lines.get(language, lines["en-IN"])


# Added after the caller's message for one more try, when the model skipped the tool on a "yes".
CONFIRMED_NOTE = (
    "[System note, not said by the caller: the caller has just confirmed. Call the matching tool now "
    "(book_appointment, reschedule_appointment or cancel_appointment): slot_id from \"free times just offered\", "
    "appointment_id from \"upcoming appointments\" (the one you just asked about). "
    "Say it is done only after the tool has succeeded.]"
)


# Added for one more try when the model said a booking, move or cancellation was done, but no tool ran.
NOT_DONE_NOTE = (
    "[System note, not said by the caller: you said it is done, but no booking, moving or cancelling tool "
    "ran, so nothing was done and that was not said to the caller. If the caller has agreed, call the "
    "matching tool now. If not, ask them to confirm. Never say it is done unless the tool returned success.]"
)


def looks_like_done_claim(sentence: str) -> bool:
    """Plain or loose wording: also "Your appointment is confirmed"."""
    return says_it_is_done(sentence) or bool(CLAIM_LOOSE.search(sentence or ""))


def not_done_reply(language: str) -> str:
    """What the bot says instead of a false "done". It ends with a question, so the next yes counts."""
    return NOT_DONE_REPLIES.get(language, NOT_DONE_REPLIES["en-IN"])


DOCTOR_NAME_USED = (
    "That is a doctor's name, not the caller's, so nothing was searched. Ask the caller for their own "
    "full name and use that."
)


def _plain(name) -> str:
    """A name without title and punctuation: "Doctor Ananya Sharma" -> "ananya sharma"."""
    words = re.findall(r"\w+", str(name or "").lower())
    return " ".join(word for word in words if word not in ("dr", "doctor"))


NAME_NOT_SAID = (
    "The caller has not told you their name in this call, so nothing was searched. Ask for their full "
    "name and use exactly what they say."
)
# Words of a question about registering, in the languages the bot speaks.
REGISTER_WORDS = (
    "register", "registration", "create one", "create a", "create your",
    "new profile", "new contact", "new lead", "new client", "new patient",
    "add you", "add your", "sign up", "set up",
    "रजिस्टर", "पंजीकरण", "बनाऊं", "बना दूं",
    "రిజిస్టర్", "నమోదు", "సృష్టించ",
)
REGISTER_NOT_AGREED = (
    "The caller has not agreed to register, so nothing was done. Tell them that no record was "
    "found with this number and ask if they would like to create a new profile. Call the "
    "registration tool only after they say yes."
)
# Words of a question about the caller's age.
AGE_WORDS = ("age", "old are you", "उम्र", "आयु", "వయస్సు", "వయసు")
AGE_NOT_SAID = (
    "The caller has not told you their age, so nothing was done. Ask for their age and use "
    "exactly what they say."
)
ALREADY_REGISTERED = (
    "The caller is already identified or registered in this call (patient_id is in the record), "
    "so nothing was done. Do not register them again; continue with what they asked."
)
PHONE_NOT_SAID = (
    "The caller never said this phone number, so nothing was searched. Use exactly the digits the "
    "caller said, read them back as single digits and ask 'Is that right?'."
)
# "I've registered you" when nobody was registered (a model said it without calling register_patient).
# Not "not registered" / "aren't registered", and not a question ("Are you registered?").
CLAIM_REGISTERED = re.compile(
    r"(?<!not )(?<!n't )\bregistered\b|\bthank(?:s| you) for registering\b|\bregistration (?:is )?(?:done|complete|successful)\b|रजिस्टर कर दिया|रजिस्टर हो गए|रजिस्टर हो गया|నమోదు చేశాను|నమోదు అయింది|రిజిస్టర్ చేశాను",
    re.IGNORECASE,
)
NOT_IDENTIFIED = (
    "The caller is not identified yet (there is no patient_id in the record), so nothing was done. "
    "Ask for their phone number and full name and identify them first."
)
ACTION_NEEDS_CONFIRMATION = (
    "You have not asked the caller to confirm this action yet, so nothing was done. "
    "Read back the doctor, date, and time and ask 'Shall I confirm it?' first."
)
NOT_THEIR_PATIENT_ID = (
    "That is not the patient_id of the identified caller, so nothing was done. Use the patient_id from the record."
)
NOT_THEIR_APPOINTMENT = (
    "That is not one of this caller's upcoming appointments, so nothing was done. Use an appointment_id "
    "from the patient's upcoming appointments in the record."
)


def name_was_said(name, caller_texts) -> bool:
    """True when the caller said this name (in any script) at some point in this call.

    Compared word by word by sound (name_match.skeleton), so "Kesari Rajasekhar" matches the
    Telugu "కేసరి రాజశేఖర్" and "Rajashekar". One word is enough: a first name alone is fine.
    """
    wanted = {skeleton(word) for word in _tokens(str(name or ""))}
    wanted.discard("")
    if not wanted:
        return True  # nothing to compare: the tool itself says what is wrong
    said = {skeleton(word) for text in caller_texts for word in _tokens(text or "")}
    said.discard("")
    return any(
        token == word or SequenceMatcher(None, token, word).ratio() >= 0.8
        for token in wanted
        for word in said
    )


def is_doctor_name(name) -> bool:
    """True when name is the name of one of the hospital's doctors (with or without "Dr.")."""
    plain = _plain(name)
    return bool(plain) and plain in {_plain(doctor) for doctor in doctor_names()}


def _tokens(text: str) -> list[str]:
    return [word.strip(".,!?।॥;:\"'()").lower() for word in (text or "").split() if word.strip(".,!?।॥;:\"'()")]


def is_yes(text: str) -> bool:
    """True when the caller said yes ("Yeah.", "Yes, please book it", "हाँ जी", "అవును")
    and did not also say no."""
    lowered = (text or "").lower()
    words = set(_tokens(lowered))
    if words & NO_WORDS:
        return False
    tokens = _tokens(lowered)
    if len(tokens) <= 3 and set(tokens) & YES_SOUNDS:
        return True
    return bool(words & YES_WORDS) or any(phrase in lowered for phrase in YES_PHRASES)


def asked_a_question(text: str) -> bool:
    """True when the bot's last message asked something. The question mark need not
    be last: "Is that right? (9 3 9 2 ...)" is a question too."""
    return "?" in (text or "") or "？" in (text or "")


def asked_to_confirm(text: str) -> bool:
    """True when the bot's last message asked the caller to confirm something."""
    if not asked_a_question(text):
        return False
    letters = [char for char in text if char.isalpha()]
    if letters and sum(char.isascii() for char in letters) / len(letters) < 0.5:
        return True  # Hindi, Telugu...: the words are not checked
    lowered = text.lower()
    return any(words in lowered for words in CONFIRM_QUESTION_WORDS)


def last_bot_text(state) -> str:
    """The bot's previous reply in this call ("" at the start)."""
    for item in reversed(state.messages_list):
        if item["role"] == "assistant":
            return item["content"]
    return ""


class Confirmations:
    """The confirmation checks for one turn: what the caller just said and what the bot asked before."""

    def __init__(
        self,
        thread_id: str,
        caller_text: str,
        last_bot_reply: str,
        record=None,
        caller_texts=None,
        history=None,
        confirm_override: str = "none",
    ):
        """record: the record of the call (patient, upcoming appointments...), to check that an
        action belongs to the identified caller. caller_texts: everything the caller said in
        this call, to check that a name was really said. history: the messages of the call so far
        ({"role", "content"}), to check that the caller agreed to register. Without them those
        checks are skipped."""
        self.thread_id = thread_id
        self._history = history
        self._caller_text = caller_text
        self._last_bot_reply = last_bot_reply
        self._record = record
        self._caller_texts = caller_texts
        self.action_executed = False  # set when a book, move or cancel tool has really run this turn
        self.last_action = None  # (tool name, it worked) of that tool
        if confirm_override == "confirm":
            self.said_yes = True
        elif confirm_override == "reject":
            self.said_yes = False
        else:
            self.said_yes = is_yes(caller_text)
        self.was_asked = asked_to_confirm(last_bot_reply)  # the bot asked "Shall I book it?"
        # said_yes and was_asked never decide whether a tool may run: the model judges the
        # caller's answer. They only pick the early filler line, the "call the tool now" nudge,
        # and when a "booked" claim without a tool is held back.

    def holds_claim(self, sentence: str) -> bool:
        """True when this sentence says an appointment is done but nothing was done.

        The model once said "Your appointment is confirmed" and "has been cancelled"
        without calling the tool. Plain wording is held on any turn without a
        booking, moving or cancelling tool. Looser wording is held only on the turn
        where the caller just said yes, when that action is due.
        """
        if CLAIM_REGISTERED.search(sentence or "") and "?" not in sentence and not self._has_patient():
            return True  # "I've registered you" with no patient in the record
        if self.action_executed:
            # Done only when the tool said so. After success=false, "has been booked" is held; the
            # looser words stay allowed, as they appear in "it could not be booked".
            worked = bool(self.last_action and self.last_action[1])
            return not worked and says_it_is_done(sentence)
        if says_it_is_done(sentence):
            return True
        if not looks_like_done_claim(sentence):
            return False
        # "Your appointment is booked" is fine when the record shows it (it was booked in this call,
        # or that doctor is among the caller's appointments). Otherwise it is a made-up claim:
        # a model once said it right after "Twelve.", and again after "Yes.", and nothing was booked.
        # Right after a question like "Shall I cancel it?" nothing can be done yet unless a tool ran
        # on this turn, whatever the caller answered: a model once said "Your second appointment is
        # cancelled" after "You can.", and the earlier cancellation in the record made it look true.
        return self.was_asked or not self._claim_is_backed(sentence)

    def _claim_is_backed(self, sentence: str) -> bool:
        """True when the record shows what the sentence says is done (or when it cannot be checked)."""
        if self._record is None:
            return True
        record = {**self._record, **so_far()}
        if record.get("booking_status"):
            return True
        upcoming = _plain(record.get("upcoming_appointments"))
        said = _plain(sentence)
        return any(_plain(doctor) in said and _plain(doctor) in upcoming for doctor in doctor_names())

    def check(self, tool_name: str, arguments: dict) -> str | None:
        """None if the tool may run, otherwise what to tell the model."""
        if tool_name in ("identify_patient", "register_patient", "identify_contact", "register_contact"):
            name = arguments.get("name")
            if is_doctor_name(name):
                return DOCTOR_NAME_USED  # the model took the doctor named in the first sentence for the caller
            if name and self._caller_texts is not None and not name_was_said(name, self._caller_texts):
                return NAME_NOT_SAID  # the model made the name up
        if tool_name in PHONE_TOOLS:
            problem = self._check_phone(arguments.get("phone_number"))
            if problem:
                return problem
            if tool_name in ("register_patient", "register_contact"):
                return self._check_register(require_age=(tool_name == "register_patient"))
            return None
        if tool_name == "send_whatsapp_message":
            digits = normalize_phone(arguments.get("phone_number") or "")
            if not is_valid_phone(digits):
                return PHONE_WRONG_LENGTH.format(count=len(digits))
            return None
        if tool_name in ACTION_TOOLS:
            # Check ownership first, then require that the bot asked to confirm before mutating
            # (so a bare slot pick like "09:40." after "Which time would you prefer?" never books).
            # Once the bot asks to confirm, the model still judges the caller's consent wording.
            problem = self._check_owner(tool_name, arguments)
            if problem:
                return problem
            if not self.was_asked:
                return ACTION_NEEDS_CONFIRMATION
            return None
        return None

    def _has_patient(self) -> bool:
        """True when the record has a patient (found or registered), or when it cannot be checked."""
        if self._record is None:
            return True
        return bool({**self._record, **so_far()}.get("patient_id"))

    def _check_register(self, *, require_age: bool = True) -> str | None:
        """A new patient is made only once, after the bot asked about registering, with the age
        the caller said. Non-medical contacts (register_contact) do not require age."""
        record = {**(self._record or {}), **so_far()}
        if record.get("patient_id"):
            return ALREADY_REGISTERED
        if not self._answered(REGISTER_WORDS):
            return REGISTER_NOT_AGREED
        if require_age and not self._answered(AGE_WORDS):
            return AGE_NOT_SAID
        return None

    def _answered(self, question_words) -> bool:
        """True when the bot asked a question with one of these words and the caller answered it."""
        if self._history is None:
            return True  # no history given: not checked
        messages = [*self._history, {"role": "user", "content": self._caller_text}]
        return any(
            asked["role"] == "assistant"
            and answer["role"] == "user"
            and asked_a_question(asked["content"])
            and any(word in asked["content"].lower() for word in question_words)
            and answer["content"].strip()
            for asked, answer in zip(messages, messages[1:])
        )

    def _check_owner(self, tool_name: str, arguments: dict) -> str | None:
        """An appointment may only be booked, moved or cancelled for the identified caller.

        The model once said "I see you have an upcoming appointment" without looking anyone
        up, and tried to cancel appointment numbers it had invented. Anyone's appointment
        could be cancelled that way, so the ids must be the caller's own.
        """
        if self._record is None:
            return None
        record = {**self._record, **so_far()}  # what the state says plus what this turn has learned
        patient_id = record.get("patient_id")
        if not patient_id:
            return NOT_IDENTIFIED
        if tool_name == "book_appointment":
            return None if str(arguments.get("patient_id")) == str(patient_id) else NOT_THEIR_PATIENT_ID
        own = {int(number) for number in re.findall(r"appointment_id (\d+)", record.get("upcoming_appointments") or "")}
        try:
            wanted = int(arguments.get("appointment_id"))
        except (TypeError, ValueError):
            return NOT_THEIR_APPOINTMENT
        return None if wanted in own else NOT_THEIR_APPOINTMENT

    def _check_phone(self, phone_number) -> str | None:
        digits = normalize_phone(phone_number)
        if not is_valid_phone(digits):
            return PHONE_WRONG_LENGTH.format(count=len(digits))
        if self._caller_texts is not None and digits not in {normalize_phone(text) for text in self._caller_texts}:
            return PHONE_NOT_SAID  # a model once read back and searched digits the caller never said
        # Whether the caller confirmed the read-back number is the model's decision.
        return None
