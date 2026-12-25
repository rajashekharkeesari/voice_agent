"""Rules for call details that the code works out itself, so the model needn't call a tool for them.

Before, the model called update_call_state on about 1 answer in 6 to write the
call type, the reason for the call and the stage. Each of those calls cost one
more model request (about 1 second and 2,000 input tokens). Now the code does it:

  - reason_for_call: the caller's first real request, in their own words
    ("I am feeling severe pain in my tooth."), see reason_from(),
  - call type and stage: routing saves them when a request starts (see
    conditional_node.py), the tools save "done" when the booking, move or
    cancellation went through (auto_save.py), and ends_flow() closes a request
    the caller drops ("never mind").
The language is a field of the graph state already.
"""

import re

from backend.nodes.confirmation import is_yes
from backend.services.phone_number import normalize_phone

MIN_REASON_WORDS = 3  # "Hello" and a bare name are not a reason
MAX_REASON_CHARS = 200

# The caller drops the request. English, Hindi and Telugu, as speech-to-text writes them.
# Only clear phrases: a plain "no" answers a question ("Shall I book it?") and changes nothing.
END_PHRASES = (
    "never mind", "nevermind", "forget it", "forget about it", "leave it", "that's all", "that is all",
    "no thanks", "no thank you", "not now", "i don't want to", "i do not want to",
    "रहने दो", "रहने दीजिए", "छोड़ दो", "छोड़ दीजिए", "कोई बात नहीं", "बस इतना ही",
    "వద్దులెండి", "వదిలేయండి", "ఇంతే చాలు", "అవసరం లేదు",
)


def ends_flow(text: str) -> bool:
    """True when the caller drops the request ("never mind", "that's all")."""
    lowered = (text or "").lower()
    return any(phrase in lowered for phrase in END_PHRASES)


def reason_from(text: str) -> str:
    """The sentence to keep as the reason for the call, or "" if it is not one."""
    text = (text or "").strip()
    if len(text.split()) < MIN_REASON_WORDS:
        return ""  # a greeting, "yes", a name
    if len(normalize_phone(text)) >= 6 or re.search(r"\d{4,}", text):
        return ""  # a phone number
    if is_yes(text) or ends_flow(text):
        return ""
    return text[:MAX_REASON_CHARS]
