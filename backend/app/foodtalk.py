"""What the co-pilot says and hears about food stops (see app/food.py for the places and scores).

The driver can ask where to eat ("aage accha dhaba kahan hai?", "lunch kahan karein?"), say
what they eat ("main shakahari hoon"), rate a place after a stop ("chaar star, thali assi
rupaye", "khana accha tha, parking bhi hai"), and add a place the map does not have ("yahan
accha dhaba hai"). The co-pilot suggests the next meal stop on its own as the truck nears it,
and asks how the food was when the truck drives off after a real stop.

A rating or a new place changes what every driver is told, so like a hazard report it is read
back and saved only on a yes. Every line here exists in English, Hindi, Tamil and Kannada
(written by non-native speakers, to be reviewed with the rest in docs/wording-review).
"""

from __future__ import annotations

import re
import time
import uuid

from . import hearing
from .actions import AskConfirm, ClearCard, FocusMap, ShowFood
from .food import MEAL_LABEL
from .lang import _WORD_VALUES, num

# ─── words ───────────────────────────────────────────────────────────────────

FOOD_WORDS = [
    "dhaba", "dhabba", "dhaaba", "dabha", "food", "eat", "eating", "hungry", "lunch", "dinner", "breakfast", "meal", "restaurant",
    "chai", "tea", "khana", "khaana", "khaane", "nashta", "naashta", "bhojan", "bhook", "bhookh", "thali", "hotel", "tiffin",
    "ढाबा", "ढाबे", "खाना", "खाने", "नाश्ता", "भोजन", "भूख", "थाली", "चाय", "होटल", "लंच", "डिनर", "रेस्टोरेंट",
    "சாப்பாடு", "சாப்பிட", "உணவு", "உணவகம்", "ஹோட்டல்", "டீ", "டிபன்", "தாபா", "மதிய உணவு", "இரவு உணவு", "பசி",
    "ಊಟ", "ತಿಂಡಿ", "ಹೋಟೆಲ್", "ಡಾಬಾ", "ದಾಬಾ", "ಚಹಾ", "ಟೀ", "ಹಸಿವು", "ತಿನ್ನ",
]
PLACE_WORDS = ["dhaba", "dhabba", "dhaaba", "hotel", "restaurant", "ढाबा", "होटल", "रेस्टोरेंट", "தாபா", "ஹோட்டல்", "உணவகம்", "ಡಾಬಾ", "ದಾಬಾ", "ಹೋಟೆಲ್"]
HERE_WORDS = ["here", "this place", "yahan", "yahaan", "idhar", "यहाँ", "यहां", "इधर", "இங்கே", "இங்க", "ಇಲ್ಲಿ"]
MEAL_WORDS = {
    "breakfast": ["breakfast", "nashta", "naashta", "नाश्ता", "காலை உணவு", "டிபன்", "ತಿಂಡಿ"],
    "lunch": ["lunch", "लंच", "दोपहर", "மதிய", "ಮಧ್ಯಾಹ್ನ"],
    "dinner": ["dinner", "डिनर", "रात का खाना", "இரவு", "ರಾತ್ರಿ"],
    "break": ["chai", "tea", "चाय", "டீ", "ಚಹಾ", "ಟೀ"],
}
VEG_WORDS = ["vegetarian", "veg", "pure veg", "shakahari", "shaakahari", "शाकाहारी", "वेज", "சைவம்", "சைவ", "ಸಸ್ಯಾಹಾರಿ", "ವೆಜ್"]
NONVEG_WORDS = ["non veg", "nonveg", "non-veg", "non vegetarian", "maansahari", "mansahari", "मांसाहारी", "नॉन वेज", "चिकन", "chicken", "mutton", "அசைவம்", "அசைவ", "ಮಾಂಸಾಹಾರಿ", "ನಾನ್ ವೆಜ್"]
ANY_FOOD = ["anything", "kuch bhi", "sab chalega", "कुछ भी", "सब चलेगा", "எதுவும்", "ಏನಾದರೂ"]
PREF_CUES = ["i am", "i'm", "i eat", "main", "mai", "hoon", "hun", "मैं", "हूँ", "हूं", "खाता", "नान", "only", "sirf", "सिर्फ़", "सिर्फ", "நான்", "ನಾನು"]
RATE_WORDS = [
    "rate", "rating", "star", "stars", "out of five", "out of 5", "स्टार", "रेटिंग", "ஸ்டார்", "நட்சத்திர", "ಸ್ಟಾರ್", "ರೇಟಿಂಗ್",
    "was good", "was bad", "was great", "accha tha", "achha tha", "badhiya tha", "bekar tha", "kharab tha", "mast tha", "ganda tha",
    "अच्छा था", "बढ़िया था", "बेकार था", "ख़राब था", "खराब था", "मस्त था", "नल्ला இருந்தது", "நல்லா இருந்தது", "மோசம்", "ಚೆನ್ನಾಗಿತ್ತು", "ಕೆಟ್ಟದಾಗಿತ್ತು",
]
# Words for how good it was, strongest first (the first match wins).
QUALITY = [
    (5, ["excellent", "amazing", "superb", "best", "zabardast", "bahut badhiya", "bahut accha", "bahut achha", "mast", "ekdum badhiya",
         "बहुत बढ़िया", "बहुत अच्छा", "ज़बरदस्त", "जबरदस्त", "मस्त", "சூப்பர்", "ரொம்ப நல்லா", "ಸೂಪರ್", "ತುಂಬಾ ಚೆನ್ನಾಗಿ"]),
    (1, ["worst", "terrible", "very bad", "bahut kharab", "bahut bekar", "ganda", "बहुत ख़राब", "बहुत खराब", "बहुत बेकार", "गंदा", "ரொம்ப மோசம்", "ತುಂಬಾ ಕೆಟ್ಟ"]),
    (2, ["bad", "not good", "kharab", "bekar", "bekaar", "ख़राब", "खराब", "बेकार", "அச்சா இல்ல", "மோசம்", "நல்லா இல்ல", "ಕೆಟ್ಟ", "ಚೆನ್ನಾಗಿರಲಿಲ್ಲ"]),
    (4, ["good", "nice", "tasty", "accha", "achha", "acha", "badhiya", "swadisht", "अच्छा", "बढ़िया", "स्वादिष्ट", "நல்லா", "நல்லது", "ருசி", "ಚೆನ್ನಾಗಿ", "ರುಚಿ"]),
    (3, ["okay", "ok", "average", "theek", "thik", "theek thaak", "chalega", "ठीक", "ठीक-ठाक", "चलेगा", "பரவாயில்லை", "சுமார்", "ಪರವಾಗಿಲ್ಲ", "ಸುಮಾರು"]),
]
CURRENCY = r"(?:rs\.?|₹|inr|rupees?|rupaye|rupaiye|rupaya|rupiya|रुपये|रुपए|रुपया|रूपये|ரூபாய்|ரூபா|ರೂಪಾಯಿ|ರೂ)"
PARKING_YES = ["parking hai", "parking is there", "truck parking", "parking bhi hai", "jagah hai", "space for trucks", "पार्किंग है", "पार्किंग भी है",
               "जगह है", "பார்க்கிங் இருக்கு", "ಪಾರ್ಕಿಂಗ್ ಇದೆ"]
