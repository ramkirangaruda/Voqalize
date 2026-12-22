"""Language helpers: guess the language of a line, read numbers out of it, and say
numbers the way a voice should read them in Hindi and Tamil.

The co-pilot speaks English (en), Hindi (hi), Tamil (ta) and Kannada (kn). Replies
are in the language's own script, with numbers written as words, so the speech engine
reads them naturally.
"""

from __future__ import annotations

import re

SUPPORTED = ("en", "hi", "ta", "kn")
LANG_NAME = {"en": "English", "hi": "हिंदी", "ta": "தமிழ்", "kn": "ಕನ್ನಡ"}

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_TAMIL = re.compile(r"[\u0B80-\u0BFF]")
_KANNADA = re.compile(r"[\u0C80-\u0CFF]")

# Common words in romanised Hindi ("Hinglish"), as typed or as some recognisers spell it.
_HINGLISH = {
    "hai", "hain", "kya", "kahan", "yahan", "yaha", "aage", "age", "kitna", "kitni", "mein", "mai", "bolo",
    "batao", "dikhao", "raasta", "rasta", "haan", "nahi", "nahin", "chalo", "pul", "bhai", "ji", "ruko",
    "gaadi", "gadi", "sadak", "band", "kaun", "kitne", "accha", "theek", "thik", "karo", "kar", "do",
    "wala", "wali", "sadhe", "abhi", "kab", "pahuchenge", "pahunchenge", "neeche", "uncha", "oonchai", "sahi",
}


def detect(text: str, default: str = "en") -> str:
    """Best guess at the language of one line. Script wins; then romanised Hindi
    words; otherwise ``default`` for very short lines and English for the rest."""
    if _KANNADA.search(text):
        return "kn"
    if _TAMIL.search(text):
        return "ta"
    if _DEVANAGARI.search(text):
        return "hi"
    words = re.findall(r"[a-z]+", text.lower())
    if not words:
        return default
    hits = sum(1 for w in words if w in _HINGLISH)
    if hits >= 2 or (hits >= 1 and len(words) <= 3):
        return "hi"
    if len(words) <= 1:
        return default
    return "en"


# ─── reading numbers ──────────────────────────────────────────────────────

_HI_WORDS = [
    "शून्य", "एक", "दो", "तीन", "चार", "पाँच", "छह", "सात", "आठ", "नौ", "दस",
    "ग्यारह", "बारह", "तेरह", "चौदह", "पंद्रह", "सोलह", "सत्रह", "अठारह", "उन्नीस", "बीस",
    "इक्कीस", "बाईस", "तेईस", "चौबीस", "पच्चीस", "छब्बीस", "सत्ताईस", "अट्ठाईस", "उनतीस", "तीस",
    "इकतीस", "बत्तीस", "तैंतीस", "चौंतीस", "पैंतीस", "छत्तीस", "सैंतीस", "अड़तीस", "उनतालीस", "चालीस",
    "इकतालीस", "बयालीस", "तैंतालीस", "चवालीस", "पैंतालीस", "छियालीस", "सैंतालीस", "अड़तालीस", "उनचास", "पचास",
    "इक्यावन", "बावन", "तिरपन", "चौवन", "पचपन", "छप्पन", "सत्तावन", "अट्ठावन", "उनसठ", "साठ",
    "इकसठ", "बासठ", "तिरसठ", "चौंसठ", "पैंसठ", "छियासठ", "सड़सठ", "अड़सठ", "उनहत्तर", "सत्तर",
    "इकहत्तर", "बहत्तर", "तिहत्तर", "चौहत्तर", "पचहत्तर", "छिहत्तर", "सतहत्तर", "अठहत्तर", "उन्यासी", "अस्सी",
    "इक्यासी", "बयासी", "तिरासी", "चौरासी", "पचासी", "छियासी", "सत्तासी", "अट्ठासी", "नवासी", "नब्बे",
    "इक्यानवे", "बानवे", "तिरानवे", "चौरानवे", "पचानवे", "छियानवे", "सत्तानवे", "अट्ठानवे", "निन्यानवे", "सौ",
]

