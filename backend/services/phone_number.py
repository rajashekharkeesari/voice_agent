"""Turn a phone number as it was heard into digits.

Speech-to-text and the model may write a spoken number as words
("nine three nine two ..."), with spaces or dashes ("93925 23393"), in another
script ("९३९२५२३३९३"), or with the country code ("+91 93925 23393").
normalize_phone() turns all of these into "9392523393".
"""

import re
import unicodedata

PHONE_DIGITS = 10  # Indian mobile numbers, without +91 or a leading 0

# Spoken digits. English, Hindi and Telugu (in their own script and in English letters).
DIGIT_WORDS = {
    "zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    # Hindi (native + English digits written in Devanagari)
    "शून्य": "0", "जीरो": "0", "ज़ीरो": "0", "ओ": "0", "एक": "1", "दो": "2", "तीन": "3", "चार": "4",
    "पांच": "5", "पाँच": "5", "छह": "6", "छः": "6", "छे": "6", "सात": "7", "आठ": "8", "नौ": "9",
    "वन": "1", "टू": "2", "थ्री": "3", "फोर": "4", "फ़ोर": "4", "फाइव": "5", "फ़ाइव": "5",
    "सिक्स": "6", "सेवन": "7", "एट": "8", "नाइन": "9",
    "shunya": "0", "ek": "1", "do": "2", "teen": "3", "char": "4", "paanch": "5", "panch": "5",
    "chhe": "6", "che": "6", "saat": "7", "aath": "8", "nau": "9",
    # Telugu (native + English digits written in Telugu script)
    "సున్నా": "0", "సున్న": "0", "జీరో": "0", "ఓ": "0", "ఒకటి": "1", "ఒక": "1", "రెండు": "2", "మూడు": "3",
    "నాలుగు": "4", "ఐదు": "5", "అయిదు": "5", "ఆరు": "6", "ఏడు": "7", "ఎనిమిది": "8", "తొమ్మిది": "9",
    "వన్": "1", "టూ": "2", "త్రీ": "3", "త్రి": "3", "ఫోర్": "4", "ఫైవ్": "5", "సిక్స్": "6",
    "సెవెన్": "7", "ఎయిట్": "8", "నైన్": "9",
    "sunna": "0", "okati": "1", "rendu": "2", "moodu": "3", "mudu": "3", "nalugu": "4",
    "aidu": "5", "aaru": "6", "edu": "7", "enimidi": "8", "tommidi": "9",
}

# "double nine" = 99, "triple zero" = 000
REPEAT_WORDS = {"double": 2, "triple": 3, "डबल": 2, "ट्रिपल": 3, "డబుల్": 2, "డబల్": 2, "ట్రిపుల్": 3}


def _word_to_digits(word: str) -> str:
    """Digits in one word: "nine" -> "9", "93925" -> "93925", "९३" -> "93"."""
    if word in DIGIT_WORDS:
        return DIGIT_WORDS[word]
    # Digits of any script: unicodedata knows "९" (Devanagari) and "౯" (Telugu) are 9.
    return "".join(str(unicodedata.digit(char)) for char in word if unicodedata.digit(char, None) is not None)


def _all_digits(text) -> str:
    """Every digit in a text, with "double three" as "33" and "triple zero" as "000"."""
    # Split on spaces and punctuation (\w would also split Hindi/Telugu words at their vowel signs).
    words = re.findall(r"[^\s,.;:+\-()/]+", str(text or "").lower())
    digits, repeat = "", 1
    for word in words:
        if word in REPEAT_WORDS:
            repeat = REPEAT_WORDS[word]
            continue
        found = _word_to_digits(word)
        if found:
            # "double nine" repeats the next digit, not a whole group like "93"
            digits += found[0] * repeat + found[1:]
        repeat = 1
    return digits


def normalize_phone(text) -> str:
    """The digits of a phone number, without +91 or a leading 0.

    "nine three nine two five two three three nine three" -> "9392523393"
    "+91 93925-23393" -> "9392523393"
    Returns "" if there are no digits.
    """
    digits = _all_digits(text)

    # Country code or trunk prefix: "+91 9392523393", "09392523393"
    if len(digits) == PHONE_DIGITS + 2 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == PHONE_DIGITS + 1 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def spoken_digits(text) -> str:
    """Every digit in a text, in order, whether written as digits or as words.

    "That is 9 3 9 2 5 2 3 3 9 3, right?" -> "9392523393"
    Unlike normalize_phone it does not cut a country code, so it can be used to
    check that a number was read back.
    """
    return _all_digits(text)


def is_valid_phone(digits: str) -> bool:
    return len(digits) == PHONE_DIGITS