PARKING_NO = ["no parking", "parking nahi", "parking nahin", "jagah nahi", "पार्किंग नहीं", "जगह नहीं", "பார்க்கிங் இல்ல", "ಪಾರ್ಕಿಂಗ್ ಇಲ್ಲ"]
SKIP = ["didn't eat", "did not eat", "didn't stop", "not eaten", "nahi khaya", "nahin khaya", "नहीं खाया", "खाना नहीं खाया", "சாப்பிடல", "ಊಟ ಮಾಡಲಿಲ್ಲ", "skip", "later", "baad mein", "बाद में"]

WHERE_Q = ["where", "which", "kahan", "kahaan", "kidhar", "konsa", "kaunsa", "कहाँ", "कहां", "किधर", "कौन", "எங்கே", "எங்க", "எந்த", "ಎಲ್ಲಿ", "ಯಾವ"]

# "For lunch" and the like, as a sentence opens with it.
MEAL_FOR = {
    "breakfast": {"hi": "नाश्ते के लिए", "ta": "காலை உணவுக்கு", "kn": "ತಿಂಡಿಗೆ"},
    "lunch": {"hi": "दोपहर के खाने के लिए", "ta": "மதிய உணவுக்கு", "kn": "ಮಧ್ಯಾಹ್ನದ ಊಟಕ್ಕೆ"},
    "dinner": {"hi": "रात के खाने के लिए", "ta": "இரவு உணவுக்கு", "kn": "ರಾತ್ರಿ ಊಟಕ್ಕೆ"},
    "break": {"hi": "चाय के लिए", "ta": "டீ இடைவேளைக்கு", "kn": "ಚಹಾ ವಿರಾಮಕ್ಕೆ"},
}

HUNDRED = {"sau", "सौ", "hundred", "நூறு", "ನೂರು"}


def _t(lang: str, en: str, hi: str, ta: str, kn: str) -> str:
    return {"en": en, "hi": hi, "ta": ta, "kn": kn}.get(lang, en)


def _has(text: str, words: list[str]) -> bool:
    from .copilot import _has as has

    return has(text, words)


# Meal prices said in romanised Hindi (the shared number words stop at fifty).
_ROMAN_PRICE = {"saath": 60, "sattar": 70, "pachattar": 75, "pachhattar": 75, "assi": 80, "nabbe": 90, "nabbey": 90}
# Number words that can stand for stars on their own; "do" (2), "sat" (7) and "tin" are also
# ordinary English words.
_LONE_OK = {"ek", "teen", "char", "chaar", "paanch", "panch", "one", "two", "three", "four", "five"}


def _tokens(text: str) -> list[str]:
    t = hearing.normalize(text).replace("₹", " ₹ ")
    t = re.sub(r"(\d)\s*/\s*5\b", r"\1 out of 5", t)
    return re.findall(r"₹|\d+(?:\.\d+)?|[\w\u0900-\u097F\u0B80-\u0BFF\u0C80-\u0CFF\u200c\u200d]+", t)