_TA_UNITS = ["", "ஒன்று", "இரண்டு", "மூன்று", "நான்கு", "ஐந்து", "ஆறு", "ஏழு", "எட்டு", "ஒன்பது"]
_TA_TEENS = ["பத்து", "பதினொன்று", "பன்னிரண்டு", "பதிமூன்று", "பதினான்கு", "பதினைந்து", "பதினாறு", "பதினேழு", "பதினெட்டு", "பத்தொன்பது"]
_TA_TENS = ["", "", "இருபது", "முப்பது", "நாற்பது", "ஐம்பது", "அறுபது", "எழுபது", "எண்பது", "தொண்ணூறு"]
_TA_TENS_JOIN = ["", "", "இருபத்தி", "முப்பத்தி", "நாற்பத்தி", "ஐம்பத்தி", "அறுபத்தி", "எழுபத்தி", "எண்பத்தி", "தொண்ணூற்றி"]

_WORD_VALUES: dict[str, float] = {}
for i, w in enumerate(_HI_WORDS):
    _WORD_VALUES[w] = float(i)
_WORD_VALUES.update({"पांच": 5, "छः": 6, "छे": 6, "नो": 9, "डेढ़": 1.5, "डेढ": 1.5, "ढाई": 2.5})
_EN_WORDS = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
]
for i, w in enumerate(_EN_WORDS):
    _WORD_VALUES[w] = float(i)
_WORD_VALUES.update({"thirty": 30, "forty": 40, "fifty": 50})
_ROMAN_HI = {
    "ek": 1, "do": 2, "teen": 3, "tin": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6,
    "saat": 7, "sat": 7, "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12, "terah": 13, "chaudah": 14,
    "pandrah": 15, "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19, "bees": 20, "pachchis": 25, "pachis": 25,
    "tees": 30, "chalis": 40, "pachas": 50, "dedh": 1.5, "dhai": 2.5,
}
_WORD_VALUES.update({k: float(v) for k, v in _ROMAN_HI.items()})
for i in range(1, 10):
    _WORD_VALUES[_TA_UNITS[i]] = float(i)
for i, w in enumerate(_TA_TEENS):
    _WORD_VALUES[w] = float(10 + i)
for i in range(2, 10):
    _WORD_VALUES[_TA_TENS[i]] = float(i * 10)
_WORD_VALUES.update(
    {
        "ஒரு": 1, "ரெண்டு": 2, "மூணு": 3, "நாலு": 4, "அஞ்சு": 5, "இரண்டரை": 2.5, "ரெண்டரை": 2.5,
        "மூன்றரை": 3.5, "மூணரை": 3.5, "நான்கரை": 4.5, "நாலரை": 4.5, "ஐந்தரை": 5.5, "அஞ்சரை": 5.5,
    }
)

# ─── Kannada numbers ──────────────────────────────────────────────────────

_KN_UNITS = ["", "ಒಂದು", "ಎರಡು", "ಮೂರು", "ನಾಲ್ಕು", "ಐದು", "ಆರು", "ಏಳು", "ಎಂಟು", "ಒಂಬತ್ತು"]
_KN_TEENS = ["ಹತ್ತು", "ಹನ್ನೊಂದು", "ಹನ್ನೆರಡು", "ಹದಿಮೂರು", "ಹದಿನಾಲ್ಕು", "ಹದಿನೈದು", "ಹದಿನಾರು", "ಹದಿನೇಳು", "ಹದಿನೆಂಟು", "ಹತ್ತೊಂಬತ್ತು"]
_KN_TEN_STEMS = ["", "", "ಇಪ್ಪತ್ತ", "ಮೂವತ್ತ", "ನಲವತ್ತ", "ಐವತ್ತ", "ಅರವತ್ತ", "ಎಪ್ಪತ್ತ", "ಎಂಬತ್ತ", "ತೊಂಬತ್ತ"]
# What a unit looks like after "…ತ್ತ" (the vowel merges): ಇಪ್ಪತ್ತ + ೊಂದು = ಇಪ್ಪತ್ತೊಂದು
_KN_JOIN = ["", "ೊಂದು", "ೆರಡು", "ಮೂರು", "ನಾಲ್ಕು", "ೈದು", "ಾರು", "ೇಳು", "ೆಂಟು", "ೊಂಬತ್ತು"]
_KN_HUNDREDS = {1: "ನೂರು", 2: "ಇನ್ನೂರು", 3: "ಮುನ್ನೂರು", 4: "ನಾನೂರು", 5: "ಐನೂರು", 6: "ಆರುನೂರು", 7: "ಏಳುನೂರು", 8: "ಎಂಟುನೂರು", 9: "ಒಂಬೈನೂರು"}
_KN_HUNDREDS_JOIN = {1: "ನೂರ", 2: "ಇನ್ನೂರ", 3: "ಮುನ್ನೂರ", 4: "ನಾನೂರ", 5: "ಐನೂರ", 6: "ಆರುನೂರ", 7: "ಏಳುನೂರ", 8: "ಎಂಟುನೂರ", 9: "ಒಂಬೈನೂರ"}
_KN_HALF = {1: "ಒಂದೂವರೆ", 2: "ಎರಡೂವರೆ", 3: "ಮೂರೂವರೆ", 4: "ನಾಲ್ಕೂವರೆ", 5: "ಐದೂವರೆ", 6: "ಆರೂವರೆ", 7: "ಏಳೂವರೆ", 8: "ಎಂಟೂವರೆ", 9: "ಒಂಬತ್ತೂವರೆ"}

