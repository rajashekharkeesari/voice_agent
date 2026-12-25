"""Compare a spoken name with the name on file, even in different scripts.

A caller may say their name in Telugu ("కేసరి రాజశేఖర్") while it was saved in
Devanagari ("केसरी राजा शेखर") or English letters ("Keesari Rajasekhar").
Both names are turned into a "skeleton": the consonants only, written in
English letters. Vowels are dropped, because they are spelled differently in
every script ("Rajasekhar" / "Rajashekar" / "राजशेखर"). Then the skeletons
are compared.

How other Indian scripts are read: Unicode stores Telugu, Tamil, Kannada,
Malayalam, Bengali, Gujarati and Gurmukhi in the same order as Devanagari, each
block 128 characters further on. So a Telugu letter minus its block start plus
the Devanagari start is the matching Devanagari letter.
"""

import unicodedata
from difflib import SequenceMatcher

DEVANAGARI_START = 0x0900
OTHER_INDIC_START, OTHER_INDIC_END = 0x0980, 0x0D7F  # Bengali ... Malayalam

# Devanagari consonants -> English letters. Vowels and vowel signs are left out on purpose.
CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "c", "छ": "ch", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h", "ळ": "l", "ऱ": "r",
    "ं": "n", "ँ": "n",  # nasal marks sound like "n"
}

# Letters that sound alike, so different spellings match ("Rajashekar" = "Rajasekhar").
SIMILAR_SOUNDS = str.maketrans({"w": "v", "z": "j", "q": "k", "x": "k"})


def _to_devanagari(char: str) -> str:
    code = ord(char)
    if OTHER_INDIC_START <= code <= OTHER_INDIC_END:
        return chr(code - (code & ~0x7F) + DEVANAGARI_START)
    return char


def skeleton(name: str) -> str:
    """The consonants of a name in English letters, e.g. "Raj Kumar" -> "rjkmr"."""
    letters = []
    for char in unicodedata.normalize("NFC", name or "").lower():
        char = _to_devanagari(char)
        if char in CONSONANTS:
            letters.append(CONSONANTS[char])
        elif "a" <= char <= "z":
            letters.append(char)
    text = "".join(letters).translate(SIMILAR_SOUNDS)
    # Drop vowels and "h" (kh/sh/th are spelled with or without it), then repeated letters.
    text = "".join(c for c in text if c not in "aeiouh")
    return "".join(c for i, c in enumerate(text) if i == 0 or c != text[i - 1])


def names_match(spoken: str, on_file: str) -> bool:
    """True when the spoken name is the name on file, or a clear part of it."""
    spoken_skeleton, file_skeleton = skeleton(spoken), skeleton(on_file)
    if len(spoken_skeleton) < 2 or len(file_skeleton) < 2:
        return False
    if spoken_skeleton in file_skeleton or file_skeleton in spoken_skeleton:
        return True  # e.g. only the first name was said
    return SequenceMatcher(None, spoken_skeleton, file_skeleton).ratio() >= 0.8