def _value(tok: str) -> float | None:
    if re.fullmatch(r"\d+(?:\.\d+)?", tok):
        return float(tok)
    v = _WORD_VALUES.get(tok)
    return float(_ROMAN_PRICE[tok]) if v is None and tok in _ROMAN_PRICE else v


def numbers(text: str) -> list[tuple[float, int]]:
    """Every number in a line with its token position: digits, and number words in the four
    languages, with "sau"/"hundred" multiplying ("ek sau bees" = 120, "dedh sau" = 150)."""
    toks = _tokens(text)
    out: list[tuple[float, int]] = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        v = _value(tok)
        if v is None and tok in HUNDRED:
            out.append((100.0, i))  # "sau rupaye": a hundred
            i += 1
            continue
        if v is not None:
            j = i
            if j + 1 < len(toks) and toks[j + 1] in HUNDRED:
                v *= 100
                j += 1
                if j + 1 < len(toks):
                    w = _value(toks[j + 1])
                    if w is not None and w < 100:
                        v += w
                        j += 1
            out.append((v, i))
            i = j + 1
            continue
        i += 1
    return out


def parse_rating(text: str, asked: bool = False) -> dict:
    """{"stars", "price", "parking", "veg_only"} heard in a line (each None when not said).

    A number next to a currency word is the meal price; a number next to "star" or "out of
    five", or a lone 1-5 after the co-pilot asked, is the stars; words like "accha tha" are
    stars too (4). A price outside 10-1500 rupees is a mishearing and is dropped."""
    out = {"stars": None, "price": None, "parking": None, "veg_only": None}
    norm = hearing.normalize(text)
    toks = _tokens(text)
    cur = re.compile(CURRENCY + r"$")
    nums = numbers(text)
    used = set()
    for v, i in nums:
        near = toks[max(0, i - 1): i + 4]
        if any(cur.match(x) for x in near) or (i > 0 and toks[i - 1] == "₹"):
            if 10 <= v <= 1500:
                out["price"] = int(round(v))
                used.add(i)
                break
    # "five mein se chaar" / "पाँच में से चार" / "ஐந்தில் நாலு": the second number is the stars.
    for k, (v, i) in enumerate(nums):
        nxt = nums[k + 1] if k + 1 < len(nums) else None
        between = " ".join(toks[i + 1: nxt[1]]) if nxt else ""
        if v == 5 and nxt and re.fullmatch(r"(में से|mein se|me se|main se|out of)", between) and 1 <= nxt[0] <= 5:
            out["stars"] = int(nxt[0])
            used.update({i, nxt[1]})
            break
    if out["stars"] is None and re.search(r"(?:ஐந்தில்|ಐದರಲ್ಲಿ)", norm):
        lone = [v for v, i in nums if i not in used and 1 <= v <= 5]
        if lone:
            out["stars"] = int(lone[0])
    for v, i in nums:
        if i in used or out["stars"] is not None:
            continue
        near = " ".join(toks[i + 1: i + 4])
        if re.search(r"(star|स्टार|ஸ்டார்|நட்சத்திர|ಸ್ಟಾರ್|out of)", near) and 1 <= v <= 5:
            out["stars"] = int(round(v))
            used.add(i)
            break
    if out["stars"] is None and asked:
        lone = [(v, i) for v, i in nums if i not in used and 1 <= v <= 5 and float(v).is_integer()
                and (re.fullmatch(r"\d+", toks[i]) or not re.fullmatch(r"[a-z]+", toks[i]) or toks[i] in _LONE_OK)]
        if lone:
            out["stars"] = int(lone[0][0])
    if out["price"] is None and asked:
        big = [v for v, i in nums if i not in used and 20 <= v <= 1500]
        if big:
            out["price"] = int(round(big[0]))
    if out["stars"] is None:
        for stars, words in QUALITY:
            if _has(text, words):
                out["stars"] = stars
                break
    if _has(text, PARKING_NO):
        out["parking"] = False
    elif _has(text, PARKING_YES):
        out["parking"] = True
    if _has(text, ["pure veg", "only veg", "shudh shakahari", "शुद्ध शाकाहारी", "सिर्फ़ वेज", "சுத்த சைவம்", "ಶುದ್ಧ ಸಸ್ಯಾಹಾರಿ"]):
        out["veg_only"] = True
    return out


def meal_asked(text: str) -> str | None:
    for meal, words in MEAL_WORDS.items():
        if _has(text, words):
            return meal
    return None


# ─── the conversation ────────────────────────────────────────────────────────