for _i in range(1, 10):
    _WORD_VALUES[_KN_UNITS[_i]] = float(_i)
for _i, _w in enumerate(_KN_TEENS):
    _WORD_VALUES[_w] = float(10 + _i)
for _i in range(2, 10):
    _WORD_VALUES[_KN_TEN_STEMS[_i] + "ು"] = float(_i * 10)
for _i, _w in _KN_HALF.items():
    _WORD_VALUES[_w] = _i + 0.5


def _kn_int(n: int) -> str:
    if n == 0:
        return "ಸೊನ್ನೆ"
    if n < 10:
        return _KN_UNITS[n]
    if n < 20:
        return _KN_TEENS[n - 10]
    if n < 100:
        t, u = divmod(n, 10)
        return _KN_TEN_STEMS[t] + ("ು" if u == 0 else _KN_JOIN[u])
    if n < 1000:
        h, r = divmod(n, 100)
        return _KN_HUNDREDS[h] if r == 0 else f"{_KN_HUNDREDS_JOIN[h]} {_kn_int(r)}"
    if n < 100000:
        th, r = divmod(n, 1000)
        head = "ಸಾವಿರ" if th == 1 else f"{_kn_int(th)} ಸಾವಿರ"
        return head if r == 0 else f"{head} {_kn_int(r)}"
    return str(n)


_HALF_PREFIX = {"साढ़े", "साढे", "sadhe", "saadhe", "sade"}
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_TA_DIGITS = str.maketrans("௦௧௨௩௪௫௬௭௮௯", "0123456789")
_KN_DIGITS = str.maketrans("೦೧೨೩೪೫೬೭೮೯", "0123456789")


def parse_number(text: str) -> float | None:
    """The first number in a line, in digits or in words (English, Hindi, Tamil)."""
    t = text.translate(_DEV_DIGITS).translate(_TA_DIGITS).translate(_KN_DIGITS).lower()
    m = re.search(r"(\d+(?:[.,]\d+)?)", t)
    tokens = re.findall(r"[\w\u0900-\u097F\u0B80-\u0BFF\u0C80-\u0CFF\u200c\u200d]+", t)
    digit_val = float(m.group(1).replace(",", ".")) if m else None
    if digit_val is not None:
        # "3 point 5" / "3 दशमलव 5" / "साढ़े 3"
        if re.search(r"(?:साढ़े|साढे|sadhe|saadhe|sade)\s*" + re.escape(m.group(1)), t):
            return digit_val + 0.5
        pm = re.search(re.escape(m.group(1)) + r"\s*(?:point|दशमलव|புள்ளி|ಪಾಯಿಂಟ್)\s*(\d)", t)
        if pm:
            return digit_val + int(pm.group(1)) / 10
        if re.search(re.escape(m.group(1)) + r"\s*(?:and a half|ரை|அரை)", t):
            return digit_val + 0.5
        return digit_val
    for i, tok in enumerate(tokens):
        if tok in _HALF_PREFIX and i + 1 < len(tokens) and tokens[i + 1] in _WORD_VALUES:
            return _WORD_VALUES[tokens[i + 1]] + 0.5
        if tok in _WORD_VALUES:
            v = _WORD_VALUES[tok]
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            nxt2 = tokens[i + 2] if i + 2 < len(tokens) else ""
            if nxt in ("point", "दशमलव", "புள்ளி", "ಪಾಯಿಂಟ್") and nxt2 in _WORD_VALUES:
                return v + _WORD_VALUES[nxt2] / 10
            if nxt == "and" and nxt2 == "a":
                return v + 0.5
            return v
    return None


