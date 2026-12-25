"""Write a name from an Indian script in English letters.

"కేసరి రాజశేఖర్" -> "Kesari Rajashekhar", "केसरी राजा शेखर" -> "Kesari Raja Shekhar".
Names are saved and searched in English letters, whatever language the caller
spoke, so one patient has one spelling in the database.

How it works: every Indian script is first mapped onto Devanagari (see
name_match._to_devanagari). Then each letter is replaced by its sound:
  - a consonant carries an "a" ("क" = "ka") unless a vowel sign follows
    ("कि" = "ki") or a virama removes it ("क्" = "k"),
  - Hindi drops the "a" at the end of a word ("राम" is "Ram", not "Rama");
    Telugu keeps it ("రామ" is "Rama").
It is a simple, readable spelling, not a perfect one ("Yashavant", not "Yashwant").
Names that are already in English letters are returned unchanged.
"""

import unicodedata

from backend.services.name_match import _to_devanagari

DEVANAGARI_START, DEVANAGARI_END = 0x0900, 0x097F
INDIC_START, INDIC_END = 0x0900, 0x0D7F  # Devanagari ... Malayalam

CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n", "ऩ": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ऱ": "r", "ल": "l", "ळ": "l", "ऴ": "zh", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
}
VOWELS = {  # a vowel at the start of a syllable
    "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri",
    "ऎ": "e", "ए": "e", "ऐ": "ai", "ऒ": "o", "ओ": "o", "औ": "au",
}
VOWEL_SIGNS = {  # a vowel after a consonant
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri",
    "ॆ": "e", "े": "e", "ै": "ai", "ॊ": "o", "ो": "o", "ौ": "au",
}
# Letters that sound different from their Devanagari twin. Tamil "ச" is both
# "ch" and "s"; names mostly use "s" (Suresh, Selvi).
SCRIPT_OVERRIDES = {"ச": "s"}
VIRAMA = "्"  # removes the consonant's "a"
NASALS = {"ं": "n", "ँ": "n", "ः": "h"}


def _is_indic(char: str) -> bool:
    return INDIC_START <= ord(char) <= INDIC_END


def _word_to_latin(word: str) -> str:
    keep_final_a = not any(DEVANAGARI_START <= ord(c) <= DEVANAGARI_END for c in word)
    letters = []
    needs_a = False  # the last consonant still has its "a"
    for original in word:
        char = _to_devanagari(original)
        if char in CONSONANTS:
            if needs_a:
                letters.append("a")
            letters.append(SCRIPT_OVERRIDES.get(original) or CONSONANTS[char])
            needs_a = True
        elif char in VOWEL_SIGNS:
            letters.append(VOWEL_SIGNS[char])
            needs_a = False
        elif char == VIRAMA:
            needs_a = False
        elif char in NASALS or char in VOWELS:
            if needs_a:
                letters.append("a")
            letters.append(NASALS.get(char) or VOWELS[char])
            needs_a = False
        elif _is_indic(char):
            continue  # nukta, length marks and other signs: no sound of their own
        else:
            if needs_a:
                letters.append("a")
            letters.append(original)
            needs_a = False
    if needs_a and keep_final_a:
        letters.append("a")
    return "".join(letters)


def name_in_english_letters(name: str) -> str:
    """The name in English letters, each word capitalised. English names are unchanged."""
    name = unicodedata.normalize("NFC", (name or "").strip())
    if not any(_is_indic(char) for char in name):
        return name
    words = [_word_to_latin(word) for word in name.split()]
    return " ".join(word[:1].upper() + word[1:] for word in words if word)