class FoodTalk:
    """The food side of one driver's conversation. Held by the CoPilot."""

    QUESTION_S = 300  # how long after "how was it?" a short answer still rates that place
    PENDING_S = 90

    def __init__(self, cp) -> None:
        self.cp = cp
        self.question: dict | None = None  # {"place": id, "ts"} after asking how a stop was
        self.pending: dict | None = None  # a rating or a new place waiting for a yes
        self.last_listed: list[str] = []

    @property
    def guide(self):
        return self.cp.store.food

    @property
    def L(self) -> str:
        return self.cp.lang

    # ─── reading the line ─────────────────────────────────────────────

    def question_open(self) -> bool:
        return bool(self.question) and time.time() - self.question["ts"] < self.QUESTION_S

    def pending_open(self) -> bool:
        if self.pending and time.time() - self.pending["ts"] > self.PENDING_S:
            self.pending = None
        return self.pending is not None

    def classify(self, text: str, is_question: bool, hazard_kind: str | None):
        """A food intent for this line, or None. Called by CoPilot._classify_driver before the
        hazard and trip rules (so "dhaba kitna door hai" is about the dhaba, not the trip)."""
        from .copilot import Intent

        if self.question_open():
            if _has(text, SKIP):
                return Intent("food_rate_skip", {}, 0.85)
            r = parse_rating(text, asked=True)
            if r["stars"] is not None or r["price"] is not None or r["parking"] is not None:
                return Intent("food_rate", {**r, "text": text}, 0.85)
        food = _has(text, FOOD_WORDS)
        veg, nonveg = _has(text, VEG_WORDS), _has(text, NONVEG_WORDS)
        asking = is_question or _has(text, WHERE_Q)
        diet = "nonveg" if nonveg else "veg" if veg else None
        if (diet or _has(text, ANY_FOOD)) and _has(text, PREF_CUES) and not asking:
            return Intent("food_pref", {"diet": diet or "any"}, 0.85)
        if not food:
            return None
        if hazard_kind in ("low_clearance", "weight_limit", "police_check", "accident", "no_entry"):
            return None  # "police checking near the dhaba" is a hazard report
        if _has(text, RATE_WORDS) or (_has(text, ["tha", "थी", "था", "was", "இருந்தது", "ಇತ್ತು"]) and parse_rating(text)["stars"] is not None):
            return Intent("food_rate", {**parse_rating(text), "text": text, "here": True}, 0.8)
        if _has(text, HERE_WORDS) and _has(text, PLACE_WORDS) and not is_question:
            r = parse_rating(text)
            return Intent("food_add", {**r, "name": _name_in(text), "text": text}, 0.8)
        return Intent("food_stops", {"meal": meal_asked(text), "diet": diet}, 0.85)

    # ─── acting ───────────────────────────────────────────────────────

    def execute(self, it):
        n, a = it.name, it.args
        if n == "food_stops":
            return self.stops(a.get("meal"), a.get("diet"))
        if n == "food_pref":
            return self.set_pref(a.get("diet", "any"))
        if n == "food_rate":
            return self.start_rating(a)
        if n == "food_rate_skip":
            self.question = None
            return self._reply(_t(self.L, "Okay, no problem.", "ठीक है, कोई बात नहीं।", "சரி, பரவாயில்லை.", "ಸರಿ, ಪರವಾಗಿಲ್ಲ."), [], "food_skip")
        if n == "food_add":
            return self.start_add(a)
        return None

    def _reply(self, text, actions, intent):
        from .copilot import Reply

        return Reply(text, self.L, actions, intent)

    def answer(self, yes: bool):
        """Yes or no to a rating or a new place waiting to be saved. None when nothing waits."""
        if not self.pending_open():
            return None
        p, self.pending = self.pending, None
        L = self.L
        if not yes:
            return self._reply(_t(L, "Okay, not saved.", "ठीक है, सेव नहीं किया।", "சரி, சேமிக்கவில்லை.", "ಸರಿ, ಉಳಿಸಲಿಲ್ಲ."), [ClearCard()], "food_cancel")
        tid = self.cp.truck_id
        if p["what"] == "add":
            place, created = self.guide.add_place(tid, p["lat"], p["lng"], p.get("name") or "", "dhaba", "veg_only" if p.get("veg_only") else "",
                                                  client_ref=p["ref"])
            pid = place.id
        else:
            pid = p["place"]
        r = p["r"]
        if any(r.get(k) is not None for k in ("stars", "price", "parking")) or r.get("veg_only"):
            out = self.guide.rate(pid, tid, r.get("stars"), r.get("price"), r.get("parking"), r.get("veg_only"), p.get("text", ""), client_ref=f"{p['ref']}:r")
            if not out.get("ok"):
                return self._reply(_t(L, "Sorry, I couldn't save that.", "माफ़ कीजिए, सेव नहीं हो पाया।", "மன்னிக்கவும், சேமிக்க முடியவில்லை.", "ಕ್ಷಮಿಸಿ, ಉಳಿಸಲಾಗಲಿಲ್ಲ."), [ClearCard()], "food_error")
        name = self.guide.places[pid].name if pid in self.guide.places else ""
        text = _t(L, f"Saved. Thanks, other drivers will see it for {name}.", f"सेव कर दिया। धन्यवाद, बाकी ड्राइवरों को {name} के लिए यह दिखेगा।",
                  f"சேமித்தேன். நன்றி, மற்ற டிரைவர்களுக்கு {name} பற்றி இது தெரியும்.", f"ಉಳಿಸಿದೆ. ಧನ್ಯವಾದ, ಇತರ ಚಾಲಕರಿಗೆ {name} ಬಗ್ಗೆ ಇದು ಕಾಣುತ್ತದೆ.")
        return self._reply(text, [ClearCard()], "food_saved")

    # ─── where to eat ─────────────────────────────────────────────────

    def _facts(self, v: dict, L: str, limit: int = 3) -> str:
        bits: list[str] = []
        if v.get("price_inr"):
            bits.append(_t(L, f"about {v['price_inr']} rupees a meal", f"खाना करीब {num(v['price_inr'], L)} रुपये", f"சாப்பாடு சுமார் {num(v['price_inr'], L)} ரூபாய்",
                           f"ಊಟ ಸುಮಾರು {num(v['price_inr'], L)} ರೂಪಾಯಿ"))
        elif v.get("price") == "cheap":
            bits.append(_t(L, "cheap", "सस्ता", "மலிவு", "ಕಡಿಮೆ ಬೆಲೆ"))
        park = v.get("parking")
        if park in ("drivers_yes", "mapped", "near"):
            bits.append(_t(L, "truck parking", "ट्रक पार्किंग है", "லாரி நிறுத்த இடம் உண்டு", "ಲಾರಿ ಪಾರ್ಕಿಂಗ್ ಇದೆ"))
        elif park == "fuel":
            bits.append(_t(L, "next to a fuel pump", "पेट्रोल पंप के पास", "பெட்ரோல் பங்க் அருகில்", "ಪೆಟ್ರೋಲ್ ಬಂಕ್ ಪಕ್ಕ"))
        elif park == "drivers_no":
            bits.append(_t(L, "drivers say no truck parking", "ड्राइवर कहते हैं ट्रक पार्किंग नहीं है", "லாரி நிறுத்த இடம் இல்லை என்கிறார்கள்", "ಲಾರಿ ಪಾರ್ಕಿಂಗ್ ಇಲ್ಲ ಎನ್ನುತ್ತಾರೆ"))
        if v.get("stars"):
            s = num(v["stars"], L)
            bits.append(_t(L, f"drivers give it {s}", f"ड्राइवरों ने {s} स्टार दिए", f"டிரைவர்கள் {s} ஸ்டார் தந்தார்கள்", f"ಚಾಲಕರು {s} ಸ್ಟಾರ್ ಕೊಟ್ಟಿದ್ದಾರೆ"))
        if v.get("diet") == "veg_only":
            bits.append(_t(L, "pure veg", "शुद्ध शाकाहारी", "சுத்த சைவம்", "ಶುದ್ಧ ಸಸ್ಯಾಹಾರಿ"))
        joiner = _t(L, ", ", ", ", ", ", ", ")
        return joiner.join(bits[:limit])

    def _side(self, v: dict, L: str) -> str:
        if v.get("across"):
            return _t(L, "across the road, a U-turn", "सड़क के उस पार, यू-टर्न लेना होगा", "சாலையின் மறுபக்கம், யு-டர்ன் வேண்டும்", "ರಸ್ತೆಯ ಆಚೆ, ಯು-ಟರ್ನ್ ಬೇಕು")
        return _t(L, f"on your {v['side']}", "बाईं ओर" if v["side"] == "left" else "दाईं ओर",
                  "இடது பக்கம்" if v["side"] == "left" else "வலது பக்கம்", "ಎಡಗಡೆ" if v["side"] == "left" else "ಬಲಗಡೆ")

    def _name(self, v: dict, L: str) -> str:
        return (v.get("names") or {}).get(L) or v["name"]

    def suggestion(self, v: dict, proactive: bool = False) -> str:
        """"Lunch stop in 38 km, about 40 minutes: Sharma Dhaba, on your left. Cheap, truck parking." """
        L = self.L
        meal = v.get("meal") if v.get("meal") in MEAL_FOR else "break"
        ml = MEAL_LABEL[meal]["en"]
        mf = MEAL_FOR[meal].get(L, "")
        km = num(round(v["km"]) if v["km"] >= 10 else round(v["km"], 1), L)
        mins = num(max(1, round(v["minutes"] / 5) * 5 if v["minutes"] > 15 else v["minutes"]), L)
        facts = self._facts(v, L)
        facts = f" {facts[0].upper()}{facts[1:]}." if facts and L == "en" else (f" {facts}।" if facts and L == "hi" else (f" {facts}." if facts else ""))
        name, side = self._name(v, L), self._side(v, L)
        return _t(
            L,
            f"{ml} stop in {km} km, about {mins} minutes: {name}, {side}.{facts}",
            f"{mf} {km} किलोमीटर पर, करीब {mins} मिनट में: {name}, {side}।{facts}",
            f"{mf} {km} கிலோமீட்டரில், சுமார் {mins} நிமிடத்தில்: {name}, {side}.{facts}",
            f"{mf} {km} ಕಿಲೋಮೀಟರ್‌ನಲ್ಲಿ, ಸುಮಾರು {mins} ನಿಮಿಷದಲ್ಲಿ: {name}, {side}.{facts}",
        )

    def near_line(self, v: dict) -> str:
        L = self.L
        km = num(round(v["km"], 1), L)
        name, side = self._name(v, L), self._side(v, L)
        return _t(L, f"{name} in {km} km, {side}.", f"{name} {km} किलोमीटर पर, {side}।", f"{name} {km} கிலோமீட்டரில், {side}.", f"{name} {km} ಕಿಲೋಮೀಟರ್‌ನಲ್ಲಿ, {side}.")

    def _no_data(self) -> str:
        L = self.L
        if not self.guide.places:
            return _t(L, "I don't have food places for these roads yet. If you find a good dhaba, say: good dhaba here.",
                      "इन सड़कों के खाने की जगहें अभी मेरे पास नहीं हैं। अच्छा ढाबा मिले तो बोलिए: यहाँ अच्छा ढाबा है।",
                      "இந்த சாலைகளுக்கான உணவகங்கள் இன்னும் என்னிடம் இல்லை. நல்ல தாபா கிடைத்தால்: இங்கே நல்ல தாபா என்று சொல்லுங்கள்.",
                      "ಈ ರಸ್ತೆಗಳ ಊಟದ ಸ್ಥಳಗಳು ಇನ್ನೂ ನನ್ನ ಬಳಿ ಇಲ್ಲ. ಒಳ್ಳೆ ಡಾಬಾ ಸಿಕ್ಕರೆ: ಇಲ್ಲಿ ಒಳ್ಳೆ ಡಾಬಾ ಇದೆ ಎಂದು ಹೇಳಿ.")
        return _t(L, "I don't see a good place to eat on the road ahead. I'll tell you if one comes up.",
                  "आगे रास्ते पर खाने की कोई अच्छी जगह नहीं दिख रही। कोई आई तो बताऊँगा।",
                  "முன்னால் வழியில் நல்ல உணவகம் தெரியவில்லை. வந்தால் சொல்வேன்.",
                  "ಮುಂದಿನ ದಾರಿಯಲ್ಲಿ ಒಳ್ಳೆ ಊಟದ ಸ್ಥಳ ಕಾಣುತ್ತಿಲ್ಲ. ಬಂದರೆ ಹೇಳುತ್ತೇನೆ.")

    def stops(self, meal: str | None = None, diet: str | None = None):
        """Where to eat: the next meal's pick (or the best stop ahead), and one more choice.
        ``diet`` ("a veg dhaba?") applies to this question only."""
        lt = self.cp.store.trucks[self.cp.truck_id]
        with self.cp.store.lock:
            plan = self.guide.plan(lt.route, lt.km if lt.status != "idle" else 0.0, self.cp.truck_id, limit=8, diet=diet)
        views = plan["stops"]
        good = [v for v in views if v["good"] and v["open"] is not False]
        pick = plan["meal"]
        if meal and meal != (pick or {}).get("meal"):
            pick = None  # asked about another meal: just the best places ahead
        if pick is None and good:
            pick = {**max(good, key=lambda v: (v["score"], -v["km"])), "meal": meal or "break"}
        if pick is None:
            return self._reply(self._no_data(), [ShowFood(stops=views, meal=None)], "food_none")
        text = self.suggestion(pick)
        other = next((v for v in sorted(good, key=lambda v: -v["score"]) if v["id"] != pick["id"]), None)
        L = self.L
        if other is not None:
            km = num(round(other["km"]) if other["km"] >= 10 else round(other["km"], 1), L)
            text += _t(L, f" Or {self._name(other, L)} in {km} km.", f" या {self._name(other, L)}, {km} किलोमीटर पर।",
                       f" அல்லது {self._name(other, L)}, {km} கிலோமீட்டரில்.", f" ಅಥವಾ {self._name(other, L)}, {km} ಕಿಲೋಮೀಟರ್‌ನಲ್ಲಿ.")
        self.last_listed = [v["id"] for v in views]
        return self._reply(text, [ShowFood(stops=views, meal=plan["meal"], focus_id=pick["id"]), FocusMap(lat=pick["lat"], lng=pick["lng"], zoom=14)], "food_stops")

    def trip_line(self, route) -> str:
        """Added to "trip started": the meal stop on this trip, if there is one."""
        lt = self.cp.store.trucks[self.cp.truck_id]
        pick = self.guide.next_pick(lt) if route is not None else None
        if not pick:
            return ""
        return " " + self.suggestion(pick)

    def alert(self, place_id: str, near: bool):
        """The proactive meal suggestion (or the "it's close" reminder) for a food alert."""
        from .copilot import Reply

        lt = self.cp.store.trucks[self.cp.truck_id]
        pick = self.guide.next_pick(lt)
        if not pick or pick["id"] != place_id:
            return Reply("", self.L, [], "noop")
        if near:
            return self._reply(self.near_line(pick), [], "food_near")
        return self._reply(self.suggestion(pick, proactive=True), [ShowFood(stops=[], meal=pick, focus_id=pick["id"])], "food_alert")

    # ─── preferences ──────────────────────────────────────────────────

    def set_pref(self, diet: str):
        L = self.L
        diet = self.guide.set_pref(self.cp.truck_id, diet)
        text = {
            "veg": _t(L, "Okay, I'll suggest vegetarian places first.", "ठीक है, पहले शाकाहारी जगहें बताऊँगा।", "சரி, முதலில் சைவ உணவகங்களைச் சொல்வேன்.", "ಸರಿ, ಮೊದಲು ಸಸ್ಯಾಹಾರಿ ಸ್ಥಳಗಳನ್ನು ಹೇಳುತ್ತೇನೆ."),
            "nonveg": _t(L, "Okay, I'll include non-veg places.", "ठीक है, मांसाहारी जगहें भी बताऊँगा।", "சரி, அசைவ உணவகங்களையும் சொல்வேன்.", "ಸರಿ, ಮಾಂಸಾಹಾರಿ ಸ್ಥಳಗಳನ್ನೂ ಹೇಳುತ್ತೇನೆ."),
        }.get(diet, _t(L, "Okay, any good place.", "ठीक है, कोई भी अच्छी जगह।", "சரி, எந்த நல்ல இடமும்.", "ಸರಿ, ಯಾವುದೇ ಒಳ್ಳೆಯ ಸ್ಥಳ."))
        return self._reply(text, [], "food_pref")

    # ─── ratings and new places ───────────────────────────────────────

    def ask_rating(self, place_id: str):
        """Spoken when the truck drives off after a real stop at a place."""
        p = self.guide.places.get(place_id)
        if p is None:
            return self._reply("", [], "noop")
        self.question = {"place": place_id, "ts": time.time()}
        L = self.L
        name = p.name_in(L)
        text = _t(L, f"How was the food at {name}? Give it stars out of five, and the meal price if you like. Or say skip.",
                  f"{name} का खाना कैसा था? पाँच में से स्टार बताइए, और चाहें तो खाने का दाम। या बोलिए बाद में।",
                  f"{name}ல் சாப்பாடு எப்படி இருந்தது? ஐந்தில் எத்தனை ஸ்டார், விரும்பினால் விலையும் சொல்லுங்கள். அல்லது பிறகு என்று சொல்லுங்கள்.",
                  f"{name}ನಲ್ಲಿ ಊಟ ಹೇಗಿತ್ತು? ಐದರಲ್ಲಿ ಎಷ್ಟು ಸ್ಟಾರ್, ಬೇಕಿದ್ದರೆ ಬೆಲೆಯನ್ನೂ ಹೇಳಿ. ಅಥವಾ ನಂತರ ಎಂದು ಹೇಳಿ.")
        return self._reply(text, [], "food_ask_rating")

    def _readback(self, name: str, r: dict) -> str:
        L = self.L
        bits = []
        if r.get("stars"):
            bits.append(_t(L, f"{r['stars']} out of 5", f"पाँच में से {num(r['stars'], L)}", f"ஐந்தில் {num(r['stars'], L)}", f"ಐದರಲ್ಲಿ {num(r['stars'], L)}"))
        if r.get("price"):
            bits.append(_t(L, f"meal {r['price']} rupees", f"खाना {num(r['price'], L)} रुपये", f"சாப்பாடு {num(r['price'], L)} ரூபாய்", f"ಊಟ {num(r['price'], L)} ರೂಪಾಯಿ"))
        if r.get("parking") is True:
            bits.append(_t(L, "truck parking", "ट्रक पार्किंग है", "லாரி நிறுத்த இடம் உண்டு", "ಲಾರಿ ಪಾರ್ಕಿಂಗ್ ಇದೆ"))
        elif r.get("parking") is False:
            bits.append(_t(L, "no truck parking", "ट्रक पार्किंग नहीं", "லாரி நிறுத்த இடம் இல்லை", "ಲಾರಿ ಪಾರ್ಕಿಂಗ್ ಇಲ್ಲ"))
        if r.get("veg_only"):
            bits.append(_t(L, "pure veg", "शुद्ध शाकाहारी", "சுத்த சைவம்", "ಶುದ್ಧ ಸಸ್ಯಾಹಾರಿ"))
        return f"{name}: " + ", ".join(bits) if bits else name

    def start_rating(self, a: dict):
        L = self.L
        r = {k: a.get(k) for k in ("stars", "price", "parking", "veg_only")}
        place_id = None
        if self.question_open():
            place_id = self.question["place"]
        else:
            lt = self.cp.store.trucks[self.cp.truck_id]
            lat, lng = lt.position()
            near = self.guide.nearest(lat, lng, 0.4)
            last = self.guide.last_visit(self.cp.truck_id)
            place_id = (near or last).id if (near or last) else None
        if place_id is None:
            return self._reply(_t(L, "Which place? I don't see one where you are. Say: good dhaba here, to add it.",
                                  "कौन सी जगह? आप जहाँ हैं वहाँ कोई जगह नहीं दिख रही। जोड़ने के लिए बोलिए: यहाँ अच्छा ढाबा है।",
                                  "எந்த இடம்? நீங்கள் இருக்கும் இடத்தில் எதுவும் தெரியவில்லை. சேர்க்க: இங்கே நல்ல தாபா என்று சொல்லுங்கள்.",
                                  "ಯಾವ ಸ್ಥಳ? ನೀವು ಇರುವಲ್ಲಿ ಯಾವುದೂ ಕಾಣುತ್ತಿಲ್ಲ. ಸೇರಿಸಲು: ಇಲ್ಲಿ ಒಳ್ಳೆ ಡಾಬಾ ಇದೆ ಎಂದು ಹೇಳಿ."), [], "food_where")
        if r["stars"] is None and r["price"] is None and r["parking"] is None and not r["veg_only"]:
            self.question = {"place": place_id, "ts": time.time()}
            return self.ask_rating(place_id)
        self.question = None
        name = self.guide.places[place_id].name_in(L)
        self.pending = {"what": "rate", "place": place_id, "r": r, "ts": time.time(), "ref": uuid.uuid4().hex[:12], "text": a.get("text", "")}
        q = self._readback(name, r) + _t(L, ". Save it for other drivers?", "। बाकी ड्राइवरों के लिए सेव करूँ?", ". மற்ற டிரைவர்களுக்காக சேமிக்கட்டுமா?", ". ಇತರ ಚಾಲಕರಿಗಾಗಿ ಉಳಿಸಲೇ?")
        return self._reply(q, [AskConfirm(question=q)], "food_confirm")

    def start_add(self, a: dict):
        L = self.L
        lt = self.cp.store.trucks[self.cp.truck_id]
        lat, lng = lt.position()
        known = self.guide.nearest(lat, lng, 0.08)
        r = {k: a.get(k) for k in ("stars", "price", "parking", "veg_only")}
        if r["stars"] is None:
            r["stars"] = 4  # "accha dhaba hai" with no number: they are telling us it is good
        if known is not None:
            name = known.name_in(L)
            self.pending = {"what": "rate", "place": known.id, "r": r, "ts": time.time(), "ref": uuid.uuid4().hex[:12], "text": a.get("text", "")}
            q = _t(L, f"That's {name}, it's on my map. ", f"यह {name} है, मेरे नक्शे में है। ", f"இது {name}, என் வரைபடத்தில் உள்ளது. ", f"ಇದು {name}, ನನ್ನ ನಕ್ಷೆಯಲ್ಲಿದೆ. ")
        else:
            name = a.get("name") or _t(L, "a dhaba", "एक ढाबा", "ஒரு தாபா", "ಒಂದು ಡಾಬಾ")
            self.pending = {"what": "add", "lat": lat, "lng": lng, "name": a.get("name") or "", "r": r, "veg_only": r.get("veg_only"),
                            "ts": time.time(), "ref": uuid.uuid4().hex[:12], "text": a.get("text", "")}
            q = _t(L, f"Add {name} here for other drivers. ", f"यहाँ {name} जोड़ दूँ, बाकी ड्राइवरों के लिए। ", f"மற்ற டிரைவர்களுக்காக இங்கே {name} சேர்க்கட்டுமா. ", f"ಇತರ ಚಾಲಕರಿಗಾಗಿ ಇಲ್ಲಿ {name} ಸೇರಿಸಲೇ. ")
        q += self._readback(_t(L, "Rating", "रेटिंग", "மதிப்பீடு", "ರೇಟಿಂಗ್"), r) + _t(L, ". Save?", "। सेव करूँ?", ". சேமிக்கட்டுமா?", ". ಉಳಿಸಲೇ?")
        return self._reply(q, [AskConfirm(question=q)], "food_confirm")

    def waiting_for(self) -> str | None:
        """For the language model's context."""
        if self.pending_open():
            return "yes or no to saving a food-stop rating for other drivers"
        if self.question_open():
            p = self.guide.places.get(self.question["place"])
            return f"how the food was at {p.name if p else 'the last stop'}: stars out of 5, the meal price, parking (or skip)"
        return None