# ─── saying numbers ───────────────────────────────────────────────────────


def _hi_int(n: int) -> str:
    if 0 <= n <= 100:
        return _HI_WORDS[n]
    if n < 1000:
        h, r = divmod(n, 100)
        return f"{_HI_WORDS[h]} सौ" + (f" {_HI_WORDS[r]}" if r else "")
    if n < 100000:
        th, r = divmod(n, 1000)
        return f"{_hi_int(th)} हज़ार" + (f" {_hi_int(r)}" if r else "")
    return str(n)


_TA_HUNDREDS = {1: "நூறு", 2: "இருநூறு", 3: "முன்னூறு", 4: "நானூறு", 5: "ஐநூறு", 6: "அறுநூறு", 7: "எழுநூறு", 8: "எண்ணூறு", 9: "தொள்ளாயிரம்"}
_TA_HUNDREDS_JOIN = {1: "நூற்றி", 2: "இருநூற்றி", 3: "முன்னூற்றி", 4: "நானூற்றி", 5: "ஐநூற்றி", 6: "அறுநூற்றி", 7: "எழுநூற்றி", 8: "எண்ணூற்றி", 9: "தொள்ளாயிரத்து"}


def _ta_int(n: int) -> str:
    if n == 0:
        return "பூஜ்யம்"
    if n < 10:
        return _TA_UNITS[n]
    if n < 20:
        return _TA_TEENS[n - 10]
    if n < 100:
        t, u = divmod(n, 10)
        return _TA_TENS[t] if u == 0 else f"{_TA_TENS_JOIN[t]} {_TA_UNITS[u]}"
    if n < 1000:
        h, r = divmod(n, 100)
        return _TA_HUNDREDS[h] if r == 0 else f"{_TA_HUNDREDS_JOIN[h]} {_ta_int(r)}"
    if n < 100000:
        th, r = divmod(n, 1000)
        head = "ஆயிரம்" if th == 1 else f"{_ta_int(th)} ஆயிரம்"
        if r == 0:
            return head
        join = "ஆயிரத்து" if th == 1 else f"{_ta_int(th)} ஆயிரத்து"
        return f"{join} {_ta_int(r)}"
    return str(n)


def num(x: float, lang: str) -> str:
    """A number as the voice should read it: words in Hindi and Tamil, digits in English.

    Keeps one decimal place, and says halves the natural way ("साढ़े तीन", "மூன்றரை").
    """
    x = round(float(x), 1)
    whole = int(x)
    frac = round(x - whole, 1)
    if lang == "hi":
        if frac == 0:
            return _hi_int(whole)
        if frac == 0.5:
            if whole == 1:
                return "डेढ़"
            if whole == 2:
                return "ढाई"
            return f"साढ़े {_hi_int(whole)}"
        return f"{_hi_int(whole)} दशमलव {_hi_int(int(round(frac * 10)))}"
    if lang == "ta":
        if frac == 0:
            return _ta_int(whole)
        if frac == 0.5 and 1 <= whole <= 9:
            base = {1: "ஒன்றரை", 2: "இரண்டரை", 3: "மூன்றரை", 4: "நான்கரை", 5: "ஐந்தரை", 6: "ஆறரை", 7: "ஏழரை", 8: "எட்டரை", 9: "ஒன்பதரை"}
            return base[whole]
        return f"{_ta_int(whole)} புள்ளி {_ta_int(int(round(frac * 10)))}"
    if lang == "kn":
        if frac == 0:
            return _kn_int(whole)
        if frac == 0.5 and 1 <= whole <= 9:
            return _KN_HALF[whole]
        return f"{_kn_int(whole)} ಪಾಯಿಂಟ್ {_kn_int(int(round(frac * 10)))}"
    return f"{whole}" if frac == 0 else f"{x:.1f}"