def _name_in(text: str) -> str:
    """A place name the driver said ("Sharma dhaba", "हरियाणा ढाबा"): the word or two before
    "dhaba"/"hotel", capitalised. Empty when only the word itself was said."""
    m = re.search(r"((?:[A-Za-z\u0900-\u097F\u0B80-\u0BFF\u0C80-\u0CFF]+\s+){1,2})(dhaba|dhabba|hotel|restaurant|ढाबा|होटल|தாபா|ஹோட்டல்|ಡಾಬಾ|ಹೋಟೆಲ್)", text, re.I)
    if not m:
        return ""
    words = [w for w in m.group(1).split() if w.lower() not in {
        "good", "nice", "a", "the", "this", "one", "here", "accha", "achha", "acha", "badhiya", "yahan", "yahaan", "ek", "bahut", "very",
        "अच्छा", "बढ़िया", "यहाँ", "यहां", "एक", "बहुत", "नल्ल", "நல்ல", "இங்கே", "ஒரு", "ಒಳ್ಳೆ", "ಇಲ್ಲಿ", "ಒಂದು", "is", "hai", "है"}]
    if not words:
        return ""
    return " ".join(w[:1].upper() + w[1:] for w in words) + " " + m.group(2)[:1].upper() + m.group(2)[1:]
