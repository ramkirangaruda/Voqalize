"""The co-pilot's conversation logic, with no voice and no model in it.

``CoPilot.handle(text)`` turns one thing the driver (or fleet manager) said into
a ``Reply``: a short line to speak, in the caller's language, and the screen
actions that go with it. The Voqalize brain (``brain.py``) speaks that line; the
text mode (``/api/chat``) returns it as JSON. Both run exactly this code.

Intent matching is deterministic keyword rules in English, Hindi (Devanagari and
romanised) and Tamil. That keeps the demo repeatable and the safety logic
(restriction checks, rerouting) out of a language model's hands. Lines starting
with ``[sensor]`` are not speech: the page sends them for simulated events such as
a lane drift or a new restriction on the route, so the agent can speak up
without being asked.
"""

from __future__ import annotations

import re
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

from voqalize.sdk import Action

from . import geo, hearing
from .actions import (
    AddHazardPin,
    AskConfirm,
    ClearCard,
    ConfirmReport,
    FleetFilter,
    FleetFocus,
    FocusMap,
    MusicControl,
    MusicPrefs,
    PlayMusic,
    SetLanguage,
    ShowRoute,
    ShowWarning,
    TripState,
)
from . import advice as advice_mod
from . import music, places
from .foodtalk import FOOD_WORDS, FoodTalk
from .geo import NODES, TRUCKS, Restriction
from .lang import LANG_NAME, SUPPORTED, detect, num, parse_number
from .retrieval import retrieve
from .store import Store

SENSOR = "[sensor]"


@dataclass
class Reply:
    text: str
    lang: str
    actions: list[Action] = field(default_factory=list)
    intent: str = ""
    # What the understanding step took the words to mean, for logs and the page's trace.
    understood: list[dict] = field(default_factory=list)
    via: str = "rules"  # rules | model | rules-fallback


@dataclass
class Intent:
    """What the driver (or manager) meant, as one of the co-pilot's tools and its
    arguments. The keyword rules and the language model both produce these, and
    ``CoPilot.act`` is the only place they turn into actions."""

    name: str
    args: dict = field(default_factory=dict)
    confidence: float = 0.0
    source: str = "rules"  # rules | rules-repaired | model
    heard: str = ""  # the model's reading of the words, in English, when it gave one

    def as_dict(self) -> dict:
        args = {k: (v.name if hasattr(v, "name") and not isinstance(v, (str, int, float)) else v) for k, v in self.args.items()}
        return {"name": self.name, "args": args, "confidence": round(self.confidence, 2), "source": self.source, "heard": self.heard}


# How sure the co-pilot must be before it acts without asking.
CONFIDENT = 0.7  # at or above: act (a report or "it's gone" still asks, every time)
UNSURE = 0.4  # below: never act; ask "did you mean ...?" or ask to repeat
CONFIRM_TTL_S = 45  # a "did you mean" question is forgotten after this long
PENDING_TTL_S = 90  # a hazard report waiting for "yes" is dropped after this long

# What each tool can do to the world if it was misheard.
#   look:    reads and answers; a wrong guess costs one wrong answer
#   act:     changes this truck's trip or the call (start, reroute, pause, language)
#   share:   changes what every driver sees: asks "did you say ...?" every time
RISK = {
    "start_trip": "act", "reroute": "act", "pause": "act", "resume": "act", "switch_language": "act",
    "set_destination": "act", "hazard_still_there": "act",
    # Music starts another app making sound in the cab: a misheard line must not do that.
    "play_music": "act", "music_control": "act",
    "report_hazard": "share", "hazard_gone": "share",
}
# Replies that end in a question the driver must answer before anything happens.
ASKING = {"confirm_ask", "report_confirm", "report_ask_value", "repeat_ask", "yes_no_ask", "fallback"}


# ─── vocabulary ───────────────────────────────────────────────────────────

KIND_LABEL = {
    "low_clearance": {"en": "low bridge", "hi": "नीचा पुल", "ta": "தாழ்வான பாலம்", "kn": "ಕೆಳ ಸೇತುವೆ"},
    "weight_limit": {"en": "weight limit", "hi": "वज़न सीमा", "ta": "எடை வரம்பு", "kn": "ತೂಕ ಮಿತಿ"},
    "road_closed": {"en": "road closed", "hi": "सड़क बंद", "ta": "சாலை மூடல்", "kn": "ರಸ್ತೆ ಮುಚ್ಚಿದೆ"},
    "no_entry": {"en": "no entry for trucks", "hi": "ट्रकों की नो एंट्री", "ta": "லாரிகளுக்கு நோ என்ட்ரி", "kn": "ಲಾರಿಗಳಿಗೆ ಪ್ರವೇಶವಿಲ್ಲ"},
    "police_check": {"en": "police check", "hi": "पुलिस चेकिंग", "ta": "போலீஸ் சோதனை", "kn": "ಪೊಲೀಸ್ ತಪಾಸಣೆ"},
    "accident": {"en": "accident", "hi": "दुर्घटना", "ta": "விபத்து", "kn": "ಅಪಘಾತ"},
    "pothole": {"en": "potholes", "hi": "गड्ढे", "ta": "பள்ளங்கள்", "kn": "ಗುಂಡಿಗಳು"},
    "construction": {"en": "construction work", "hi": "निर्माण कार्य", "ta": "கட்டுமான பணி", "kn": "ನಿರ್ಮಾಣ ಕಾರ್ಯ"},
    "waterlogging": {"en": "waterlogging", "hi": "जलभराव", "ta": "தண்ணீர் தேக்கம்", "kn": "ನೀರು ನಿಂತಿದೆ"},
    "axle_limit": {"en": "axle load limit", "hi": "एक्सल लोड सीमा", "ta": "அச்சு எடை வரம்பு", "kn": "ಆಕ್ಸಲ್ ಭಾರ ಮಿತಿ"},
    "timed_ban": {"en": "truck ban at this hour", "hi": "इस समय ट्रक बैन", "ta": "இந்த நேரத்தில் லாரி தடை", "kn": "ಈ ಸಮಯದಲ್ಲಿ ಲಾರಿ ನಿಷೇಧ"},
}

ROAD_SPOKEN = {
    "NH44": {"hi": "एन एच चवालीस", "ta": "என் எச் நாற்பத்தி நான்கு", "kn": "ಎನ್ ಎಚ್ ನಲವತ್ತನಾಲ್ಕು"},
    "UER-II": {"hi": "यू ई आर टू", "ta": "யு இ ஆர் டூ"},
    "Dwarka Expressway": {"hi": "द्वारका एक्सप्रेसवे", "ta": "துவாரகா எக்ஸ்பிரஸ்வே"},
    "NH48": {"hi": "एन एच अड़तालीस", "ta": "என் எச் நாற்பத்தி எட்டு", "kn": "ಎನ್ ಎಚ್ ನಲವತ್ತೆಂಟು"},
    "KMP Expressway": {"hi": "के एम पी एक्सप्रेसवे", "ta": "கே எம் பி எக்ஸ்பிரஸ்வே"},
    "Outer Ring Road": {"hi": "आउटर रिंग रोड", "ta": "அவுட்டர் ரிங் ரோடு", "kn": "ಔಟರ್ ರಿಂಗ್ ರೋಡ್"},
    "Ring Road": {"hi": "रिंग रोड", "ta": "ரிங் ரோடு", "kn": "ರಿಂಗ್ ರೋಡ್"},
    "NH9 Rohtak Road": {"hi": "रोहतक रोड", "ta": "ரோதக் ரோடு"},
    "Bahadurgarh link": {"hi": "बहादुरगढ़ लिंक रोड", "ta": "பகதூர்கர் லிங்க் ரோடு"},
    # Bengaluru
    "Hosur Road": {"hi": "होसुर रोड", "ta": "ஓசூர் ரோடு", "kn": "ಹೊಸೂರು ರಸ್ತೆ"},
    "Tumkur Road": {"hi": "तुमकुरु रोड", "ta": "தும்கூரு ரோடு", "kn": "ತುಮಕೂರು ರಸ್ತೆ"},
    "Tumakuru Road": {"hi": "तुमकुरु रोड", "ta": "தும்கூரு ரோடு", "kn": "ತುಮಕೂರು ರಸ್ತೆ"},
    "Mysore Road": {"hi": "मैसूर रोड", "ta": "மைசூரு ரோடு", "kn": "ಮೈಸೂರು ರಸ್ತೆ"},
    "Mysuru Road": {"hi": "मैसूर रोड", "ta": "மைசூரு ரோடு", "kn": "ಮೈಸೂರು ರಸ್ತೆ"},
    "Bellary Road": {"hi": "बेल्लारी रोड", "ta": "பெல்லாரி ரோடு", "kn": "ಬಳ್ಳಾರಿ ರಸ್ತೆ"},
    "NICE Road": {"hi": "नाइस रोड", "ta": "நைஸ் ரோடு", "kn": "ನೈಸ್ ರೋಡ್"},
    "Old Madras Road": {"hi": "ओल्ड मद्रास रोड", "ta": "ஓல்ட் மெட்ராஸ் ரோடு", "kn": "ಓಲ್ಡ್ ಮದ್ರಾಸ್ ರಸ್ತೆ"},
    "Sarjapur Road": {"hi": "सरजापुर रोड", "ta": "சர்ஜாபுர் ரோடு", "kn": "ಸರ್ಜಾಪುರ ರಸ್ತೆ"},
    "Bannerghatta Road": {"hi": "बन्नेरघट्टा रोड", "ta": "பன்னர்கட்டா ரோடு", "kn": "ಬನ್ನೇರುಘಟ್ಟ ರಸ್ತೆ"},
    "Kanakapura Road": {"hi": "कनकपुरा रोड", "ta": "கனகபுரா ரோடு", "kn": "ಕನಕಪುರ ರಸ್ತೆ"},
    "Magadi Road": {"hi": "मागडी रोड", "ta": "மாகடி ரோடு", "kn": "ಮಾಗಡಿ ರಸ್ತೆ"},
    "Whitefield Main Road": {"hi": "व्हाइटफ़ील्ड मेन रोड", "ta": "வொயிட்ஃபீல்ட் மெயின் ரோடு", "kn": "ವೈಟ್‌ಫೀಲ್ಡ್ ಮುಖ್ಯ ರಸ್ತೆ"},
}

PLACE_SPOKEN = {
    "KUN": {"hi": "कुंडली", "ta": "குண்ட்லி"},
    "ALI": {"hi": "अलीपुर", "ta": "அலிபூர்"},
    "MUK": {"hi": "मुकरबा चौक", "ta": "முக்கர்பா சௌக்"},
    "PEE": {"hi": "पीरागढ़ी", "ta": "பீராகடி"},
    "DHK": {"hi": "धौला कुआँ", "ta": "தௌலா குவான்"},
    "MAH": {"hi": "महिपालपुर", "ta": "மஹிபால்பூர்"},
    "GTL": {"hi": "खेड़की दौला टोल", "ta": "கேர்கி தௌலா டோல்"},
    "MAN": {"hi": "मानेसर", "ta": "மானேசர்"},
    "BAW": {"hi": "बवाना", "ta": "பவானா"},
    "MUN": {"hi": "मुंडका", "ta": "முண்ட்கா"},
    "DWK": {"hi": "द्वारका", "ta": "துவாரகா"},
    "BAH": {"hi": "बहादुरगढ़", "ta": "பகதூர்கர்"},
    "ASA": {"hi": "असौधा", "ta": "அசௌதா"},
    "FAR": {"hi": "फ़र्रुख़नगर", "ta": "ஃபரூக்நகர்"},
}

DRIVER_NAMES = {
    "T1": ["gurpreet", "गुरप्रीत", "குர்ப்ரீத்", "ಗುರ್‌ಪ್ರೀತ್", "ಗುರುಪ್ರೀತ್"],
    "T2": ["ramesh", "रमेश", "ரமேஷ்", "ರಮೇಶ್"],
    "T3": ["murugan", "मुरुगन", "முருகன்", "ಮುರುಗನ್"],
    "T4": ["manjunath", "manjunatha", "मंजूनाथ", "மஞ்சுநாத்", "ಮಂಜುನಾಥ್", "ಮಂಜುನಾಥ"],
}


_NH = re.compile(r"^(NH|SH)\s?-?(\d+)\b\s*(.*)$", re.I)
_ROAD_WORD = {"NH": {"hi": "एन एच", "ta": "என் எச்", "kn": "ಎನ್ ಎಚ್"}, "SH": {"hi": "एस एच", "ta": "எஸ் எச்", "kn": "ಎಸ್ ಎಚ್"}}


def road(name: str, lang: str) -> str:
    """A road's name as a voice should say it. Real OpenStreetMap labels look like
    "NH44 Tumkur Road": say the highway number in words and the name from the table."""
    hit = ROAD_SPOKEN.get(name, {}).get(lang)
    if hit or lang == "en":
        return hit or name
    m = _NH.match(name)
    if m:
        kind, number, rest = m.group(1).upper(), int(m.group(2)), m.group(3).strip()
        head = f"{_ROAD_WORD[kind][lang]} {num(number, lang)}"
        return f"{head} {road(rest, lang)}".strip() if rest else head
    return name


def place(key: str, lang: str) -> str:
    """A place's name as a voice should say it. ``key`` is a demo node id, or ``G:<name>`` for
    a built-in place (see nearest_place)."""
    if key.startswith("G:"):
        for p in places.GAZETTEER:
            if p.name == key[2:]:
                return p.spoken(lang)
        return key[2:]
    return PLACE_SPOKEN.get(key, {}).get(lang, NODES[key].name if key in NODES else key)


def label(kind: str, lang: str) -> str:
    return KIND_LABEL.get(kind, {}).get(lang, kind.replace("_", " "))


def nearest_place(lat: float, lng: float) -> str:
    """The closest named place: a demo junction on the hand-drawn network, otherwise the
    nearest built-in town or area (``G:<name>``)."""
    if geo.DATASET == "demo":
        return min(NODES.values(), key=lambda n: geo.haversine_km((lat, lng), n.pos)).id
    best = min(places.GAZETTEER, key=lambda p: geo.haversine_km((lat, lng), (p.lat, p.lng)))
    return f"G:{best.name}"


_INDIC = "\u0900-\u097F\u0B80-\u0BFF\u0C80-\u0CFF\u200c\u200d"


def _has(text: str, words: list[str]) -> bool:
    """True when any of ``words`` is in ``text``. A Latin word must stand alone; an
    Indic word (or stem, like "மூடப்பட்") must start a word, and a short one (three
    letters or less) must be the whole word, so "हा" (yes) is not found inside "यहाँ"
    (here), nor "पुल" (bridge) inside "पुलिस" (police). Spelling variants recognisers mix up
    (ज़/ज, ँ/ं) count as the same."""
    t = hearing.normalize(text)
    for w in words:
        w = hearing.normalize(w)
        if re.fullmatch(r"[a-z' ]+", w):
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t):
                return True
        elif re.fullmatch(r"[^a-z]+", w) and not re.search(r"[0-9?]", w):
            # A short Indic word must stand alone: "पुल" (bridge) is not in "पुलिस" (police).
            tail = r"(?![" + _INDIC + r"])" if len(w) <= 3 else ""
            if re.search(r"(?<![a-z0-9" + _INDIC + r"])" + re.escape(w) + tail, t):
                return True
        elif w in t:
            return True
    return False


# Hazard words, checked in this order (the first match wins).
HAZARD_WORDS: list[tuple[str, list[str]]] = [
    ("weight_limit", [ "ತೂಕ", "ಟನ್","weight", "ton", "tons", "tonne", "tonnes", "टन", "वज़न", "वजन", "भार", "wajan", "vajan", "எடை", "டன்"]),
    ("no_entry", [ "ಪ್ರವೇಶವಿಲ್ಲ", "ನೋ ಎಂಟ್ರಿ","no entry", "नो एंट्री", "प्रवेश निषेध", "entry band", "நோ என்ட்ரி", "நுழைவு இல்லை"]),
    ("low_clearance", [
        "ಸೇತುವೆ", "ಅಂಡರ್‌ಪಾಸ್", "ಅಂಡರ್ ಪಾಸ್", "ಎತ್ತರ", "ಫ್ಲೈಓವರ್",
        "low bridge", "bridge", "underpass", "clearance", "height", "overhead", "flyover",
        "पुल", "अंडरपास", "ऊंचाई", "ऊँचाई", "ऊंचा", "हाइट", "pul", "oonchai", "unchai", "uchai", "height",
        "பாலம்", "உயரம்", "சுரங்கப்பாதை", "அண்டர்பாஸ்", "ஹைட்",
    ]),
    ("road_closed", [ "ಮುಚ್ಚಿದೆ", "ರಸ್ತೆ ಮುಚ್ಚ", "ಬಂದ್", "ಬ್ಲಾಕ್","closed", "blocked", "road block", "बंद", "रास्ता बंद", "sadak band", "rasta band", "மூடப்பட்", "மூடல்", "அடைப்பு", "மூடியிருக்கு"]),
    ("police_check", [ "ಪೊಲೀಸ್", "ತಪಾಸಣೆ", "ಚೆಕ್‌ಪೋಸ್ಟ್", "ಚೆಕ್ ಪೋಸ್ಟ್","police", "checking", "checkpost", "पुलिस", "चेकिंग", "நாக்கா", "போலீஸ்", "சோதனை", "செக்கிங்"]),
    ("accident", [ "ಅಪಘಾತ", "ಆಕ್ಸಿಡೆಂಟ್","accident", "crash", "एक्सीडेंट", "दुर्घटना", "टक्कर", "விபத்து", "ஆக்சிடென்ட்"]),
    ("pothole", [ "ಗುಂಡಿ","pothole", "potholes", "गड्ढा", "गड्ढे", "gaddha", "gadde", "பள்ளம்"]),
    ("construction", [ "ನಿರ್ಮಾಣ", "ಕಾಮಗಾರಿ", "ರಸ್ತೆ ಕೆಲಸ","construction", "road work", "निर्माण", "काम चल", "கட்டுமான", "வேலை நடக்"]),
    ("waterlogging", [ "ನೀರು ನಿಂತ", "ಪ್ರವಾಹ", "ಜಲಾವೃತ","waterlogging", "flooded", "water logging", "जलभराव", "पानी भरा", "paani bhara", "தண்ணீர் தேக்க", "வெள்ளம்"]),
]

QUESTION_WORDS = ["?", "ಇದೆಯಾ", "ಇದೆಯೇ", "ಯಾವುದಾದರೂ", "is there", "any ", "kya", "क्या", "कोई", "koi", "ஏதாவது", "இருக்கா", "உள்ளதா", "இருக்கிறதா"]

W = {
    "start": ["ಪ್ರಯಾಣ ಪ್ರಾರಂಭ", "ಪ್ರಾರಂಭಿಸು", "ಶುರು", "ಹೊರಡು", "ಹೊರಡೋಣ", "ಹೋಗೋಣ", "ದಾರಿ","start", "begin", "navigate", "let's go", "lets go", "go to", "route", "शुरू", "चलो", "चलें", "रास्ता", "रूट", "shuru", "chalo", "raasta", "rasta", "தொடங்கு", "ஆரம்பி", "போகலாம்", "வழி", "ரூட்"],
    "ahead": ["ಮುಂದೆ", "ಮುಂದಿನ", "ದಾರಿಯಲ್ಲಿ","ahead", "next", "coming up", "on the way", "on my route", "आगे", "रास्ते में", "aage", "raaste", "raste", "முன்னால்", "அடுத்து", "வழியில்"],
    "far": ["ಎಷ್ಟು ದೂರ", "ದೂರ", "ತಲುಪ", "ಎಷ್ಟು ಹೊತ್ತು", "ಯಾವಾಗ","how far", "distance", "eta", "how long", "remaining", "reach", "कितना", "कितनी", "दूर", "कब", "पहुँच", "पहुंच", "kitna", "kitni", "door", "kab", "pahunch", "எவ்வளவு", "தூரம்", "எப்போது", "நேரம்"],
    "reroute": ["ಬೇರೆ ದಾರಿ", "ಇನ್ನೊಂದು ದಾರಿ", "ದಾರಿ ಬದಲಿಸು", "ಪರ್ಯಾಯ ದಾರಿ","another route", "other route", "different route", "reroute", "alternate", "दूसरा रास्ता", "दूसरा रूट", "doosra", "dusra", "வேறு வழி", "மாற்று வழி"],
    "pause": ["ನಿಲ್ಲಿಸು", "ನಿಲ್ಲಿಸಿ", "ನಿಲ್ಲು","stop", "pause", "wait", "रुको", "रोको", "ruko", "roko", "நிறுத்து", "நில்லு"],
    "resume": ["ಮುಂದುವರಿಸು", "ಮುಂದುವರೆ", "ಮತ್ತೆ ಹೊರಡು","resume", "continue", "carry on", "आगे बढ़ो", "चलते रहो", "chalte raho", "தொடரு", "தொடர்ந்து"],
    "yes": ["ಹೌದು", "ಸರಿ", "ಹೂಂ", "ಉಳಿಸು", "ಓಕೆ","yes", "yeah", "yep", "ok", "okay", "sure", "save", "correct", "haan", "han", "ha", "hanji", "sahi", "theek", "thik", "हाँ", "हां", "हा", "जी", "ठीक", "सही", "सेव", "ஆம்", "ஆமா", "சரி", "சேவ்", "ஓகே"],
    "no": ["ಇಲ್ಲ", "ಬೇಡ", "ತಪ್ಪು", "ರದ್ದು","no", "nope", "cancel", "don't", "dont", "wrong", "nahi", "nahin", "mat", "galat", "नहीं", "नही", "ना", "मत", "गलत", "இல்லை", "வேண்டாம்", "தவறு", "கேன்சல்"],
    "help": ["ಸಹಾಯ","help", "what can you", "madad", "मदद", "क्या कर सकते", "உதவி"],
    "summary": ["ಸಾರಾಂಶ", "ಸಮ್ಮರಿ", "ಇಂದಿನ", "ಈ ವಾರ", "ಸ್ಥಿತಿ","summary", "overview", "report", "today", "this week", "how is", "how's", "status", "सारांश", "रिपोर्ट", "हाल", "आज", "हफ्ते", "हफ़्ते", "सारा", "saransh", "aaj", "சுருக்கம்", "அறிக்கை", "நிலை", "இன்று"],
    "warnings": ["ಎಚ್ಚರಿಕೆ", "ವಾರ್ನಿಂಗ್","warning", "warnings", "violation", "violations", "alert", "alerts", "unsafe", "चेतावनी", "वार्निंग", "गलती", "warning", "எச்சரிக்கை", "வார்னிங்"],
    "fuel": ["ಡೀಸೆಲ್", "ಇಂಧನ", "ಖರ್ಚು","fuel", "diesel", "cost", "spend", "डीजल", "डीज़ल", "ईंधन", "खर्च", "kharcha", "டீசல்", "எரிபொருள்", "செலவு"],
    "distance": ["ಕಿಲೋಮೀಟರ್", "ದೂರ ಓಡಿ","distance", "km", "kilometre", "kilometer", "how much did", "दूरी", "किलोमीटर", "चले", "தூரம்", "கிலோமீட்டர்"],
    "reports": ["ಚಾಲಕರ ವರದಿ", "ವರದಿಗಳು", "ವರದಿ ಮಾಡಿದ್ದಾರೆ", "ಅಪಾಯ", "ನಿರ್ಬಂಧ","reported", "reports", "drivers report", "driver report", "ड्राइवरों ने", "ड्राइवर ने", "डराइवर", "டிரைவர்கள்", "டிரைவர் புகார்", "hazard", "hazards", "restriction", "restrictions", "रिपोर्ट किया", "खतरे", "ख़तरे", "पाबंदी", "புகார்", "ஆபத்து"],
    "where": ["ಎಲ್ಲಿ", "ಸ್ಥಳ","where", "location", "live", "कहाँ", "कहां", "kahan", "எங்கே", "இருப்பிடம்"],
    "all": ["ಎಲ್ಲಾ", "ಎಲ್ಲವನ್ನೂ","show all", "everyone", "all trucks", "reset", "सब दिखाओ", "सारे ट्रक", "எல்லா", "அனைத்து"],
}

# The fleet desk asking about stops near bars and liquor shops, or advice drivers ignored.
STOP_WORDS = ["bar", "bars", "liquor", "wine shop", "wine shops", "alcohol", "drinking", "stopped", "stops", "ignored", "advice",
              "शराब", "दारू", "ठेका", "रुका", "रुके", "सलाह", "மதுக்கடை", "நின்ற", "அறிவுரை",
              "ಬಾರ್", "ಮದ್ಯ", "ನಿಲ್ಲಿಸಿ", "ನಿಂತ", "ಸಲಹೆ"]

# Start words that mean start on their own (the rest of W["start"] only hint at it).
START_STRONG = ["ಪ್ರಯಾಣ ಪ್ರಾರಂಭ", "ಪ್ರಾರಂಭಿಸು", "ಶುರು", "ಹೊರಡು", "ಹೊರಡೋಣ", "start", "begin", "let's go", "lets go", "शुरू", "चलो", "चलें", "shuru", "chalo", "தொடங்கு", "ஆரம்பி", "போகலாம்"]

SMALL = {
    "greet": ["ನಮಸ್ಕಾರ", "ಹಲೋ", "ಹಾಯ್", "ಶುಭೋದಯ", "ಶುಭ ಸಂಜೆ","hello", "hi", "hey", "hallo", "hullo", "good morning", "good afternoon", "good evening", "namaste", "namaskar", "namaskaar", "ram ram", "sat sri akal", "jai hind", "salaam", "salam", "vanakkam",
              "नमस्ते", "नमस्कार", "नमस्कर", "नमसते", "नमस्त", "प्रणाम", "आदाब", "हेलो", "हैलो", "हलो", "हेल्लो", "हैल्लो", "हाय", "राम राम", "सत श्री अकाल", "जय हिंद", "सलाम", "गुड मॉर्निंग", "गुड इवनिंग", "गुड मॉर्निंग",
              "வணக்கம்", "ஹலோ", "ஹாய்", "குட் மார்னிங்", "குட் ஈவினிங்"],
    "hear": ["ಕೇಳಿಸುತ್ತಾ", "ಕೇಳಿಸುತ್ತಿದೆಯಾ", "ಕೇಳಿಸುತ್ತಿದೆ", "ಅರ್ಥವಾಗುತ್ತಾ", "ಅರ್ಥವಾಗುತ್ತಿದೆಯಾ", "ಇದ್ದೀರಾ","can you hear", "hear me", "do you understand", "can you understand", "understand me", "samajh aa raha", "samajh raha", "samajh rahe", "samajh sakte", "sun sakte", "are you there", "are you listening", "are you with me", "is anyone there", "testing", "mic check", "sunai", "sunayi", "sun rahe", "sun rahi", "sun raha", "awaaz", "awaz",
             "सुनाई", "समझ आ रहा", "समझ आ रही", "समझ में आ रहा", "समझ पा रहे", "समझ पा रही", "समझ रहे", "समझ रही", "समझ सकते", "समझ सकती", "समझते हो", "समझते हैं", "समझ आता", "समझता है", "समझती है", "सुन रहे", "सुन रही", "सुन रहा", "सुन पा", "सुन सकते", "सुन सकती", "सुन सकता", "सुन लो", "सुनिए", "सुन भी", "आवाज़", "आवाज", "कोई है", "आप वहाँ", "आप वहां", "टेस्टिंग", "सुनो",
             "புரியுதா", "புரிகிறதா", "புரிஞ்சுதா", "புரிந்து கொள்ள", "கேட்கிறதா", "கேக்குதா", "கேட்குதா", "கேட்குதா", "கேக்கிறதா", "இருக்கீங்களா", "இருக்கிறீர்களா", "குரல் கேட்", "டெஸ்டிங்"],
    "thanks": ["ಧನ್ಯವಾದ", "ಥ್ಯಾಂಕ್ಸ್", "ಥ್ಯಾಂಕ್ ಯು","thank", "thanks", "thank you", "dhanyavad", "dhanyavaad", "shukriya", "shukria", "धन्यवाद", "शुक्रिया", "थैंक", "थैंक्स", "आभार", "நன்றி", "நன்றிங்க", "தேங்க்ஸ்"],
    "bye": ["ಬೈ", "ಗುಡ್ ನೈಟ್", "ಮತ್ತೆ ಸಿಗೋಣ","bye", "goodbye", "good night", "see you", "alvida", "chalta hu", "chalta hoon", "रखता हूँ", "रखता हूं", "अलविदा", "फिर मिलते", "गुड नाइट", "शुभ रात्रि", "बाय", "பை", "குட் நைட்", "போய்ட்டு வரேன்", "பிறகு பார்க்கலாம்"],
    "who": ["ನೀನು ಯಾರು", "ನೀವು ಯಾರು", "ನಿಮ್ಮ ಹೆಸರು","who are you", "your name", "what are you", "what is your name", "tum kaun", "aap kaun", "tumhara naam", "aapka naam", "तुम कौन", "आप कौन", "तुम्हारा नाम", "आपका नाम", "तू कौन", "நீ யார்", "நீங்க யார்", "உன் பெயர்", "உங்கள் பெயர்", "நீங்கள் யார்"],
    "howru": ["ಹೇಗಿದ್ದೀರಿ", "ಹೇಗಿದ್ದೀಯ","how are you", "how r you", "kaise ho", "kaise hain", "kaisa hai", "aap kaise", "क्या हाल", "कैसे हो", "कैसे हैं", "कैसी हो", "कैसा है", "नमस्ते कैसे", "எப்படி இருக்கீங்க", "எப்படி இருக்க", "நலமா", "சௌக்கியமா"],
    "ack": ["ಓಕೆ", "ಆಯ್ತು", "ಅರ್ಥವಾಯ್ತು","ok", "okay", "alright", "got it", "fine", "accha", "achha", "theek hai", "thik hai", "ठीक है", "अच्छा", "ठीक", "बढ़िया", "समझ गया", "समझ गयी", "சரி", "ஓகே", "புரிந்தது", "சரிங்க"],
    "whereami": ["ನಾನು ಎಲ್ಲಿದ್ದೇನೆ", "ನನ್ನ ಸ್ಥಳ","where am i", "my location", "mein kahan", "main kahan", "mai kahan", "मैं कहाँ", "मैं कहां", "मै कहाँ", "मै कहां", "मेरी लोकेशन", "मेरी जगह", "நான் எங்கே", "என் இடம்", "என் இருப்பிடம்"],
    "offtopic": ["ಹವಾಮಾನ", "ಹಾಡು", "ಜೋಕ್", "ಸುದ್ದಿ", "ಕ್ರಿಕೆಟ್", "ಸಿನಿಮಾ","weather", "music", "song", "joke", "news", "cricket", "movie", "mausam", "gaana", "gana", "चुटकुला", "मौसम", "गाना", "गाने", "संगीत", "समाचार", "खबर", "क्रिकेट", "फिल्म", "வானிலை", "பாட்டு", "பாடல்", "ஜோக்", "செய்தி"],
    "tired": ["ನಿದ್ದೆ", "ಸುಸ್ತು", "ದಣಿವು","sleepy", "tired", "neend", "thak", "नींद", "थक", "सुस्त", "தூக்கம்", "களைப்பு", "சோர்வு"],
}

REPORTED_WORDS = [
    "ವರದಿಯಾಗಿದೆ", "ವರದಿಯಾದ", "ವರದಿ ಮಾಡಿದ್ದಾರೆ", "ಯಾವ ವರದಿ", "ಚಾಲಕರು ಏನು ಹೇಳಿದ್ದಾರೆ", "ಯಾರಾದರೂ ಹೇಳಿದ್ದಾರಾ",
    "has been reported", "have been reported", "been reported", "reported on", "reports on", "reports ahead", "any reports", "what reports", "reports on my route",
    "what did drivers", "what do drivers", "drivers say", "drivers reported", "driver reports",
    "रिपोर्ट हुआ", "रिपोर्ट हुई", "रिपोर्ट किया गया", "क्या रिपोर्ट", "कोई रिपोर्ट", "रिपोर्ट्स", "रिपोर्ट बताओ", "ड्राइवरों ने", "ड्राइवर ने क्या", "किसी ने बताया", "क्या बताया गया",
    "என்ன புகார்", "புகார்கள்", "ரிப்போர்ட்ஸ்", "ரிப்போர்ட் ஆகி", "டிரைவர்கள் என்ன", "யாராவது சொன்னாங்களா",
]
STILL_THERE = ["ಇನ್ನೂ ಇದೆ", "ಈಗಲೂ ಇದೆ", "ಅಲ್ಲೇ ಇದೆ", "still there", "still here", "it is there", "it's there", "yes it is there", "अभी भी है", "अब भी है", "वहीं है", "वो है", "இன்னும் இருக்கு", "இன்னும் உள்ளது", "இன்னும் இருக்கிறது"]
GONE = ["ಹೋಗಿದೆ", "ಈಗ ಇಲ್ಲ", "ಇನ್ನು ಇಲ್ಲ", "ತೆಗೆದಿದ್ದಾರೆ", "it's gone", "its gone", "is gone", "not there", "no longer", "removed", "cleared", "not anymore", "nahi hai", "अब नहीं", "हट गया", "हट गई", "हटा दिया", "ख़त्म हो गया", "खत्म हो गया", "वहाँ नहीं", "वहां नहीं", "இப்போ இல்ல", "இப்போது இல்லை", "இல்லை இப்போ", "நீக்கப்பட்டது", "போயிடுச்சு"]

LANG_SWITCH = {
    "hi": ["hindi", "हिंदी", "हिन्दी", "இந்தி", "ஹிந்தி", "ಹಿಂದಿ"],
    "ta": ["tamil", "तमिल", "தமிழ", "ತಮಿಳು"],
    "en": ["english", "अंग्रेज़ी", "अंग्रेजी", "इंग्लिश", "ஆங்கிலம்", "இங்கிலீஷ்", "ಇಂಗ್ಲಿಷ್"],
    "kn": ["kannada", "कन्नड़", "कन्नड", "கன்னடம்", "ಕನ್ನಡ"],
}


# Street-photo signs (app/signs.py): what each kind of sign is called, and how a driver says the
# sign is there or not. Plain "ok" is left out of the yes words on purpose: drivers say "ok" to
# acknowledge an alert, and that must not confirm a sign.
SIGN_LABEL = {
    "low_clearance": {"en": "height limit", "hi": "ऊँचाई सीमा", "ta": "உயர வரம்பு", "kn": "ಎತ್ತರ ಮಿತಿ"},
    "weight_limit": {"en": "weight limit", "hi": "वज़न सीमा", "ta": "எடை வரம்பு", "kn": "ತೂಕ ಮಿತಿ"},
    "axle_limit": {"en": "axle load limit", "hi": "एक्सल भार सीमा", "ta": "அச்சு எடை வரம்பு", "kn": "ಆಕ್ಸಲ್ ತೂಕ ಮಿತಿ"},
    "no_entry": {"en": "no trucks", "hi": "ट्रक प्रवेश निषेध", "ta": "லாரிகளுக்கு அனுமதி இல்லை", "kn": "ಲಾರಿಗಳಿಗೆ ಪ್ರವೇಶವಿಲ್ಲ"},
}
SIGN_YES = STILL_THERE + [
    "yes", "yeah", "yep", "sign is there", "there is a sign", "board is there", "yes there is", "it is",
    "haan", "han", "hanji", "हाँ", "हां", "बोर्ड है", "बोर्ड लगा है", "लगा है",
    "ஆம்", "ஆமா", "பலகை இருக்கு", "இருக்கு",
    "ಹೌದು", "ಫಲಕ ಇದೆ", "ಬೋರ್ಡ್ ಇದೆ", "ಇದೆ",
]
SIGN_NO = [w for w in GONE + W["no"] if w not in ("ना", "मत", "mat")] + [
    "no sign", "no board", "there is no", "there's no", "बोर्ड नहीं", "कोई बोर्ड नहीं", "नहीं है",
    "பலகை இல்லை", "இல்ல", "ಫಲಕ ಇಲ್ಲ", "ಬೋರ್ಡ್ ಇಲ್ಲ",
]
DONT_KNOW = ["don't know", "dont know", "not sure", "can't see", "cant see", "pata nahi", "पता नहीं", "दिखा नहीं", "தெரியல", "தெரியவில்லை", "ಗೊತ್ತಿಲ್ಲ", "ಕಾಣಲಿಲ್ಲ"]


def sign_label(kind: str, lang: str) -> str:
    return SIGN_LABEL.get(kind, {}).get(lang) or SIGN_LABEL.get(kind, {}).get("en") or kind.replace("_", " ")


def _t(lang: str, en: str, hi: str, ta: str, kn: str | None = None) -> str:
    return {"en": en, "hi": hi, "ta": ta, "kn": kn if kn is not None else en}.get(lang, en)


# ─── destinations ─────────────────────────────────────────────────────────

_TAIL = r"(?:\s+(?:please|now|sir|bhai|ji|only|today|okay|ok))*[\s.!?।]*$"
DEST_PATTERNS = [
    # English
    re.compile(r"(?:change|set|switch)\s+(?:the\s+)?(?:my\s+)?(?:destination|route|trip)\s+(?:to|as)\s+(?P<p>.+?)" + _TAIL, re.I),
    re.compile(r"(?:destination|dest)\s*(?:is|to|:)?\s+(?P<p>.+?)" + _TAIL, re.I),
    re.compile(r"(?:(?:i\s+)?(?:want|need|have|has)\s+to\s+)?(?:go|going|drive|driving|head|heading|travel|navigate|route|take\s+me|reach|get\s+to)\s+(?:me\s+)?(?:to|towards|for|in)\s+(?P<p>.+?)" + _TAIL, re.I),
    re.compile(r"(?:navigate|directions?)\s+(?P<p>[a-z][a-z .'-]+?)" + _TAIL, re.I),
    # Hindi, in Devanagari and as typed in Latin letters
    re.compile(r"(?:मंज़िल|मंजिल|डेस्टिनेशन)\s*(?:बदलकर|बदल के|बदलो|है)?\s*(?P<p>[^\s].*?)" + _TAIL),
    re.compile(r"(?P<p>.+?)\s*(?:की तरफ़?|की ओर|के लिए|तक|को|पर)?\s*(?:जाना है|जाना हैं|जाना चाहता हूँ|जाना चाहता हूं|जाना चाहता|चलना है|चलो|चलें|चलिए|जाओ|जाइए|जाइये|जाएँ|जाएं|ले चलो|ले चलिए|पहुँचना है|पहुंचना है|का रास्ता|का रूट)" + _TAIL),
    re.compile(r"(?P<p>[a-z][a-z .'-]+?)\s+(?:jana hai|jaana hai|jana he|chalo|chalna hai|jao|le chalo|ka rasta|ka raasta)" + _TAIL, re.I),
    # Tamil
    re.compile(r"(?:இலக்கு|டெஸ்டினேஷன்)\s*(?:மாற்று|என்ன|:)?\s*(?P<p>[^\s].*?)" + _TAIL),
    re.compile(r"(?P<p>.+?)\s*(?:க்கு|ற்கு|கு|ஐ)?\s*(?:போகணும்|போகனும்|போக வேண்டும்|போகவேண்டும்|போகணும்|செல்ல வேண்டும்|செல்லவேண்டும்|போகலாம்|போங்க|போ|செல்|வழி காட்டு|வழி சொல்லு)" + _TAIL),
    # Kannada
    re.compile(r"(?:ಗಮ್ಯಸ್ಥಾನ|ಡೆಸ್ಟಿನೇಶನ್)\s*(?:ಬದಲಿಸು|ಬದಲಾಯಿಸು|:)?\s*(?P<p>[^\s].*?)" + _TAIL),
    re.compile(r"(?P<p>.+?)\s*(?:ಗೆ|ಕ್ಕೆ|ಕಡೆಗೆ|ಕಡೆ|ತನಕ)?\s*(?:ಹೋಗಬೇಕು|ಹೋಗ್ಬೇಕು|ಹೋಗೋಣ|ಹೋಗು|ಹೋಗಿ|ಹೋಗಲು|ಚಲಿಸು|ದಾರಿ ತೋರಿಸು|ದಾರಿ ಹೇಳು|ದಾರಿ ಬೇಕು)" + _TAIL),
]
# When the sentence has a place we know and one of these, it is a request to go there.
GO_CUES = [
    "go to", "going to", "take me", "navigate", "drive to", "head to", "heading to", "destination", "route to", "reach", "towards", "directions",
    "जाना", "जाओ", "जाइए", "चलो", "चलें", "चलना", "ले चल", "पहुँच", "पहुंच", "मंज़िल", "मंजिल", "तरफ", "jana", "jaana", "chalo", "jao",
    "போக", "போ", "செல்ல", "செல்", "இலக்கு", "வழி", "போகலாம்",
    "ಹೋಗ", "ದಾರಿ", "ಗಮ್ಯ", "ಚಲಿಸ", "ಕಡೆ",
]
# Words that mean "a different route" or "start", not a place; never a destination by themselves.
NOT_PLACES = {
    "start", "trip", "route", "another", "other", "different", "alternate", "reroute", "the", "my", "a", "it", "there", "here", "home",
    "रास्ता", "रूट", "सफ़र", "सफर", "दूसरा", "बदलो", "वहाँ", "वहां", "यहाँ", "यहां", "घर",
    "வழி", "பயணம்", "வேறு", "மாற்று", "அங்கே", "இங்கே", "வீடு",
    "ದಾರಿ", "ಪ್ರಯಾಣ", "ಬೇರೆ", "ಅಲ್ಲಿ", "ಇಲ್ಲಿ", "ಮನೆ",
}


def parse_destination(text: str) -> tuple[str | None, bool]:
    """Read a request to go somewhere. Returns (place words, certain).

    ``certain`` is True when the sentence has the shape of a destination ("take me to X",
    "X जाना है"), even if X is a place we don't know. When it only mentions a place we know
    alongside a go-word, the phrase is the whole sentence and ``certain`` is False.
    """
    t = " ".join(text.split())
    for pat in DEST_PATTERNS:
        m = pat.search(t)
        if m:
            p = m.group("p").strip(" ,.!?।")
            p = re.sub(r"^(?:the|to|towards|at|in|को|के|की|ಗೆ)\s+", "", p, flags=re.I).strip()
            if p and p.lower() not in NOT_PLACES and len(p) >= 2 and not set(p.lower().split()) <= NOT_PLACES:
                return p, True
    if _has(t, GO_CUES) and places.builtin_search(t, 1):
        return t, False
    return None, False


class CoPilot:
    """One caller's conversation. Holds only what this conversation needs (the
    language, a report waiting for a yes); everything shared lives in the store."""

    def __init__(self, store: Store, role: str = "driver", truck_id: str = "T2", lang: str | None = None) -> None:
        self.store = store
        self.role = "manager" if role == "manager" else "driver"
        self.truck_id = truck_id if truck_id in TRUCKS else ("T2" if "T2" in TRUCKS else next(iter(TRUCKS)))
        self.lang = lang if lang in SUPPORTED else (TRUCKS[self.truck_id].lang if self.role == "driver" else "en")
        self.pending: dict | None = None
        self.last_warning: str | None = None
        self.misses = 0
        self.last_approach: str | None = None
        # The unverified street-photo sign we last asked about: {"id", "kind", "ts", "await_value"}.
        self.last_sign: dict | None = None
        # Food stops: "where to eat?", the meal suggestion, rating a stop (app/foodtalk.py).
        self.foodtalk = FoodTalk(self)
        self.clock = time.monotonic
        # A "did you mean ...?" question waiting for yes or no: {"intent": Intent, "at": t}.
        self.awaiting: dict | None = None
        self.history: deque[tuple[str, str]] = deque(maxlen=8)
        # The station this conversation last started: {"station": id, "at": t}. A short "skip"
        # or "something else" soon after is about the music (app/music.py).
        self.music_now: dict | None = None
        self.music_hour = music.local_hour  # the driver's local hour (tests set it)
        self.last_bot = ""
        self.last_bot_at = -1e9
        self._lang_streak: tuple[str, int] = (self.lang, 0)

    # ─── entry points ─────────────────────────────────────────────────

    def greet(self) -> Reply:
        reply = self._greet()
        self.last_bot, self.last_bot_at = reply.text, self.clock()  # so its echo is recognised
        return reply

    def _greet(self) -> Reply:
        L = self.lang
        if self.role == "manager":
            return Reply(
                _t(
                    L,
                    "Fleet desk here. Ask me for today's summary, warnings, fuel, or where a truck is.",
                    "फ़्लीट डेस्क। आज का सारांश, चेतावनी, डीज़ल या किसी ट्रक की जगह पूछिए।",
                    "ஃப்ளீட் டெஸ்க். இன்றைய சுருக்கம், எச்சரிக்கைகள், டீசல், அல்லது லாரி எங்கே என்று கேளுங்கள்.", "ಫ್ಲೀಟ್ ಡೆಸ್ಕ್. ಇಂದಿನ ಸಾರಾಂಶ, ಎಚ್ಚರಿಕೆಗಳು, ಡೀಸೆಲ್ ಅಥವಾ ಲಾರಿ ಎಲ್ಲಿದೆ ಎಂದು ಕೇಳಿ.",
                ),
                L,
                intent="greet",
            )
        t = TRUCKS[self.truck_id]
        first = t.driver.split()[0]
        return Reply(
            _t(
                L,
                f"Namaste {first}. I'm your co-pilot. Say start trip, what's ahead, or report a hazard.",
                f"नमस्ते {self._hi_name(first)} जी। मैं आपका को-पायलट हूँ। बोलिए, सफ़र शुरू करो, आगे क्या है, या कोई ख़तरा बताइए।",
                f"வணக்கம் {self._ta_name(first)}. நான் உங்கள் கோ-பைலட். பயணம் தொடங்கு, முன்னால் என்ன, அல்லது ஆபத்தை சொல்லுங்கள்.", f"ನಮಸ್ಕಾರ {self._kn_name(first)}. ನಾನು ನಿಮ್ಮ ಕೋ-ಪೈಲಟ್. ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸು, ಮುಂದೆ ಏನಿದೆ, ಅಥವಾ ಅಪಾಯ ವರದಿ ಮಾಡಿ ಎಂದು ಹೇಳಿ.",
            ),
            L,
            [SetLanguage(lang=L)],
            intent="greet",
        )

    def handle(self, text: str, heard_lang: str = "") -> Reply:
        """One turn with the keyword rules alone: no network, no model. The voice brain
        and ``/api/chat`` go through ``understand.respond`` instead, which asks a language
        model first and falls back to exactly this."""
        text = (text or "").strip()
        if text.lower().startswith(SENSOR):
            return self._sensor(text[len(SENSOR):].strip())
        heard = self.prepare(text, heard_lang)
        if heard is not None:
            return heard
        return self.finish(text, [self.classify(text)])

    def prepare(self, text: str, heard_lang: str = "") -> Reply | None:
        """Drop what nobody said (noise, the agent's own echo) and settle the reply
        language. Returns a silent reply for junk, otherwise None."""
        now = self.clock()
        if hearing.is_noise(text):
            return Reply("", self.lang, [], "noise")
        if hearing.is_echo(text, self.last_bot, now - self.last_bot_at):
            return Reply("", self.lang, [], "echo")
        self.lang = self._pick_lang(text, heard_lang)
        return None

    def finish(self, text: str, intents: list["Intent"]) -> Reply:
        """Act on what the driver meant (one or two intents, in order) and keep the
        conversation's bookkeeping. A step that needs a yes first stops the chain."""
        asked_before = self.awaiting is not None
        replies: list[Reply] = []
        for it in intents[:2]:
            r = self.act(it)
            replies.append(r)
            if r.intent in ASKING:
                break
        reply = replies[0]
        if len(replies) > 1:
            reply = Reply(
                " ".join(r.text for r in replies if r.text),
                replies[-1].lang,
                [a for r in replies for a in r.actions],
                "+".join(r.intent for r in replies),
            )
        if asked_before and self.awaiting is None and not any(isinstance(a, (ConfirmReport, AskConfirm, ClearCard)) for a in reply.actions):
            reply.actions.append(ClearCard())  # the yes/no card from the last question is done with
        reply.understood = [it.as_dict() for it in intents[:2]]
        if reply.intent != "fallback":
            self.misses = 0
        self.history.append(("driver" if self.role == "driver" else "manager", text))
        if reply.text:
            self.history.append(("saathi", reply.text))
            self.last_bot, self.last_bot_at = reply.text, self.clock()
        return reply

    # ─── language ─────────────────────────────────────────────────────

    def _pick_lang(self, text: str, heard: str) -> str:
        """The reply language. A turn in another language moves it only on evidence:
        two words or more in that language's own script, a romanised sentence of three
        words or more, or two turns in a row. Cab noise is often
        heard as a word or two of some other language, and the co-pilot should not
        start answering a Hindi driver in Tamil because of it."""
        heard = (heard or "").split("-")[0].lower()
        guess = detect(text, self.lang)
        n = len(text.split())
        if guess in ("hi", "ta", "kn"):
            pass  # script is the strongest evidence; trust it over the recogniser's tag
        elif heard in SUPPORTED:
            guess = heard
        elif guess == "en" and n <= 2:
            # One short English word ("ok", "yes") should not flip a Hindi call to English.
            guess = self.lang
        if guess == self.lang:
            self._lang_streak = (guess, 0)
            return guess
        prev, count = self._lang_streak
        count = count + 1 if prev == guess else 1
        self._lang_streak = (guess, count)
        # A sentence in another script is real evidence; a lone word is not, nor is a short
        # romanised line (the recogniser's own guess can come from noise).
        needed = 2 if guess in ("hi", "ta", "kn") and detect(text, "") == guess else 3
        return guess if (n >= needed or count >= 2) else self.lang

    @staticmethod
    def _hi_name(first: str) -> str:
        return {"Gurpreet": "गुरप्रीत", "Ramesh": "रमेश", "Murugan": "मुरुगन", "Manjunath": "मंजूनाथ"}.get(first, first)

    @staticmethod
    def _kn_name(first: str) -> str:
        return {"Gurpreet": "ಗುರ್‌ಪ್ರೀತ್", "Ramesh": "ರಮೇಶ್", "Murugan": "ಮುರುಗನ್", "Manjunath": "ಮಂಜುನಾಥ್"}.get(first, first)

    @staticmethod
    def _ta_name(first: str) -> str:
        return {"Gurpreet": "குர்ப்ரீத்", "Ramesh": "ரமேஷ்", "Murugan": "முருகன்", "Manjunath": "மஞ்சுநாத்"}.get(first, first)

    # ─── understanding: words to intents (keyword rules) ─────────────

    def classify(self, text: str) -> Intent:
        """The keyword rules' reading of one line, with no side effects. The line is
        also read with common mishearings repaired (see ``hearing.repair``); when that
        reading differs ("re route" is reroute, not "route" = start), it wins but is
        marked unsure, so anything it would change is asked about first."""
        it = self._classify(text)
        fixed = hearing.repair(text)
        if fixed != hearing.normalize(text) and it.name not in ("yes", "no", "report_value"):
            again = self._classify(fixed)
            if again.name != "unknown" and again.name != it.name:
                again.confidence = min(again.confidence, 0.55)
                again.source = "rules-repaired"
                again.heard = fixed
                return again
        return it

    def _classify(self, text: str) -> Intent:
        for code, words in LANG_SWITCH.items():
            if _has(text, words) and re.search(r"(speak|talk|bolo|बोलो|बात|में|mein|switch|change|பேசு|பேசுங்க|ல்|ಮಾತಾಡ|ಮಾತನಾಡ|ದಲ್ಲಿ)", text.lower()):
                return Intent("switch_language", {"lang": code}, 0.85)
        return self._classify_manager(text) if self.role == "manager" else self._classify_driver(text)

    def _classify_driver(self, text: str) -> Intent:
        n = len(text.split())
        sure = 0.9 if n <= 3 else 0.85
        self._expire()
        if self.awaiting or self.pending or self.foodtalk.pending_open():
            if _has(text, W["no"]):
                return Intent("no", {}, sure)
            if self.pending and self.pending.get("value") is None and self.pending["kind"] in ("low_clearance", "weight_limit"):
                v = parse_number(text)
                if v is None:
                    v = parse_number(hearing.repair(text))
                if v is not None:
                    return Intent("report_value", {"value": v}, sure)
            if _has(text, W["yes"]):
                return Intent("yes", {}, sure)
        if self._sign_question_open() and self._is_sign_answer(text):
            return Intent("sign_answer", {"text": text}, sure)
        heard_music = music.classify(text, self._music_active())
        if heard_music is not None:
            name, args, conf = heard_music
            return Intent(name, args, conf)
        phrase, certain = parse_destination(text)
        if phrase:
            lt = self.store.trucks[self.truck_id]
            found = places.best(phrase, self.lang, lt.position())
            if found is not None:
                return Intent("set_destination", {"place": found, "phrase": phrase, "certain": certain}, 0.85 if certain else 0.7)
            if certain:
                return Intent("destination_unknown", {"phrase": phrase}, 0.8)
        kind = self._hazard_kind(text)
        is_question = _has(text, QUESTION_WORDS)
        food = self.foodtalk.classify(text, is_question, kind)
        if food is not None:
            return food
        if self.last_approach and _has(text, STILL_THERE):
            return Intent("hazard_still_there", {}, 0.85)
        if self.last_approach and _has(text, GONE):
            return Intent("hazard_gone", {}, 0.85)
        if _has(text, REPORTED_WORDS):
            return Intent("reported_hazards", {"kind": kind, "text": text}, 0.85)
        if kind and not is_question:
            value = parse_number(text) if kind in ("low_clearance", "weight_limit") else None
            return Intent("report_hazard", {"kind": kind, "value": value, "text": text}, 0.85)
        if _has(text, W["help"]):
            return Intent("help", {}, 0.85)
        if _has(text, W["reroute"]):
            return Intent("reroute", {}, 0.85)
        if _has(text, W["pause"]):
            return Intent("pause", {}, 0.85)
        if _has(text, W["resume"]):
            return Intent("resume", {}, 0.85)
        if _has(text, W["far"]) and not _has(text, ["start", "शुरू", "தொடங்கு"]):
            return Intent("how_far", {}, 0.85)
        if _has(text, W["ahead"]) or (kind and is_question):
            return Intent("whats_ahead", {"kind": kind}, 0.85)
        if _has(text, W["start"]):
            # "route" or "rasta" alone is a weak cue (it is also in "another route" heard
            # half-way): enough to ask "should I start?", not to start.
            return Intent("start_trip", {}, 0.85 if _has(text, START_STRONG) else 0.6)
        if _has(text, ["why", "क्यों", "kyon", "kyu", "ஏன்"]) and self.last_warning:
            return Intent("why", {}, 0.85)
        small = self._small_kind(text)
        if small:
            return Intent("smalltalk", {"kind": small}, 0.85)
        return Intent("unknown", {}, 0.0)

    def _expire(self) -> None:
        now = self.clock()
        if self.awaiting and now - self.awaiting["at"] > CONFIRM_TTL_S:
            self.awaiting = None
        if self.pending and now - self.pending.get("at", now) > PENDING_TTL_S:
            self.pending = None

    # ─── acting: the safety gate ──────────────────────────────────────

    def act(self, it: Intent) -> Reply:
        """Turn one intent into a reply, asking first when that is the safe thing to do.

        - Below ``UNSURE`` nothing happens: "did you mean ...?" (or "say that again").
        - Trip and call changes (start, reroute, pause, destination, language) need
          ``CONFIDENT``; between the two they are asked about first.
        - Anything every driver will see (a new hazard, "it's gone") is read back and
          needs a yes, every time, however sure the co-pilot is.
        - A yes or no that was itself unclear is asked again, never guessed.
        """
        L = self.lang
        self._expire()
        name = it.name
        if name in ("noise", "echo"):
            return Reply("", L, [], name)
        if name in ("unknown", "clarify"):
            guess = it.args.get("guess")
            if isinstance(guess, Intent) and guess.name not in ("unknown", "clarify"):
                return self._ask_to_confirm(guess)
            return self._fallback()
        if name in ("yes", "no"):
            if it.confidence < 0.6 and (self.awaiting or self.pending):
                return Reply(_t(L, "Sorry, was that a yes or a no?", "माफ़ कीजिए, हाँ बोला या ना?", "மன்னிக்கவும், ஆமாவா இல்லையா?", "ಕ್ಷಮಿಸಿ, ಹೌದು ಅಥವಾ ಇಲ್ಲ?"), L, [], "yes_no_ask")
            return self._answer(name == "yes")
        risk = RISK.get(name, "look")
        if name == "report_hazard":
            return self._start_report(it.args["kind"], it.args.get("text", ""), it.args.get("value"), sure=it.confidence >= CONFIDENT)
        if name == "hazard_gone" or it.confidence < UNSURE or (risk == "act" and it.confidence < CONFIDENT):
            return self._ask_to_confirm(it)
        if name == "set_destination" and self._moving() and not (it.confidence >= 0.85 and it.args.get("certain")):
            # Mid-trip, a new destination reroutes the truck: say where, and wait for a yes.
            return self._ask_to_confirm(it)
        return self.execute(it)

    def _moving(self) -> bool:
        return self.store.trucks[self.truck_id].status in ("driving", "paused", "held") if self.role == "driver" else False

    def _answer(self, yes: bool) -> Reply:
        L = self.lang
        if not self.awaiting and not self.pending:
            food = self.foodtalk.answer(yes)
            if food is not None:
                return food
        if self.awaiting:
            waiting, self.awaiting = self.awaiting["intent"], None
            if not yes:
                return Reply(_t(L, "Okay, I won't.", "ठीक है, नहीं करता।", "சரி, செய்யமாட்டேன்.", "ಸರಿ, ಮಾಡುವುದಿಲ್ಲ."), L, [], "confirm_no")
            if waiting.name == "report_hazard":
                return self._start_report(waiting.args["kind"], waiting.args.get("text", ""), waiting.args.get("value"), sure=True)
            return self.execute(waiting)
        if self.pending:
            if not yes:
                self.pending = None
                return Reply(_t(L, "Okay, not saved.", "ठीक है, सेव नहीं किया।", "சரி, சேமிக்கவில்லை.", "ಸರಿ, ಉಳಿಸಲಿಲ್ಲ."), L, [ClearCard()], "report_cancel")
            if self.pending.get("value") is None and self.pending["kind"] in ("low_clearance", "weight_limit"):
                return self._ask_value(self.pending["kind"])
            return self._save_pending()
        return self._small_reply("ack")

    def _ask_to_confirm(self, it: Intent) -> Reply:
        """ "Did you mean ...?" for one intent. A yes runs it; a no, silence or another
        request drops it."""
        L = self.lang
        if it.name == "set_destination" and not hasattr(it.args.get("place"), "spoken"):
            lt = self.store.trucks[self.truck_id]
            found = places.best(str(it.args.get("place") or it.args.get("phrase") or ""), L, lt.position())
            if found is None:
                return self._dest_unknown(str(it.args.get("place") or it.args.get("phrase") or ""))
            it.args["place"] = found
        q = self._question(it)
        if q is None:
            return self._fallback()
        self.awaiting = {"intent": it, "at": self.clock()}
        return Reply(q, L, [AskConfirm(question=q)], "confirm_ask")

    def _question(self, it: Intent) -> str | None:
        L = self.lang
        a = it.args
        if it.name == "start_trip":
            return _t(L, "Should I start the trip?", "सफ़र शुरू करूँ?", "பயணத்தை தொடங்கட்டுமா?", "ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸಲೇ?")
        if it.name == "reroute":
            return _t(L, "Should I look for another route?", "दूसरा रास्ता ढूँढूँ?", "வேறு வழி தேடட்டுமா?", "ಬೇರೆ ದಾರಿ ಹುಡುಕಲೇ?")
        if it.name == "pause":
            return _t(L, "Should I pause the trip?", "सफ़र रोक दूँ?", "பயணத்தை நிறுத்தட்டுமா?", "ಪ್ರಯಾಣ ನಿಲ್ಲಿಸಲೇ?")
        if it.name == "resume":
            return _t(L, "Should I continue the trip?", "सफ़र फिर से शुरू करूँ?", "பயணத்தை தொடரட்டுமா?", "ಪ್ರಯಾಣ ಮುಂದುವರಿಸಲೇ?")
        if it.name == "whats_ahead":
            return _t(L, "Do you want to know what's ahead?", "आगे क्या है, बताऊँ?", "முன்னால் என்ன இருக்குன்னு சொல்லட்டுமா?", "ಮುಂದೆ ಏನಿದೆ ಎಂದು ಹೇಳಲೇ?")
        if it.name == "how_far":
            return _t(L, "Do you want to know how far it is?", "कितना दूर है, बताऊँ?", "எவ்வளவு தூரம்னு சொல்லட்டுமா?", "ಎಷ್ಟು ದೂರ ಎಂದು ಹೇಳಲೇ?")
        if it.name == "reported_hazards":
            return _t(L, "Do you want to hear what drivers reported?", "ड्राइवरों ने क्या बताया है, सुनाऊँ?", "டிரைவர்கள் என்ன சொன்னாங்கன்னு சொல்லட்டுமா?", "ಚಾಲಕರು ಏನು ವರದಿ ಮಾಡಿದ್ದಾರೆ ಎಂದು ಹೇಳಲೇ?")
        if it.name == "switch_language":
            name = LANG_NAME.get(a.get("lang", ""), "")
            if not name:
                return None
            return _t(L, f"Should I speak {name}?", f"क्या मैं {name} में बात करूँ?", f"{name}ல் பேசட்டுமா?", f"{name}ದಲ್ಲಿ ಮಾತಾಡಲೇ?")
        if it.name == "set_destination":
            name = a["place"].spoken(L)
            return _t(L, f"Change the destination to {name}?", f"मंज़िल बदलकर {name} कर दूँ?", f"இலக்கை {name} ஆக மாற்றட்டுமா?", f"ಗಮ್ಯಸ್ಥಾನವನ್ನು {name} ಗೆ ಬದಲಾಯಿಸಲೇ?")
        if it.name in ("hazard_gone", "hazard_still_there"):
            r = self.store.restrictions.get(self.last_approach) if self.last_approach else None
            lbl = label(r.kind, L) if r else _t(L, "hazard", "ख़तरा", "ஆபத்து", "ಅಪಾಯ")
            if it.name == "hazard_still_there":
                return _t(L, f"Is the {lbl} still there?", f"{lbl} अभी भी वहाँ है?", f"{lbl} இன்னும் அங்க இருக்கா?", f"{lbl} ಇನ್ನೂ ಅಲ್ಲಿದೆಯೇ?")
            return _t(L, f"You're saying the {lbl} is gone? Say yes and I'll tell the other drivers.",
                      f"आप कह रहे हैं {lbl} अब वहाँ नहीं है? हाँ बोलिए तो बाकी ड्राइवरों को बता दूँगा।",
                      f"{lbl} இப்போ அங்க இல்லைன்னு சொல்றீங்களா? ஆமான்னு சொன்னா மற்ற டிரைவர்களுக்கு சொல்லுவேன்.",
                      f"{lbl} ಈಗ ಅಲ್ಲಿ ಇಲ್ಲ ಅಂತ ಹೇಳುತ್ತಿದ್ದೀರಾ? ಹೌದು ಎಂದರೆ ಇತರ ಚಾಲಕರಿಗೆ ತಿಳಿಸುತ್ತೇನೆ.")
        if it.name == "report_hazard":
            lbl = label(a["kind"], L)
            return _t(L, f"Did you say {lbl}?", f"क्या आपने {lbl} कहा?", f"{lbl}ன்னு சொன்னீங்களா?", f"{lbl} ಎಂದು ಹೇಳಿದಿರಾ?")
        if it.name == "play_music" or (it.name == "music_control" and a.get("op") in ("other", "dislike", "resume")):
            if it.name == "music_control" and a.get("op") != "resume":
                return _t(L, "Should I put on something else?", "कुछ और गाने लगा दूँ?", "வேற பாட்டு போடட்டுமா?", "ಬೇರೆ ಹಾಡು ಹಾಕಲೇ?")
            return _t(L, "Should I put on some music?", "गाने लगा दूँ?", "பாட்டு போடட்டுமா?", "ಹಾಡು ಹಾಕಲೇ?")
        if it.name == "music_control":
            return _t(L, "Is that about the music?", "गाने के बारे में कह रहे हैं?", "பாட்டைப் பத்தி சொல்றீங்களா?", "ಹಾಡಿನ ಬಗ್ಗೆ ಹೇಳುತ್ತಿದ್ದೀರಾ?")
        if it.name == "food_stops":
            return _t(L, "Do you want places to eat on the way?", "रास्ते में खाने की जगहें बताऊँ?", "வழியில் சாப்பிடும் இடங்களைச் சொல்லட்டுமா?", "ದಾರಿಯಲ್ಲಿ ಊಟದ ಸ್ಥಳಗಳನ್ನು ಹೇಳಲೇ?")
        if it.name == "smalltalk" and a.get("kind") == "whereami":
            return _t(L, "Do you want to know where you are?", "आप कहाँ हैं, बताऊँ?", "நீங்க எங்க இருக்கீங்கன்னு சொல்லட்டுமா?", "ನೀವು ಎಲ್ಲಿದ್ದೀರಿ ಎಂದು ಹೇಳಲೇ?")
        return None

    # ─── executing: intents to replies ────────────────────────────────

    def execute(self, it: Intent) -> Reply:
        """Run one tool. Every path the co-pilot can take lives here, whoever chose it."""
        L = self.lang
        a = it.args
        n = it.name
        if n == "switch_language":
            code = a.get("lang")
            if code not in SUPPORTED:
                return self._fallback()
            self.lang = code
            self._lang_streak = (code, 0)
            return Reply(
                _t(code, "Okay, I'll speak English.", "ठीक है, अब हिंदी में बात करेंगे।", "சரி, இனி தமிழில் பேசுவோம்.", "ಸರಿ, ಇನ್ನು ಕನ್ನಡದಲ್ಲಿ ಮಾತಾಡೋಣ."),
                code, [SetLanguage(lang=code)], intent="language",
            )
        if n == "say":
            return Reply(str(a.get("text", "")), L, [], "llm")
        if n == "smalltalk":
            return self._small_reply(str(a.get("kind", "ack"))) or self._fallback()
        if self.role == "manager":
            return self._execute_manager(it)
        if n == "report_value":
            if not self.pending:
                return self._fallback()
            v = a.get("value")
            if not isinstance(v, (int, float)) or not self._plausible(self.pending["kind"], float(v)):
                return self._ask_value(self.pending["kind"])
            self.pending["value"] = float(v)
            return self._confirm_pending(sure=it.confidence >= CONFIDENT)
        if n == "set_destination":
            found = a.get("place")
            if not hasattr(found, "spoken"):
                lt = self.store.trucks[self.truck_id]
                found = places.best(str(found or a.get("phrase") or ""), L, lt.position())
                if found is None:
                    return self._dest_unknown(str(a.get("place") or a.get("phrase") or ""))
            return self._set_destination(found)
        if n == "destination_unknown":
            return self._dest_unknown(str(a.get("phrase", "")))
        if n.startswith("food_"):
            food = self.foodtalk.execute(it)
            if food is not None:
                return food
        if n == "sign_answer":
            if not self._sign_question_open():
                return self._fallback()
            return self._sign_answer(str(a.get("text", ""))) or self._fallback()
        if n in ("play_music", "music_pref", "music_control"):
            return self._music(it)
        if n == "hazard_still_there":
            return self._vote(True)
        if n == "hazard_gone":
            return self._vote(False)
        if n == "reported_hazards":
            return self._reported(str(a.get("text", "")), a.get("kind"))
        if n == "help":
            return self._help()
        if n == "reroute":
            return self._reroute(asked=True)
        if n == "pause":
            self.store.pause(self.truck_id, True)
            return Reply(_t(L, "Paused.", "रोक दिया।", "நிறுத்தினேன்.", "ನಿಲ್ಲಿಸಿದೆ."), L, [TripState(status="paused")], "pause")
        if n == "resume":
            self.store.pause(self.truck_id, False)
            return Reply(_t(L, "Moving again.", "फिर से चल पड़े।", "மீண்டும் புறப்பட்டோம்.", "ಮತ್ತೆ ಹೊರಟಿದ್ದೇವೆ."), L, [TripState(status="driving")], "resume")
        if n == "how_far":
            return self._how_far()
        if n == "whats_ahead":
            return self._ahead()
        if n == "start_trip":
            return self._start_trip()
        if n == "why":
            if self.last_warning:
                return Reply(self.last_warning, L, [], "why")
            return self._ahead()
        return self._fallback()


    # ─── destinations ─────────────────────────────────────────────────

    def _dest_name(self, L: str) -> str:
        lt = self.store.trucks[self.truck_id]
        return lt.dest.spoken(L) if lt.dest else _t(L, "the destination", "मंज़िल", "இலக்கு", "ಗಮ್ಯಸ್ಥಾನ")

    def _zone_note(self, L: str, route) -> str:
        """A spoken warning when the route still passes through a city's truck-restricted hours."""
        if route is None or not route.zones:
            return ""
        z = route.zones[0]
        km, window, name = z["km"], z["window"].replace("-", " to "), z["name"]
        sample = not z["verified"]
        return _t(
            L,
            f" Heads up: {num(km, L)} km of this route is inside {name}, restricted {window}." + (" This is a sample rule, please check with the local traffic police." if sample else ""),
            f" ध्यान दीजिए: इस रास्ते का {num(km, L)} किलोमीटर {name} में आता है, जहाँ {window} पाबंदी है।" + (" यह नमूना नियम है, कृपया स्थानीय ट्रैफ़िक पुलिस से पूछ लें।" if sample else ""),
            f" கவனம்: இந்த வழியில் {num(km, L)} கிலோமீட்டர் {name} பகுதியில் வருகிறது, {window} கட்டுப்பாடு." + (" இது மாதிரி விதி, உள்ளூர் போக்குவரத்து போலீஸிடம் உறுதி செய்யுங்கள்." if sample else ""),
            f" ಎಚ್ಚರ: ಈ ದಾರಿಯ {num(km, L)} ಕಿಲೋಮೀಟರ್ {name} ನಲ್ಲಿ ಬರುತ್ತದೆ, {window} ನಿರ್ಬಂಧ ಇದೆ." + (" ಇದು ಮಾದರಿ ನಿಯಮ, ದಯವಿಟ್ಟು ಸ್ಥಳೀಯ ಸಂಚಾರ ಪೊಲೀಸರನ್ನು ಕೇಳಿ." if sample else ""),
        )

    def _dest_unknown(self, phrase: str) -> Reply:
        L = self.lang
        return Reply(
            _t(L, f"I couldn't find {phrase}. Please say the town name again.",
               f"{phrase} नहीं मिला। कृपया शहर का नाम फिर से बोलिए।",
               f"{phrase} கிடைக்கவில்லை. ஊரின் பெயரை மீண்டும் சொல்லுங்கள்.",
               f"{phrase} ಸಿಗಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಊರಿನ ಹೆಸರನ್ನು ಮತ್ತೆ ಹೇಳಿ."),
            L, [], "destination_unknown",
        )

    def _set_destination(self, found) -> Reply:
        L = self.lang
        lt = self.store.trucks[self.truck_id]
        moving = lt.status in ("driving", "paused", "held")
        result = self.store.set_destination(self.truck_id, found)
        name = found.spoken(L)
        if not result.get("ok"):
            if result.get("reason") == "off_network":
                text_ = _t(
                    L,
                    f"I don't have roads for {name} yet. I know Delhi NCR and Bengaluru and the highways around them.",
                    f"{name} के लिए मेरे पास अभी सड़कें नहीं हैं। मुझे दिल्ली एनसीआर, बेंगलुरु और उनके आसपास के हाईवे पता हैं।",
                    f"{name} க்கான சாலைகள் இன்னும் என்னிடம் இல்லை. டெல்லி என்சிஆர், பெங்களூரு, அவற்றைச் சுற்றியுள்ள நெடுஞ்சாலைகள் எனக்கு தெரியும்.",
                    f"{name} ಗೆ ರಸ್ತೆಗಳು ಇನ್ನೂ ನನ್ನ ಬಳಿ ಇಲ್ಲ. ದೆಹಲಿ ಎನ್‌ಸಿಆರ್, ಬೆಂಗಳೂರು ಮತ್ತು ಸುತ್ತಲಿನ ಹೆದ್ದಾರಿಗಳು ನನಗೆ ಗೊತ್ತು.",
                )
                return Reply(text_, L, [], "destination_off_map")
            return Reply(
                _t(L, f"I can't find a legal route to {name} for this truck.",
                   f"इस ट्रक के लिए {name} का कोई सही रास्ता नहीं मिला।",
                   f"இந்த லாரிக்கு {name} போக சரியான வழி இல்லை.",
                   f"ಈ ಲಾರಿಗೆ {name} ಗೆ ಸರಿಯಾದ ದಾರಿ ಸಿಗಲಿಲ್ಲ."),
                L, [], "destination_no_route",
            )
        km, mins = result["km"], result["minutes"]
        via = self._main_roads(self.store.trucks[self.truck_id].route, L)
        if moving:
            text_ = _t(
                L,
                f"Destination changed to {name}. Rerouting via {via}, {num(km, L)} km, about {mins} minutes.",
                f"मंज़िल बदलकर {name} कर दी। {via} से नया रास्ता, {num(round(km), L)} किलोमीटर, लगभग {num(mins, L)} मिनट।",
                f"இலக்கு {name} ஆக மாற்றப்பட்டது. {via} வழியாக புதிய பாதை, {num(round(km), L)} கிலோமீட்டர், சுமார் {num(mins, L)} நிமிடம்.",
                f"ಗಮ್ಯಸ್ಥಾನವನ್ನು {name} ಗೆ ಬದಲಾಯಿಸಲಾಗಿದೆ. {via} ಮೂಲಕ ಹೊಸ ದಾರಿ, {num(round(km), L)} ಕಿಲೋಮೀಟರ್, ಸುಮಾರು {num(mins, L)} ನಿಮಿಷ.",
            )
        else:
            text_ = _t(
                L,
                f"Destination {name}. {num(km, L)} km, about {mins} minutes, via {via}. Say start trip when ready.",
                f"मंज़िल {name}। {num(round(km), L)} किलोमीटर, लगभग {num(mins, L)} मिनट, {via} से। तैयार हों तो बोलिए, सफ़र शुरू करो।",
                f"இலக்கு {name}. {num(round(km), L)} கிலோமீட்டர், சுமார் {num(mins, L)} நிமிடம், {via} வழியாக. தயாரானதும் பயணம் தொடங்கு என்று சொல்லுங்கள்.",
                f"ಗಮ್ಯಸ್ಥಾನ {name}. {num(round(km), L)} ಕಿಲೋಮೀಟರ್, ಸುಮಾರು {num(mins, L)} ನಿಮಿಷ, {via} ಮೂಲಕ. ಸಿದ್ಧವಾದಾಗ ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸು ಎಂದು ಹೇಳಿ.",
            )
        toll = result.get("toll_km", 0)
        if toll >= 1:
            text_ += _t(L, f" Toll road for {num(round(toll), L)} km.", f" {num(round(toll), L)} किलोमीटर टोल रोड।",
                        f" {num(round(toll), L)} கிலோமீட்டர் டோல் சாலை.", f" {num(round(toll), L)} ಕಿಲೋಮೀಟರ್ ಟೋಲ್ ರಸ್ತೆ.")
        text_ += self._zone_note(L, lt.route)
        actions: list[Action] = [a for a in [self._route_action(rerouted=moving)] if a]
        return Reply(text_, L, actions, "destination")

    # ─── small talk and fallback ──────────────────────────────────────

    def _small_kind(self, text: str) -> str | None:
        """Which bit of small talk a line is, if any (greeting, "can you hear me", thanks...)."""
        n = len(text.split())
        for kind in ("hear", "thanks", "bye", "who", "howru"):
            if _has(text, SMALL[kind]):
                return kind
        if _has(text, SMALL["greet"]) and n <= 6:
            return "greet"
        if self.role == "driver" and _has(text, SMALL["tired"]):
            return "tired"
        if self.role == "driver" and _has(text, SMALL["whereami"]):
            return "whereami"
        if _has(text, SMALL["offtopic"]):
            return "offtopic"
        if n <= 3 and _has(text, SMALL["ack"] + W["yes"]):
            return "ack"
        return None

    def _small_reply(self, kind: str) -> Reply | None:
        """Greetings, "can you hear me", thanks and the like. Short, warm, and always
        ends by pointing back at what the co-pilot is for."""
        L = self.lang
        manager = self.role == "manager"
        if kind == "hear":
            return Reply(_t(L, "Yes, I can hear you clearly. Go ahead.", "जी, आपकी आवाज़ साफ़ सुनाई दे रही है। बोलिए।", "ஆமா, உங்க குரல் தெளிவா கேக்குது. சொல்லுங்க.", "ಹೌದು, ನಿಮ್ಮ ಧ್ವನಿ ಸ್ಪಷ್ಟವಾಗಿ ಕೇಳುತ್ತಿದೆ. ಹೇಳಿ."), L, intent="hear")
        if kind == "thanks":
            return Reply(_t(L, "Any time. Drive safe.", "कोई बात नहीं। सुरक्षित चलाइए।", "பரவாயில்லை. பாதுகாப்பா ஓட்டுங்க.", "ಯಾವಾಗ ಬೇಕಾದರೂ. ಸುರಕ್ಷಿತವಾಗಿ ಚಲಾಯಿಸಿ."), L, intent="thanks")
        if kind == "bye":
            return Reply(_t(L, "Bye. Drive safe, I'm here when you need me.", "ठीक है, अलविदा। सुरक्षित चलाइए, ज़रूरत हो तो बुलाइए।", "சரி, பை. பாதுகாப்பா ஓட்டுங்க, தேவைனா கூப்பிடுங்க.", "ಬೈ. ಸುರಕ್ಷಿತವಾಗಿ ಚಲಾಯಿಸಿ, ಬೇಕಾದಾಗ ನಾನು ಇಲ್ಲೇ ಇದ್ದೇನೆ."), L, intent="bye")
        if kind == "who":
            what = _t(
                L,
                "the fleet desk assistant. I answer questions about trips, warnings and diesel." if manager else "Saathi, your truck co-pilot. I keep you off roads your truck can't pass, and I save hazards drivers report.",
                "फ़्लीट डेस्क असिस्टेंट हूँ। ट्रिप, चेतावनी और डीज़ल के सवाल पूछिए।" if manager else "साथी, आपका ट्रक को-पायलट। मैं आपको ऐसे रास्तों से बचाता हूँ जहाँ आपका ट्रक नहीं निकल सकता, और ड्राइवरों के बताए ख़तरे सेव करता हूँ।",
                "ஃப்ளீட் டெஸ்க் உதவியாளர். பயணங்கள், எச்சரிக்கைகள், டீசல் பற்றி கேளுங்க." if manager else "சாத்தி, உங்க லாரி கோ-பைலட். உங்க லாரி போக முடியாத வழிகளை தவிர்க்கிறேன், டிரைவர்கள் சொல்லும் ஆபத்துகளை சேமிக்கிறேன்.", "ಫ್ಲೀಟ್ ಡೆಸ್ಕ್ ಸಹಾಯಕ. ಪ್ರಯಾಣ, ಎಚ್ಚರಿಕೆ ಮತ್ತು ಡೀಸೆಲ್ ಬಗ್ಗೆ ಕೇಳಿ." if manager else "ಸಾಥಿ, ನಿಮ್ಮ ಲಾರಿಯ ಕೋ-ಪೈಲಟ್. ನಿಮ್ಮ ಲಾರಿ ಹೋಗಲಾಗದ ರಸ್ತೆಗಳಿಂದ ದೂರವಿಡುತ್ತೇನೆ, ಚಾಲಕರು ತಿಳಿಸುವ ಅಪಾಯಗಳನ್ನು ಉಳಿಸುತ್ತೇನೆ.",
            )
            return Reply(_t(L, "I'm ", "मैं ", "நான் ", "ನಾನು ") + what, L, intent="who")
        if kind == "howru":
            return Reply(_t(L, "I'm good, thanks. How can I help?", "मैं ठीक हूँ, शुक्रिया। बताइए, क्या मदद करूँ?", "நான் நல்லா இருக்கேன். என்ன உதவி வேணும்?", "ನಾನು ಚೆನ್ನಾಗಿದ್ದೇನೆ, ಧನ್ಯವಾದ. ಏನು ಸಹಾಯ ಮಾಡಲಿ?"), L, intent="howru")
        if kind == "greet":
            first = TRUCKS[self.truck_id].driver.split()[0]
            who = {"hi": self._hi_name(first) + " जी", "ta": self._ta_name(first), "kn": self._kn_name(first)}.get(L, first)
            if manager:
                return Reply(_t(L, "Hello. Ask me about trips, warnings, diesel or a driver.", "नमस्ते। ट्रिप, चेतावनी, डीज़ल या किसी ड्राइवर के बारे में पूछिए।", "வணக்கம். பயணங்கள், எச்சரிக்கைகள், டீசல், டிரைவர் பற்றி கேளுங்க.", "ನಮಸ್ಕಾರ. ಪ್ರಯಾಣ, ಎಚ್ಚರಿಕೆ, ಡೀಸೆಲ್ ಅಥವಾ ಚಾಲಕರ ಬಗ್ಗೆ ಕೇಳಿ."), L, intent="greet")
            return Reply(_t(L, f"Hello {first}. Ready when you are. Say start trip.", f"नमस्ते {who}। मैं तैयार हूँ। बोलिए, सफ़र शुरू करो।", f"வணக்கம் {who}. நான் தயார். பயணம் தொடங்கு என்று சொல்லுங்க.", f"ನಮಸ್ಕಾರ {self._kn_name(first)}. ನೀವು ಸಿದ್ಧರಾದಾಗ ನಾನೂ ಸಿದ್ಧ. ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸು ಎಂದು ಹೇಳಿ."), L, intent="greet")
        if kind == "tired" and not manager:
            # Recorded as rest advice (app/watch.py), with a safe place ahead when we know one.
            given = self.store.watch.driver_tired(self.truck_id)
            if given is not None:
                return Reply(advice_mod.driver_text(given, L), L, intent="tired")
            return Reply(
                _t(L, "If you feel sleepy, please pull over at the next safe spot and rest. I'll be here.", "अगर नींद आ रही है तो अगली सुरक्षित जगह पर गाड़ी रोककर थोड़ा आराम कर लीजिए। मैं यहीं हूँ।", "தூக்கம் வந்தா அடுத்த பாதுகாப்பான இடத்துல நிறுத்தி ஓய்வு எடுங்க. நான் இங்கதான் இருக்கேன்.", "ನಿದ್ದೆ ಬಂದರೆ ದಯವಿಟ್ಟು ಮುಂದಿನ ಸುರಕ್ಷಿತ ಜಾಗದಲ್ಲಿ ಲಾರಿ ನಿಲ್ಲಿಸಿ ವಿಶ್ರಾಂತಿ ಪಡೆಯಿರಿ. ನಾನು ಇಲ್ಲೇ ಇರುತ್ತೇನೆ."),
                L, intent="tired",
            )
        if kind == "whereami" and not manager:
            lat, lng = self.store.trucks[self.truck_id].position()
            near = nearest_place(lat, lng)
            where = place(near, L)
            return Reply(_t(L, f"You're near {where}.", f"आप {where} के पास हैं।", f"நீங்க {where} அருகில் இருக்கீங்க.", f"ನೀವು {where} ಬಳಿ ಇದ್ದೀರಿ."), L, [FocusMap(lat=lat, lng=lng, zoom=13)], "whereami")
        if kind == "offtopic":
            return Reply(
                _t(L, "I can't do that one, I only help with the road. Ask what's ahead or how far.", "वो मैं नहीं कर सकता, मैं सिर्फ़ सड़क में मदद करता हूँ। पूछिए आगे क्या है या कितना दूर है।", "அது என்னால முடியாது, நான் சாலைக்கு மட்டும்தான் உதவுவேன். முன்னால் என்ன, எவ்வளவு தூரம்னு கேளுங்க.", "ಅದು ನನ್ನಿಂದ ಆಗುವುದಿಲ್ಲ, ನಾನು ರಸ್ತೆಯ ವಿಷಯದಲ್ಲಿ ಮಾತ್ರ ಸಹಾಯ ಮಾಡುತ್ತೇನೆ. ಮುಂದೆ ಏನಿದೆ ಅಥವಾ ಎಷ್ಟು ದೂರ ಎಂದು ಕೇಳಿ."),
                L, intent="offtopic",
            )
        if kind == "ack":
            return Reply(_t(L, "Okay.", "ठीक है।", "சரி.", "ಸರಿ."), L, intent="ack")
        return None

    def _fallback(self) -> Reply:
        L = self.lang
        self.misses += 1
        if self.role == "manager":
            return Reply(
                _t(L, "I didn't get that. Try: today's summary, which trucks had warnings, diesel cost, where the trucks are, or a driver's name.",
                   "समझ नहीं आया। आप ये पूछ सकते हैं: आज का सारांश, किन ट्रकों को चेतावनी मिली, डीज़ल का खर्च, ट्रक कहाँ हैं, या किसी ड्राइवर का नाम।",
                   "புரியல. இப்படி கேளுங்க: இன்றைய சுருக்கம், எந்த லாரிக்கு எச்சரிக்கை, டீசல் செலவு, லாரிகள் எங்கே, அல்லது டிரைவர் பெயர்.", "ನನಗೆ ಅರ್ಥವಾಗಲಿಲ್ಲ. ಇಂದಿನ ಸಾರಾಂಶ, ಯಾವ ಲಾರಿಗಳಿಗೆ ಎಚ್ಚರಿಕೆ ಬಂತು, ಡೀಸೆಲ್ ಖರ್ಚು, ಲಾರಿಗಳು ಎಲ್ಲಿವೆ, ಅಥವಾ ಚಾಲಕರ ಹೆಸರು ಹೇಳಿ."),
                L, intent="fallback",
            )
        if self.misses == 1:
            return Reply(
                _t(L, "Sorry, say that again? You can ask what's ahead, how far, or report a hazard.",
                   "माफ़ कीजिए, दोबारा बोलिए? आप पूछ सकते हैं आगे क्या है, कितना दूर है, या कोई ख़तरा बता सकते हैं।",
                   "மன்னிக்கவும், மறுபடி சொல்லுங்க? முன்னால் என்ன, எவ்வளவு தூரம்னு கேட்கலாம், இல்லனா ஆபத்தை சொல்லலாம்.", "ಕ್ಷಮಿಸಿ, ಮತ್ತೊಮ್ಮೆ ಹೇಳಿ? ಮುಂದೆ ಏನಿದೆ, ಎಷ್ಟು ದೂರ ಎಂದು ಕೇಳಬಹುದು, ಅಥವಾ ಅಪಾಯ ವರದಿ ಮಾಡಬಹುದು."),
                L, intent="fallback",
            )
        return Reply(
            _t(L, "I can: start the trip, tell you what's ahead, how far, find another route, or save a hazard, like: low bridge, three and a half metres, here.",
               "मैं ये कर सकता हूँ: सफ़र शुरू करना, आगे क्या है बताना, कितना दूर है, दूसरा रास्ता ढूँढना, या ख़तरा सेव करना, जैसे: यहाँ साढ़े तीन मीटर का पुल है।",
               "நான் இதெல்லாம் செய்வேன்: பயணம் தொடங்குவேன், முன்னால் என்ன, எவ்வளவு தூரம், வேறு வழி, ஆபத்தை சேமிப்பேன். உதாரணம்: இங்கே மூன்றரை மீட்டர் பாலம்.", "ನಾನು ಮಾಡಬಲ್ಲೆ: ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸುವುದು, ಮುಂದೆ ಏನಿದೆ ಎಂದು ಹೇಳುವುದು, ಎಷ್ಟು ದೂರ ಎಂದು ಹೇಳುವುದು, ಬೇರೆ ದಾರಿ ಹುಡುಕುವುದು, ಅಥವಾ ಅಪಾಯ ಉಳಿಸುವುದು. ಉದಾಹರಣೆಗೆ: ಇಲ್ಲಿ ಮೂರೂವರೆ ಮೀಟರ್ ಸೇತುವೆ ಇದೆ."),
            L, intent="fallback",
        )

    def _age(self, ts: float, L: str) -> str:
        import time as _time
        h = max(0.0, (_time.time() - ts) / 3600)
        if h < 1:
            return _t(L, "just now", "अभी अभी", "இப்போதுதான்", "ಈಗತಾನೇ")
        if h < 24:
            n = round(h)
            return _t(L, f"{n} hours ago", f"{num(n, L)} घंटे पहले", f"{num(n, L)} மணி நேரம் முன்பு", f"{num(n, L)} ಗಂಟೆ ಹಿಂದೆ")
        n = round(h / 24)
        return _t(L, f"{n} days ago", f"{num(n, L)} दिन पहले", f"{num(n, L)} நாள் முன்பு", f"{num(n, L)} ದಿನ ಹಿಂದೆ")

    def _describe_hit(self, h, L: str) -> str:
        r = h.r
        val = ""
        if r.value is not None:
            unit = _t(L, "metres" if r.kind == "low_clearance" else "tonnes", "मीटर" if r.kind == "low_clearance" else "टन", "மீட்டர்" if r.kind == "low_clearance" else "டன்", "ಮೀಟರ್" if r.kind == "low_clearance" else "ಟನ್")
            val = f" {num(r.value, L)} {unit}"
        where = h.ahead_km if h.ahead_km is not None else h.away_km
        dist = num(round(where, 1) if where < 10 else round(where), L)
        conf = ""
        if r.source == "driver" and r.confirms > 1:
            conf = _t(L, f", confirmed by {r.confirms} drivers", f", {num(r.confirms, L)} ड्राइवरों ने पक्का किया", f", {num(r.confirms, L)} டிரைவர்கள் உறுதி செய்தனர்", f", {num(r.confirms, L)} ಚಾಲಕರು ಖಚಿತಪಡಿಸಿದ್ದಾರೆ")
        elif r.source == "driver":
            conf = _t(L, f", reported {self._age(r.created_at, L)}", f", {self._age(r.created_at, L)} बताया गया", f", {self._age(r.created_at, L)} தெரிவிக்கப்பட்டது", f", {self._age(r.created_at, L)} ತಿಳಿಸಲಾಗಿದೆ")
        return _t(L, f"{label(r.kind, L)}{val}, {dist} km{conf}", f"{label(r.kind, L)}{val}, {dist} किलोमीटर{conf}", f"{label(r.kind, L)}{val}, {dist} கிலோமீட்டர்{conf}", f"{label(r.kind, L)}{val}, {dist} ಕಿಲೋಮೀಟರ್{conf}")

    def _reported(self, text: str, kind: str | None) -> Reply:
        """Answer "what has been reported on my route?" from the shared knowledge base."""
        L = self.lang
        lt = self.store.trucks[self.truck_id]
        started = lt.status not in ("idle", "arrived")
        hits = retrieve(self.store, self.truck_id, text, kind=kind, on_route_only=bool(lt.route) and not kind, limit=3)
        if not hits and not kind:
            hits = retrieve(self.store, self.truck_id, text, limit=3)
        if not hits:
            msg = _t(L, "Nothing has been reported" + (f" for {label(kind, L)}" if kind else " on your route") + ".",
                     "कुछ भी रिपोर्ट नहीं हुआ है।" if not kind else f"{label(kind, L)} की कोई रिपोर्ट नहीं है।",
                     "எதுவும் தெரிவிக்கப்படவில்லை.", ("ಏನನ್ನೂ ವರದಿ ಮಾಡಿಲ್ಲ." if not kind else f"{label(kind, L)} ಬಗ್ಗೆ ಯಾವುದೇ ವರದಿ ಇಲ್ಲ."))
            return Reply(msg, L, [], "reported")
        drivers = sum(1 for h in hits if h.r.source == "driver")
        lead = _t(
            L,
            f"{len(hits)} report{'s' if len(hits) > 1 else ''} " + ("on your route" if not kind else "found") + (f", {drivers} from drivers" if drivers else "") + ": ",
            f"{num(len(hits), L)} रिपोर्ट " + ("आपके रास्ते पर" if not kind else "मिलीं") + (f", {num(drivers, L)} ड्राइवरों की" if drivers else "") + "। ",
            f"{num(len(hits), L)} புகார் " + ("உங்கள் வழியில்" if not kind else "கிடைத்தது") + (f", {num(drivers, L)} டிரைவர்கள் தெரிவித்தவை" if drivers else "") + ". ", f"{num(len(hits), L)} {'ವರದಿ' if len(hits) == 1 else 'ವರದಿಗಳು'} " + ("ನಿಮ್ಮ ದಾರಿಯಲ್ಲಿ" if not kind else "ಸಿಕ್ಕಿವೆ") + (f", {num(drivers, L)} ಚಾಲಕರಿಂದ" if drivers else "") + ". ",
        )
        body = _t(L, ". ", "। ", ". ", ". ").join(self._describe_hit(h, L) for h in hits) + _t(L, ".", "।", ".", ".")
        r0 = hits[0].r
        return Reply(lead + body, L, [FocusMap(lat=r0.lat, lng=r0.lng, zoom=12)], "reported")

    def _vote(self, still_there: bool) -> Reply:
        L = self.lang
        rid, self.last_approach = self.last_approach, None
        r = self.store.vote(rid, self.truck_id, still_there) if rid else None
        if r is None:
            return Reply(_t(L, "Okay.", "ठीक है।", "சரி.", "ಸರಿ."), L, intent="vote")
        if still_there:
            text = _t(L, f"Thanks, confirmed. {r.confirms} drivers now agree.", f"धन्यवाद, पक्का कर दिया। अब {num(r.confirms, L)} ड्राइवर यही कह रहे हैं।", f"நன்றி, உறுதி செய்தேன். இப்போது {num(r.confirms, L)} டிரைவர்கள் ஒப்புக்கொண்டனர்.", f"ಧನ್ಯವಾದ, ಖಚಿತವಾಯಿತು. ಈಗ {num(r.confirms, L)} ಚಾಲಕರು ಒಪ್ಪಿದ್ದಾರೆ.")
        elif not r.active:
            text = _t(L, "Thanks. Enough drivers say it's gone, so I've removed it from everyone's routes.", "धन्यवाद। काफ़ी ड्राइवर कह रहे हैं कि अब नहीं है, इसलिए सबके रूट से हटा दिया।", "நன்றி. போதுமான டிரைவர்கள் இல்லைனு சொன்னதால எல்லார் வழியிலிருந்தும் நீக்கிட்டேன்.", "ಧನ್ಯವಾದ. ಸಾಕಷ್ಟು ಚಾಲಕರು ಅದು ಇಲ್ಲ ಎನ್ನುತ್ತಾರೆ, ಹಾಗಾಗಿ ಎಲ್ಲರ ದಾರಿಯಿಂದ ತೆಗೆದಿದ್ದೇನೆ.")
        else:
            text = _t(L, "Thanks, noted that it may be gone. I'll keep it until another driver says the same.", "धन्यवाद, नोट कर लिया कि शायद हट गया है। एक और ड्राइवर कहे तो हटा दूँगा।", "நன்றி, இல்லாம போயிருக்கலாம்னு குறிச்சேன். இன்னொரு டிரைவரும் சொன்னா நீக்கிடுவேன்.", "ಧನ್ಯವಾದ, ಅದು ಇಲ್ಲದಿರಬಹುದು ಎಂದು ಗುರುತಿಸಿದ್ದೇನೆ. ಇನ್ನೊಬ್ಬ ಚಾಲಕರೂ ಹೇಳುವವರೆಗೆ ಅದನ್ನು ಇಟ್ಟುಕೊಳ್ಳುತ್ತೇನೆ.")
        return Reply(text, L, [], "vote")

    # ─── unverified street-photo signs ────────────────────────────────

    SIGN_ANSWER_S = 180  # how long after asking a "yes" or "no" still answers the sign question

    def _sign_value_unit(self, kind: str, L: str) -> str:
        if kind == "low_clearance":
            return _t(L, "metres", "मीटर", "மீட்டர்", "ಮೀಟರ್")
        return _t(L, "tonnes", "टन", "டன்", "ಟನ್")

    def _sign_question_open(self) -> bool:
        return bool(self.last_sign) and time.time() - self.last_sign["ts"] < self.SIGN_ANSWER_S

    def _is_sign_answer(self, text: str) -> bool:
        """Whether ``_sign_answer`` would take this line, without doing anything."""
        q = self.last_sign
        if not q:
            return False
        needs_value = q["kind"] in ("low_clearance", "weight_limit", "axle_limit")
        value = parse_number(text) if needs_value else None
        if value is not None and self.store.signs.valid_value(q["kind"], value) is None:
            value = None
        if q.get("await_value"):
            return value is not None or _has(text, DONT_KNOW) or _has(text, W["no"])
        if value is not None and not _has(text, SIGN_NO):
            return True
        if _has(text, SIGN_NO) and not _has(text, STILL_THERE):
            return True
        return _has(text, SIGN_YES)

    def _sign_answer(self, text: str) -> Reply | None:
        """The driver's answer to "is the sign there?". None if the line is about something else."""
        L = self.lang
        q = self.last_sign
        assert q is not None
        needs_value = q["kind"] in ("low_clearance", "weight_limit", "axle_limit")
        value = parse_number(text) if needs_value else None
        if value is not None and self.store.signs.valid_value(q["kind"], value) is None:
            value = None  # "4 kilometre" or a misheard number: not a limit
        if q.get("await_value"):
            if value is not None:
                return self._sign_confirm(value)
            if _has(text, DONT_KNOW) or _has(text, W["no"]):
                return self._sign_confirm(None)
            return None
        if value is not None and not _has(text, SIGN_NO):
            return self._sign_confirm(value)
        if _has(text, SIGN_NO) and not _has(text, STILL_THERE):
            self.last_sign = None
            out = self.store.signs.dismiss(q["id"], self.truck_id, "driver: no sign")
            if not out["ok"]:
                return Reply(_t(L, "Okay.", "ठीक है।", "சரி.", "ಸರಿ."), L, [], "sign_dismiss")
            return Reply(
                _t(L, "Thanks. I've marked that sign as not there, so nobody will be warned about it.",
                   "धन्यवाद। वह बोर्ड नहीं है, यह दर्ज कर लिया। अब किसी को इसकी चेतावनी नहीं मिलेगी।",
                   "நன்றி. அந்தப் பலகை இல்லை என்று குறித்தேன், இனி யாருக்கும் இதைப் பற்றி எச்சரிக்கை வராது.",
                   "ಧನ್ಯವಾದ. ಆ ಫಲಕ ಇಲ್ಲ ಎಂದು ಗುರುತಿಸಿದ್ದೇನೆ, ಇನ್ನು ಯಾರಿಗೂ ಅದರ ಎಚ್ಚರಿಕೆ ಬರುವುದಿಲ್ಲ."),
                L, [ClearCard()], "sign_dismiss",
            )
        if _has(text, SIGN_YES):
            if needs_value:
                q["await_value"] = True
                q["ts"] = time.time()
                ask = (
                    _t(L, "Thanks. How many metres does the sign say?", "धन्यवाद। बोर्ड पर कितने मीटर लिखा है?", "நன்றி. பலகையில் எத்தனை மீட்டர் என்று இருக்கு?", "ಧನ್ಯವಾದ. ಫಲಕದ ಮೇಲೆ ಎಷ್ಟು ಮೀಟರ್ ಎಂದು ಇದೆ?")
                    if q["kind"] == "low_clearance"
                    else _t(L, "Thanks. How many tonnes does the sign say?", "धन्यवाद। बोर्ड पर कितने टन लिखा है?", "நன்றி. பலகையில் எத்தனை டன் என்று இருக்கு?", "ಧನ್ಯವಾದ. ಫಲಕದ ಮೇಲೆ ಎಷ್ಟು ಟನ್ ಎಂದು ಇದೆ?")
                )
                return Reply(ask, L, [], "sign_ask_value")
            return self._sign_confirm(None)
        return None

    def _sign_confirm(self, value: float | None) -> Reply:
        L = self.lang
        q, self.last_sign = self.last_sign, None
        assert q is not None
        out = self.store.signs.confirm(q["id"], self.truck_id, value)
        if not out["ok"]:
            return Reply(_t(L, "Okay.", "ठीक है।", "சரி.", "ಸರಿ."), L, [], "sign_confirm")
        r = self.store.restrictions.get(out["restriction"]["id"])
        lbl = sign_label(q["kind"], L)
        if value is not None:
            lbl = f"{lbl} {num(value, L)} {self._sign_value_unit(q['kind'], L)}"
        text = _t(
            L,
            f"Thanks, confirmed: {lbl}. It's on every driver's map now.",
            f"धन्यवाद, पक्का कर दिया: {lbl}। अब यह सभी ड्राइवरों के नक्शे पर है।",
            f"நன்றி, உறுதி செய்தேன்: {lbl}. இப்போது இது எல்லா டிரைவர்களின் வரைபடத்திலும் உள்ளது.",
            f"ಧನ್ಯವಾದ, ಖಚಿತಪಡಿಸಿದೆ: {lbl}. ಈಗ ಇದು ಎಲ್ಲಾ ಚಾಲಕರ ನಕ್ಷೆಯಲ್ಲಿದೆ.",
        )
        if value is None and q["kind"] in ("low_clearance", "weight_limit", "axle_limit"):
            text += _t(L, " Saved without the number; the fleet desk can add it.", " नंबर के बिना सेव किया, फ़्लीट डेस्क इसे जोड़ सकता है।", " எண் இல்லாமல் சேமித்தேன், ஃப்ளீட் டெஸ்க் அதைச் சேர்க்கலாம்.", " ಸಂಖ್ಯೆ ಇಲ್ಲದೆ ಉಳಿಸಿದೆ, ಫ್ಲೀಟ್ ಡೆಸ್ಕ್ ಅದನ್ನು ಸೇರಿಸಬಹುದು.")
        actions: list[Action] = [ClearCard()]
        if r is not None:
            actions.append(AddHazardPin(id=r.id, kind=r.kind, value=r.value, lat=r.lat, lng=r.lng, note=r.note, reported_by=r.reported_by))
            if r.blocks(TRUCKS[self.truck_id]):
                text += _t(L, " Your truck doesn't fit, so I'll find another way.", " आपका ट्रक नहीं निकलेगा, दूसरा रास्ता ढूँढता हूँ।", " உங்கள் லாரி போக முடியாது, வேறு வழி தேடுகிறேன்.", " ನಿಮ್ಮ ಲಾರಿ ಹೋಗಲಾಗದು, ಬೇರೆ ದಾರಿ ಹುಡುಕುತ್ತೇನೆ.")
        return Reply(text, L, actions, "sign_confirm")

    def _sign_alert(self, sid: str) -> Reply:
        """Spoken as the truck comes within SIGN_ALERT_KM of an unverified sign."""
        L = self.lang
        hit = next(((s, d) for s, d in self.store.signs.unverified_on_route(self.store.trucks[self.truck_id].route, self.store.trucks[self.truck_id].km) if s.id == sid), None)
        if hit is None:
            return Reply("", L, [], "noop")
        s, d = hit
        lbl = sign_label(s.kind, L)
        dist = num(round(d, 1), L)
        needs_value = s.kind in ("low_clearance", "weight_limit", "axle_limit")
        text = _t(
            L,
            f"Unverified: a street photo shows a {lbl} sign in {dist} km. It's not on our map, so your route stays the same. Is the sign there? Say yes{', with the number on it,' if needs_value else ''} or no sign.",
            f"अपुष्ट: सड़क की एक फ़ोटो में {dist} किलोमीटर पर {lbl} का बोर्ड दिखा है। यह हमारे नक्शे में नहीं है, इसलिए रास्ता वही है। क्या वहाँ बोर्ड है? हाँ बोलिए{' और उस पर लिखा नंबर' if needs_value else ''}, या बोलिए बोर्ड नहीं है।",
            f"உறுதி செய்யப்படாதது: ஒரு சாலைப் புகைப்படத்தில் {dist} கிலோமீட்டரில் {lbl} பலகை தெரிகிறது. இது எங்கள் வரைபடத்தில் இல்லை, அதனால் வழி மாறவில்லை. அந்தப் பலகை இருக்கா? ஆமா{', அதில் உள்ள எண்ணுடன்,' if needs_value else ''} அல்லது பலகை இல்லை என்று சொல்லுங்கள்.",
            f"ಖಚಿತವಾಗಿಲ್ಲ: ಒಂದು ರಸ್ತೆ ಫೋಟೋದಲ್ಲಿ {dist} ಕಿಲೋಮೀಟರ್‌ನಲ್ಲಿ {lbl} ಫಲಕ ಕಾಣುತ್ತಿದೆ. ಇದು ನಮ್ಮ ನಕ್ಷೆಯಲ್ಲಿ ಇಲ್ಲ, ಹಾಗಾಗಿ ದಾರಿ ಬದಲಾಗಿಲ್ಲ. ಆ ಫಲಕ ಇದೆಯೇ? ಹೌದು{', ಅದರ ಮೇಲಿನ ಸಂಖ್ಯೆಯೊಂದಿಗೆ,' if needs_value else ''} ಅಥವಾ ಫಲಕ ಇಲ್ಲ ಎಂದು ಹೇಳಿ.",
        )
        self.last_sign = {"id": s.id, "kind": s.kind, "ts": time.time(), "await_value": False}
        return Reply(text, L, [ShowWarning(level="info", title=f"Unverified sign: {sign_label(s.kind, 'en')}", body="Seen in a Mapillary street photo, not on our map. Route unchanged.", restriction_id=s.id)], "sign_alert")

    def _signs_ahead_line(self, L: str, limit_km: float = 15.0) -> str:
        lt = self.store.trucks[self.truck_id]
        items = [(s, d) for s, d in self.store.signs.unverified_on_route(lt.route, lt.km) if d <= limit_km]
        if not items:
            return ""
        s, d = items[0]
        lbl = sign_label(s.kind, L)
        dist = num(round(d, 1) if d < 10 else round(d), L)
        return _t(
            L,
            f" Unverified: a street photo shows a {lbl} sign in {dist} km.",
            f" अपुष्ट: सड़क की फ़ोटो में {dist} किलोमीटर पर {lbl} का बोर्ड दिखा है।",
            f" உறுதி செய்யப்படாதது: ஒரு சாலைப் புகைப்படத்தில் {dist} கிலோமீட்டரில் {lbl} பலகை தெரிகிறது.",
            f" ಖಚಿತವಾಗಿಲ್ಲ: ರಸ್ತೆ ಫೋಟೋದಲ್ಲಿ {dist} ಕಿಲೋಮೀಟರ್‌ನಲ್ಲಿ {lbl} ಫಲಕ ಕಂಡಿದೆ.",
        )

    # ─── music (app/music.py) ─────────────────────────────────────────

    def _music_active(self) -> bool:
        return self.music_now is not None and self.clock() - self.music_now["at"] < 90 * 60

    def _music_context(self, tired: bool = False) -> music.Context:
        return music.trip_context(self.store, self.truck_id, self.lang, hour=self.music_hour(), tired=tired)

    def _music(self, it: Intent) -> Reply:
        L = self.lang
        a = dict(it.args)
        desk = self.store.music
        tid = self.truck_id
        if it.name == "music_pref":
            prefs, changed = music.merge(desk.prefs(tid), a)
            if not changed:
                return Reply(_t(L, "Which music do you like? Say for example: old Hindi songs, or bhajans.",
                                "आपको कैसे गाने पसंद हैं? जैसे बोलिए: पुराने हिंदी गाने, या भजन।",
                                "உங்களுக்கு என்ன பாட்டு பிடிக்கும்? உதாரணமா: பழைய தமிழ் பாடல்கள், அல்லது பக்தி பாடல்கள்.",
                                "ನಿಮಗೆ ಯಾವ ಹಾಡುಗಳು ಇಷ್ಟ? ಉದಾಹರಣೆಗೆ: ಹಳೆಯ ಕನ್ನಡ ಹಾಡುಗಳು, ಅಥವಾ ಭಕ್ತಿ ಗೀತೆಗಳು."), L, [], "music_pref_ask")
            prefs = desk.save_prefs(tid, prefs)
            what = music.describe_changes(changed, L)
            return Reply(_t(L, f"Noted: {what}. Say play songs whenever you want.", f"याद रखा: {what}। जब चाहें बोलिए, गाने लगाओ।",
                            f"நினைவில் வைத்தேன்: {what}. வேணும்போது பாட்டு போடுன்னு சொல்லுங்க.",
                            f"ನೆನಪಿಟ್ಟುಕೊಂಡೆ: {what}. ಬೇಕಾದಾಗ ಹಾಡು ಹಾಕು ಎಂದು ಹೇಳಿ."), L, [MusicPrefs(prefs=prefs)], "music_pref")
        if it.name == "music_control":
            op = a.get("op")
            cur = self.music_now["station"] if self.music_now else None
            if op in ("pause", "resume", "next_song"):
                if op == "next_song" and cur:
                    desk.log(tid, cur, "skip")
                said = {"pause": _t(L, "Music paused.", "गाना रोक दिया।", "பாட்டை நிறுத்தினேன்.", "ಹಾಡು ನಿಲ್ಲಿಸಿದೆ."),
                        "resume": _t(L, "Playing again.", "फिर से चला दिया।", "மீண்டும் போட்டேன்.", "ಮತ್ತೆ ಹಾಕಿದೆ."),
                        "next_song": _t(L, "Next song.", "अगला गाना।", "அடுத்த பாட்டு.", "ಮುಂದಿನ ಹಾಡು.")}[op]
                return Reply(said, L, [MusicControl(op=op)], f"music_{op}")
            if op == "like":
                if cur:
                    desk.log(tid, cur, "like")
                return Reply(_t(L, "Glad you like it. I'll remember.", "अच्छा लगा तो याद रखूँगा।", "பிடிச்சதா, நினைவில் வைக்கிறேன்.", "ಇಷ್ಟವಾಯಿತು ಅಂದರೆ ನೆನಪಿಟ್ಟುಕೊಳ್ಳುತ್ತೇನೆ."), L, [], "music_like")
            if op in ("dislike", "other"):
                if cur:
                    desk.log(tid, cur, "dislike" if op == "dislike" else "skip")
                return self._play_music({}, autoplay=True, lead=_t(L, "Okay, something else.", "ठीक है, कुछ और।", "சரி, வேற ஏதாவது.", "ಸರಿ, ಬೇರೆ ಏನಾದರೂ."))
            return self._fallback()
        return self._play_music(a, autoplay=True)

    def _play_music(self, req: dict, autoplay: bool, lead: str = "") -> Reply:
        L = self.lang
        desk = self.store.music
        tid = self.truck_id
        tired = bool(req.get("tired"))
        ctx = self._music_context(tired=tired)
        picks = desk.suggest(tid, ctx, req, n=1 if ctx.moving else 4)
        if not picks:
            return Reply(_t(L, "I couldn't find music like that. Try saying a language or a singer.",
                            "ऐसे गाने नहीं मिले। कोई भाषा या गायक का नाम बोलिए।",
                            "அப்படி பாட்டு கிடைக்கல. ஒரு மொழி அல்லது பாடகர் பெயர் சொல்லுங்க.",
                            "ಅಂತಹ ಹಾಡು ಸಿಗಲಿಲ್ಲ. ಒಂದು ಭಾಷೆ ಅಥವಾ ಗಾಯಕರ ಹೆಸರು ಹೇಳಿ."), L, [], "music_none")
        prefs = desk.prefs(tid)
        provider = req.get("provider") or prefs.get("provider") or music.DEFAULT_PROVIDER
        top = picks[0]
        title = top.station.name(L)
        app = music.PROVIDERS[provider]["name"]
        desk.log(tid, top.station.id, "played", {"hour": ctx.hour, "moving": ctx.moving, "tired": tired})
        self.music_now = {"station": top.station.id, "at": self.clock()}
        parts = [lead] if lead else []
        if tired and ctx.moving:
            parts.append(_t(L, "If you're sleepy, please stop at the next dhaba for tea and a rest. Music won't keep you safe.",
                            "नींद आ रही है तो अगले ढाबे पर रुककर चाय पीजिए और थोड़ा आराम कीजिए। गाने से नींद नहीं जाती।",
                            "தூக்கம் வந்தா அடுத்த தாபாவில் நிறுத்தி டீ குடிச்சு ஓய்வு எடுங்க. பாட்டு தூக்கத்தை போக்காது.",
                            "ನಿದ್ದೆ ಬಂದರೆ ಮುಂದಿನ ಢಾಬಾದಲ್ಲಿ ನಿಲ್ಲಿಸಿ ಟೀ ಕುಡಿದು ವಿಶ್ರಾಂತಿ ಪಡೆಯಿರಿ. ಹಾಡು ನಿದ್ದೆ ಓಡಿಸುವುದಿಲ್ಲ."))
        parts.append(_t(L, f"Playing {title} on {app}.", f"{app} पर {title} लगा रहा हूँ।", f"{app}ல {title} போடறேன்.", f"{app}ನಲ್ಲಿ {title} ಹಾಕುತ್ತಿದ್ದೇನೆ."))
        if not ctx.moving and len(picks) > 1:
            parts.append(_t(L, "Other choices are on the screen.", "और विकल्प स्क्रीन पर हैं।", "மற்ற தேர்வுகள் திரையில் உள்ளன.", "ಇತರ ಆಯ್ಕೆಗಳು ಪರದೆಯ ಮೇಲಿವೆ."))
        action = PlayMusic(
            station=top.station.id, title=title, query=top.station.query, reason=music.reason(top, L), provider=provider,
            links=music.links(top.station.query), autoplay=autoplay, moving=ctx.moving,
            choices=[p.as_dict(L, provider) for p in picks[1:]] if not ctx.moving else [],
        )
        return Reply(" ".join(parts), L, [action], "music_play")

    def _help(self) -> Reply:
        L = self.lang
        return Reply(
            _t(
                L,
                "Say start trip, what's ahead, or how far. To report, say for example: low bridge, three and a half metres, here.",
                "बोलिए सफ़र शुरू करो, आगे क्या है, या कितना दूर है। ख़तरा बताने के लिए बोलिए, जैसे: यहाँ साढ़े तीन मीटर का पुल है।",
                "பயணம் தொடங்கு, முன்னால் என்ன, அல்லது எவ்வளவு தூரம் என்று சொல்லுங்கள். புகார் செய்ய: இங்கே மூன்றரை மீட்டர் பாலம் என்று சொல்லுங்கள்.", "ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸು, ಮುಂದೆ ಏನಿದೆ, ಅಥವಾ ಎಷ್ಟು ದೂರ ಎಂದು ಹೇಳಿ. ವರದಿ ಮಾಡಲು ಉದಾಹರಣೆಗೆ: ಇಲ್ಲಿ ಮೂರೂವರೆ ಮೀಟರ್ ಸೇತುವೆ ಇದೆ ಎಂದು ಹೇಳಿ.",
            ),
            L,
            intent="help",
        )

    def _route_action(self, rerouted: bool = False, avoided: list[str] | None = None) -> ShowRoute | None:
        lt = self.store.trucks[self.truck_id]
        if lt.route is None:
            return None
        return ShowRoute(
            truck_id=self.truck_id,
            points=[[round(a, 5), round(b, 5)] for a, b in lt.route.points],
            roads=lt.route.main_roads(),
            km=round(lt.route.km, 1),
            minutes=round(lt.route.hours * 60),
            rerouted=rerouted,
            avoided=avoided or [],
            destination=lt.dest.name if lt.dest else "",
        )

    def _main_roads(self, route, lang: str, limit: int = 2) -> str:
        """The two roads that carry most of the route, in driving order, said aloud."""
        picked = route.main_roads(limit) if route is not None else []
        joiner = _t(lang, " and ", " और ", " மற்றும் ", " ಮತ್ತು ")
        return joiner.join(road(r, lang) for r in picked)

    def _start_trip(self) -> Reply:
        L = self.lang
        t = TRUCKS[self.truck_id]
        lt = self.store.start_trip(self.truck_id)
        if lt.route is None:
            return Reply(
                _t(L, "I can't find a legal route for this truck. Please call the fleet desk.",
                   "इस ट्रक के लिए कोई सही रास्ता नहीं मिला। फ़्लीट डेस्क को फ़ोन कीजिए।",
                   "இந்த லாரிக்கு சரியான வழி இல்லை. ஃப்ளீட் டெஸ்க்கை அழையுங்கள்.", "ಈ ಲಾರಿಗೆ ಸರಿಯಾದ ದಾರಿ ಸಿಗಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಫ್ಲೀಟ್ ಡೆಸ್ಕ್‌ಗೆ ಕರೆ ಮಾಡಿ."),
                L, [], "start_none",
            )
        # What would the fastest route be with no restrictions, and what did we avoid?
        free = geo.plan_route(lt.origin_anchor, lt.dest_anchor, t, []) if lt.origin_anchor and lt.dest_anchor else None
        avoided = [
            r for r in self.store.list_restrictions()
            if r.edge_id and r.blocks(t) and free and free.uses_edge(r.edge_id)
        ]
        km = lt.route.km
        mins = round(lt.route.hours * 60)
        via = self._main_roads(lt.route, L)
        dest = self._dest_name(L)
        actions: list[Action] = [a for a in [self._route_action(avoided=[r.id for r in avoided])] if a]
        actions.append(TripState(status="driving"))
        if avoided:
            r = avoided[0]
            why = self._why_blocked(r, L)
            self.last_warning = why
            text = _t(
                L,
                f"Trip started. {why} Going via {via}, {num(km, L)} km, about {mins} minutes.",
                f"सफ़र शुरू। {why} {via} से चलेंगे, {num(round(km), L)} किलोमीटर, लगभग {num(mins, L)} मिनट।",
                f"பயணம் தொடங்கியது. {why} {via} வழியாக போவோம், {num(round(km), L)} கிலோமீட்டர், சுமார் {num(mins, L)} நிமிடம்.", f"ಪ್ರಯಾಣ ಪ್ರಾರಂಭವಾಯಿತು. {why} {via} ಮೂಲಕ ಹೋಗುತ್ತೇವೆ, {num(round(km), L)} ಕಿಲೋಮೀಟರ್, ಸುಮಾರು {num(mins, L)} ನಿಮಿಷ.",
            )
            actions.append(ShowWarning(level="warn", title=label(r.kind, "en").title(), body=self._why_blocked(r, "en"), restriction_id=r.id))
        else:
            text = _t(
                L,
                f"Trip started. {dest} is {num(round(km), L)} km via {via}, about {mins} minutes.",
                f"सफ़र शुरू। {dest} {num(round(km), L)} किलोमीटर है, {via} से, लगभग {num(mins, L)} मिनट।",
                f"பயணம் தொடங்கியது. {dest} {num(round(km), L)} கிலோமீட்டர், {via} வழியாக, சுமார் {num(mins, L)} நிமிடம்.", f"ಪ್ರಯಾಣ ಪ್ರಾರಂಭವಾಯಿತು. {dest} {via} ಮೂಲಕ {num(round(km), L)} ಕಿಲೋಮೀಟರ್, ಸುಮಾರು {num(mins, L)} ನಿಮಿಷ.",
            )
        return Reply(text + self._zone_note(L, lt.route) + self._signs_on_trip(L, lt.route) + self.foodtalk.trip_line(lt.route), L, actions, "start")

    def _signs_on_trip(self, L: str, route) -> str:
        n = len(self.store.signs.unverified_on_route(route))
        if not n:
            return ""
        return _t(
            L,
            f" Street photos show {n} unverified sign{'s' if n > 1 else ''} on this route. I'll tell you before each.",
            f" इस रास्ते पर सड़क की फ़ोटो में {num(n, L)} अपुष्ट बोर्ड दिखे हैं। हर एक से पहले बताऊँगा।",
            f" இந்த வழியில் சாலைப் புகைப்படங்களில் {num(n, L)} உறுதி செய்யப்படாத பலகை தெரிகிறது. ஒவ்வொன்றுக்கும் முன் சொல்வேன்.",
            f" ಈ ದಾರಿಯಲ್ಲಿ ರಸ್ತೆ ಫೋಟೋಗಳಲ್ಲಿ {num(n, L)} ಖಚಿತವಾಗದ ಫಲಕ ಕಂಡಿದೆ. ಪ್ರತಿಯೊಂದಕ್ಕೂ ಮೊದಲು ಹೇಳುತ್ತೇನೆ.",
        )

    def _why_blocked(self, r: Restriction, L: str) -> str:
        t = TRUCKS[self.truck_id]
        rd = road(geo.EDGES[r.edge_id].road, L) if r.edge_id else ""
        near_en = ""
        if geo.DATASET != "demo" and rd:
            # A long road such as Hosur Road can be closed to trucks in town and still be the
            # route outside it: say where, so "avoiding Hosur Road ... via NH44 Hosur Road" makes sense.
            pl = place(nearest_place(r.lat, r.lng), L)
            near_en = f" near {pl}"
            rd = {"hi": f"{pl} के पास {rd}", "ta": f"{pl} அருகே {rd}", "kn": f"{pl} ಬಳಿ {rd}"}.get(L, rd)
        if r.kind == "low_clearance":
            return _t(
                L,
                f"Your truck is {num(t.height_m, L)} metres tall and the {rd} underpass{near_en} is {num(r.value, L)} metres, so I'm avoiding it.",
                f"आपका ट्रक {num(t.height_m, L)} मीटर ऊँचा है और {rd} पर पुल {num(r.value, L)} मीटर का है, इसलिए वो रास्ता छोड़ रहे हैं।",
                f"உங்கள் லாரி {num(t.height_m, L)} மீட்டர் உயரம், {rd} பாலம் {num(r.value, L)} மீட்டர் தான், அதனால் அந்த வழியை தவிர்க்கிறேன்.", f"ನಿಮ್ಮ ಲಾರಿ {num(t.height_m, L)} ಮೀಟರ್ ಎತ್ತರ, {rd} ಅಂಡರ್‌ಪಾಸ್ {num(r.value, L)} ಮೀಟರ್, ಹಾಗಾಗಿ ಅದನ್ನು ತಪ್ಪಿಸುತ್ತಿದ್ದೇನೆ.",
            )
        if r.kind == "weight_limit":
            return _t(
                L,
                f"Your truck weighs {num(t.gvw_t, L)} tonnes and the {rd} limit{near_en} is {num(r.value, L)}, so I'm avoiding it.",
                f"आपका ट्रक {num(t.gvw_t, L)} टन का है और {rd} पर सीमा {num(r.value, L)} टन है, इसलिए वो रास्ता छोड़ रहे हैं।",
                f"உங்கள் லாரி {num(t.gvw_t, L)} டன், {rd} வரம்பு {num(r.value, L)} டன், அதனால் அந்த வழியை தவிர்க்கிறேன்.", f"ನಿಮ್ಮ ಲಾರಿ {num(t.gvw_t, L)} ಟನ್ ತೂಕ, {rd} ಮಿತಿ {num(r.value, L)}, ಹಾಗಾಗಿ ಅದನ್ನು ತಪ್ಪಿಸುತ್ತಿದ್ದೇನೆ.",
            )
        return _t(
            L,
            f"{label(r.kind, L).capitalize()} on {rd}{near_en}, so I'm avoiding it.",
            f"{rd} पर {label(r.kind, L)} है, इसलिए वो रास्ता छोड़ रहे हैं।",
            f"{rd} இல் {label(r.kind, L)}, அதனால் அந்த வழியை தவிர்க்கிறேன்.", f"{rd} ನಲ್ಲಿ {label(r.kind, L)} ಇದೆ, ಹಾಗಾಗಿ ಆ ದಾರಿ ತಪ್ಪಿಸುತ್ತಿದ್ದೇನೆ.",
        )

    def _ahead(self) -> Reply:
        L = self.lang
        t = TRUCKS[self.truck_id]
        items = self.store.restrictions_on_route(self.truck_id, distinct=True)[:2]
        lt = self.store.trucks[self.truck_id]
        if lt.status == "idle":
            items = items[:2]
        signs_line = self._signs_ahead_line(L)
        if not items:
            if signs_line:
                return Reply(
                    _t(L, "Nothing reported ahead.", "आगे कुछ रिपोर्ट नहीं है।", "முன்னால் எதுவும் தெரிவிக்கப்படவில்லை.", "ಮುಂದೆ ಏನೂ ವರದಿಯಾಗಿಲ್ಲ.") + signs_line,
                    L, [], "ahead",
                )
            return Reply(
                _t(L, "Nothing reported ahead. Road looks clear.", "आगे कुछ रिपोर्ट नहीं है। रास्ता साफ़ है।", "முன்னால் எதுவும் இல்லை. வழி தெளிவாக உள்ளது.", "ಮುಂದೆ ಏನೂ ವರದಿಯಾಗಿಲ್ಲ. ರಸ್ತೆ ಸ್ಪಷ್ಟವಾಗಿದೆ."),
                L, [], "ahead",
            )
        parts = []
        for r, d in items:
            lbl = label(r.kind, L)
            val = ""
            if r.value is not None:
                unit = _t(L, "metres" if r.kind == "low_clearance" else "tonnes", "मीटर" if r.kind == "low_clearance" else "टन", "மீட்டர்" if r.kind == "low_clearance" else "டன்", "ಮೀಟರ್" if r.kind == "low_clearance" else "ಟನ್")
                val = f" {num(r.value, L)} {unit}"
            ok = ""
            if r.kind in ("low_clearance", "weight_limit"):
                ok = _t(L, ", you fit" if not r.blocks(t) else ", you don't fit", ", आप निकल जाएँगे" if not r.blocks(t) else ", आप नहीं निकलेंगे",
                        ", நீங்கள் போகலாம்" if not r.blocks(t) else ", நீங்கள் போக முடியாது", ", ನೀವು ಹೋಗಬಹುದು" if not r.blocks(t) else ", ನೀವು ಹೋಗಲಾಗದು")
            dist = num(round(d, 1) if d < 10 else round(d), L)
            conf = ""
            if r.source == "driver" and r.confirms > 1:
                conf = _t(L, f", confirmed by {r.confirms} drivers", f", {num(r.confirms, L)} ड्राइवरों ने पक्का किया", f", {num(r.confirms, L)} டிரைவர்கள் உறுதி செய்தனர்", f", {num(r.confirms, L)} ಚಾಲಕರು ಖಚಿತಪಡಿಸಿದ್ದಾರೆ")
            parts.append(_t(L, f"{lbl}{val} in {dist} km{ok}{conf}", f"{dist} किलोमीटर पर {lbl}{val}{ok}{conf}", f"{dist} கிலோமீட்டரில் {lbl}{val}{ok}{conf}", f"{dist} ಕಿಲೋಮೀಟರ್‌ನಲ್ಲಿ {lbl}{val}{ok}{conf}"))
        first, *rest = parts
        text = _t(L, f"Next, {first}.", f"आगे, {first}।", f"அடுத்து, {first}.", f"ಮುಂದೆ, {first}.")
        if rest:
            text += _t(L, f" Then {rest[0]}.", f" फिर {rest[0]}।", f" பிறகு {rest[0]}.", f" ನಂತರ {rest[0]}.")
        r0 = items[0][0]
        # An unverified sign nearer than the first known item is said first, so the order matches the road.
        if signs_line and self._first_sign_km() is not None and self._first_sign_km() < items[0][1]:
            return Reply(signs_line.strip() + " " + text, L, [FocusMap(lat=r0.lat, lng=r0.lng, zoom=13)], "ahead")
        return Reply(text + signs_line, L, [FocusMap(lat=r0.lat, lng=r0.lng, zoom=13)], "ahead")

    def _first_sign_km(self) -> float | None:
        lt = self.store.trucks[self.truck_id]
        items = self.store.signs.unverified_on_route(lt.route, lt.km)
        return items[0][1] if items else None

    def _how_far(self) -> Reply:
        L = self.lang
        lt = self.store.trucks[self.truck_id]
        if lt.route is None:
            return self._start_trip()
        remaining = max(0.0, lt.route.km - lt.km)
        mins = round(lt.route.hours * 60 * (remaining / lt.route.km)) if lt.route.km else 0
        dest = self._dest_name(L)
        return Reply(
            _t(
                L,
                f"{num(round(remaining), L)} km to {dest}, about {mins} minutes.",
                f"{dest} {num(round(remaining), L)} किलोमीटर, लगभग {num(mins, L)} मिनट।",
                f"{dest} {num(round(remaining), L)} கிலோமீட்டர், சுமார் {num(mins, L)} நிமிடம்.", f"{dest} ಗೆ {num(round(remaining), L)} ಕಿಲೋಮೀಟರ್, ಸುಮಾರು {num(mins, L)} ನಿಮಿಷ.",
            ),
            L, [], "how_far",
        )

    def _reroute(self, asked: bool, alert_restriction: Restriction | None = None) -> Reply:
        L = self.lang
        before = self.store.trucks[self.truck_id].route
        summary = self.store.reroute(self.truck_id)
        if not summary["ok"]:
            return Reply(
                _t(L, "No legal route from here. Please stop safely and call the fleet desk.",
                   "यहाँ से कोई सही रास्ता नहीं है। गाड़ी सुरक्षित रोकिए और फ़्लीट डेस्क को फ़ोन कीजिए।",
                   "இங்கிருந்து சரியான வழி இல்லை. பாதுகாப்பாக நிறுத்தி ஃப்ளீட் டெஸ்க்கை அழையுங்கள்.", "ಇಲ್ಲಿಂದ ಸರಿಯಾದ ದಾರಿ ಇಲ್ಲ. ದಯವಿಟ್ಟು ಸುರಕ್ಷಿತವಾಗಿ ನಿಲ್ಲಿಸಿ ಫ್ಲೀಟ್ ಡೆಸ್ಕ್‌ಗೆ ಕರೆ ಮಾಡಿ."),
                L, [ShowWarning(level="danger", title="No legal route", body="Stop safely and call the fleet desk.")], "reroute_none",
            )
        after = self.store.trucks[self.truck_id].route
        if asked and not summary["blockers"] and before and after and before.roads == after.roads:
            return Reply(
                _t(L, "This is already the fastest legal route for your truck.", "आपके ट्रक के लिए यही सबसे तेज़ सही रास्ता है।", "உங்கள் லாரிக்கு இதுதான் வேகமான சரியான வழி.", "ಇದು ನಿಮ್ಮ ಲಾರಿಗೆ ಈಗಾಗಲೇ ಅತ್ಯಂತ ವೇಗದ ಸರಿಯಾದ ದಾರಿ."),
                L, [a for a in [self._route_action()] if a], "reroute_same",
            )
        via = self._main_roads(after, L)
        extra = max(0, summary.get("added_minutes", 0))
        lead = ""
        if alert_restriction is not None:
            lead = self._alert_lead(alert_restriction, L) + " "
        text = lead + _t(
            L,
            f"Rerouting via {via}" + (f", {extra} minutes extra." if extra else "."),
            f"{via} से नया रास्ता ले रहे हैं" + (f", {num(extra, L)} मिनट ज़्यादा लगेंगे।" if extra else "।"),
            f"{via} வழியாக புது வழி" + (f", {num(extra, L)} நிமிடம் கூடுதல்." if extra else "."), f"{via} ಮೂಲಕ ಹೊಸ ದಾರಿ ಹಿಡಿಯುತ್ತಿದ್ದೇವೆ" + (f", {num(extra, L)} ನಿಮಿಷ ಹೆಚ್ಚು ಬೇಕು." if extra else "."),
        )
        actions: list[Action] = [a for a in [self._route_action(rerouted=True, avoided=summary["blockers"])] if a]
        actions.append(TripState(status=self.store.trucks[self.truck_id].status))
        return Reply(text, L, actions, "reroute")

    def _alert_lead(self, r: Restriction, L: str) -> str:
        t = TRUCKS[self.truck_id]
        who = _t(L, "A driver reported", "एक ड्राइवर ने बताया है,", "ஒரு டிரைவர் தெரிவித்தார்,", "ಒಬ್ಬ ಚಾಲಕರು ತಿಳಿಸಿದ್ದಾರೆ,") if r.source == "driver" else _t(L, "Restriction ahead:", "आगे पाबंदी है:", "முன்னால் கட்டுப்பாடு:", "ಮುಂದೆ ನಿರ್ಬಂಧ ಇದೆ:")
        rd = road(geo.EDGES[r.edge_id].road, L) if r.edge_id else ""
        if r.kind == "low_clearance":
            return _t(
                L,
                f"{who} a {num(r.value, L)} metre low bridge on {rd}. Your truck is {num(t.height_m, L)} metres.",
                f"{who} {rd} पर {num(r.value, L)} मीटर का नीचा पुल। आपका ट्रक {num(t.height_m, L)} मीटर है।",
                f"{who} {rd} இல் {num(r.value, L)} மீட்டர் தாழ்வான பாலம். உங்கள் லாரி {num(t.height_m, L)} மீட்டர்.", f"{who} {rd} ನಲ್ಲಿ {num(r.value, L)} ಮೀಟರ್ ಕೆಳ ಸೇತುವೆ. ನಿಮ್ಮ ಲಾರಿ {num(t.height_m, L)} ಮೀಟರ್.",
            )
        if r.kind == "weight_limit":
            return _t(
                L,
                f"{who} a {num(r.value, L)} tonne limit on {rd}. Your truck is {num(t.gvw_t, L)} tonnes.",
                f"{who} {rd} पर {num(r.value, L)} टन की सीमा। आपका ट्रक {num(t.gvw_t, L)} टन है।",
                f"{who} {rd} இல் {num(r.value, L)} டன் வரம்பு. உங்கள் லாரி {num(t.gvw_t, L)} டன்.", f"{who} {rd} ನಲ್ಲಿ {num(r.value, L)} ಟನ್ ಮಿತಿ. ನಿಮ್ಮ ಲಾರಿ {num(t.gvw_t, L)} ಟನ್.",
            )
        return _t(L, f"{who} {label(r.kind, L)} on {rd}.", f"{who} {rd} पर {label(r.kind, L)}।", f"{who} {rd} இல் {label(r.kind, L)}.", f"{who} {rd} ನಲ್ಲಿ {label(r.kind, L)}.")

    # ─── hazard reports ───────────────────────────────────────────────

    @staticmethod
    def _hazard_kind(text: str) -> str | None:
        for kind, words in HAZARD_WORDS:
            if _has(text, words):
                return kind
        return None

    @staticmethod
    def _plausible(kind: str, value: float) -> bool:
        """A height over 10 m or a weight under 1 t is a mishearing, not a limit."""
        if kind == "low_clearance":
            return 1.5 <= value <= 10
        if kind == "weight_limit":
            return 1 <= value <= 80
        return True

    def _ask_value(self, kind: str) -> Reply:
        L = self.lang
        p = self.pending or {}
        q = (
            _t(L, "How high is it, in metres?", "कितनी ऊँचाई है, मीटर में?", "எவ்வளவு உயரம், மீட்டரில்?", "ಎಷ್ಟು ಎತ್ತರ, ಮೀಟರ್‌ಗಳಲ್ಲಿ?")
            if kind == "low_clearance"
            else _t(L, "What is the limit, in tonnes?", "कितने टन की सीमा है?", "எத்தனை டன் வரம்பு?", "ಮಿತಿ ಎಷ್ಟು, ಟನ್‌ಗಳಲ್ಲಿ?")
        )
        actions: list[Action] = [FocusMap(lat=p["lat"], lng=p["lng"], zoom=14)] if p else []
        return Reply(q, L, actions, "report_ask_value")

    def _start_report(self, kind: str, text: str, value: float | None = None, sure: bool = True) -> Reply:
        """Hold a hazard report and read it back. Nothing is saved until the driver says yes."""
        lt = self.store.trucks[self.truck_id]
        lat, lng = lt.position()
        if kind not in ("low_clearance", "weight_limit"):
            value = None
        elif value is None and text:
            value = parse_number(text)
            if value is None:
                value = parse_number(hearing.repair(text))
        if value is not None and not self._plausible(kind, float(value)):
            value = None
        self.awaiting = None
        self.pending = {"kind": kind, "value": None if value is None else float(value), "lat": lat, "lng": lng,
                        "ref": uuid.uuid4().hex, "text": text, "at": self.clock()}
        if value is None and kind in ("low_clearance", "weight_limit"):
            return self._ask_value(kind)
        return self._confirm_pending(sure=sure)

    def _pending_label(self, L: str) -> str:
        p = self.pending or {}
        lbl = label(p["kind"], L)
        if p.get("value") is not None:
            unit = (
                _t(L, "metres", "मीटर", "மீட்டர்", "ಮೀಟರ್") if p["kind"] == "low_clearance" else _t(L, "tonnes", "टन", "டன்", "ಟನ್")
            )
            lbl = f"{lbl}, {num(p['value'], L)} {unit}"
        return lbl

    def _confirm_pending(self, sure: bool = True) -> Reply:
        L = self.lang
        p = self.pending
        assert p is not None
        p["at"] = self.clock()
        near = nearest_place(p["lat"], p["lng"])
        where = place(near, L)
        lbl = self._pending_label(L)
        # Not sure what was heard: ask "did you say ...?" rather than state it.
        text = _t(
            L,
            f"Did you say {lbl}, near {where}? Say yes to save it for all drivers.",
            f"क्या आपने कहा {lbl}, {where} के पास? हाँ बोलिए तो सभी ड्राइवरों के लिए सेव कर दूँगा।",
            f"{lbl}, {where} அருகில்னு சொன்னீங்களா? ஆமான்னு சொன்னா எல்லா டிரைவர்களுக்கும் சேமிப்பேன்.",
            f"{lbl}, {where} ಬಳಿ ಎಂದು ಹೇಳಿದಿರಾ? ಹೌದು ಎಂದರೆ ಎಲ್ಲಾ ಚಾಲಕರಿಗಾಗಿ ಉಳಿಸುತ್ತೇನೆ.",
        ) if not sure else _t(
            L,
            f"{self._pending_label(L).capitalize()}, near {where}. Save it for all drivers?",
            f"{self._pending_label(L)}, {where} के पास। सभी ड्राइवरों के लिए सेव करूँ?",
            f"{self._pending_label(L)}, {where} அருகில். எல்லா டிரைவர்களுக்கும் சேமிக்கட்டுமா?", f"{self._pending_label(L)}, {where} ಬಳಿ. ಎಲ್ಲಾ ಚಾಲಕರಿಗಾಗಿ ಉಳಿಸಲೇ?",
        )
        return Reply(
            text,
            L,
            [
                ConfirmReport(kind=p["kind"], value=p["value"], label=self._pending_label("en"), lat=p["lat"], lng=p["lng"]),
                FocusMap(lat=p["lat"], lng=p["lng"], zoom=14),
            ],
            "report_confirm",
        )

    def _save_pending(self) -> Reply:
        L = self.lang
        p = self.pending
        assert p is not None
        note = f"Reported by voice: {self._pending_label('en')}"
        r, created = self.store.add_restriction(p["kind"], p["value"], p["lat"], p["lng"], note, self.truck_id, p["ref"], text=p.get("text", ""))
        self.pending = None
        affected = [
            tid for tid in TRUCKS
            if tid != self.truck_id and r.blocks(TRUCKS[tid])
            and any(x.id == r.id for x, _ in self.store.restrictions_on_route(tid))
        ]
        tail = ""
        if affected:
            n = len(affected)
            tail = _t(
                L,
                f" {n} truck{'s' if n > 1 else ''} behind you will be rerouted.",
                f" पीछे के {num(n, L)} ट्रक का रास्ता बदला जाएगा।",
                f" பின்னால் வரும் {num(n, L)} லாரிக்கு வழி மாற்றப்படும்.", f" ನಿಮ್ಮ ಹಿಂದಿನ {num(n, L)} ಲಾರಿಗಳ ದಾರಿ ಬದಲಾಗುತ್ತದೆ.",
            )
        if created:
            text = _t(L, "Saved. Every driver can see it now. Thank you.", "सेव हो गया। अब सभी ड्राइवर इसे देख सकते हैं। धन्यवाद।", "சேமித்தேன். இப்போது எல்லா டிரைவர்களும் பார்க்கலாம். நன்றி.", "ಉಳಿಸಲಾಗಿದೆ. ಈಗ ಎಲ್ಲಾ ಚಾಲಕರಿಗೆ ಕಾಣಿಸುತ್ತದೆ. ಧನ್ಯವಾದ.") + tail
        else:
            text = _t(
                L,
                f"This was already reported nearby. I added your confirmation: now {r.confirms} drivers agree.",
                f"यह यहाँ पहले से रिपोर्ट है। आपकी पुष्टि जोड़ दी, अब {num(r.confirms, L)} ड्राइवर सहमत हैं।",
                f"இது ஏற்கனவே இங்கே தெரிவிக்கப்பட்டிருக்கு. உங்க உறுதிப்படுத்தலை சேர்த்தேன், இப்போது {num(r.confirms, L)} டிரைவர்கள் ஒப்புக்கொண்டனர்.", f"ಇದನ್ನು ಹತ್ತಿರದಲ್ಲಿ ಈಗಾಗಲೇ ವರದಿ ಮಾಡಲಾಗಿದೆ. ನಿಮ್ಮ ದೃಢೀಕರಣ ಸೇರಿಸಿದ್ದೇನೆ: ಈಗ {num(r.confirms, L)} ಚಾಲಕರು ಒಪ್ಪಿದ್ದಾರೆ.",
            )
        return Reply(
            text,
            L,
            [
                ClearCard(),
                AddHazardPin(id=r.id, kind=r.kind, value=r.value, lat=r.lat, lng=r.lng, note=r.note, reported_by=r.reported_by),
            ],
            "report_saved",
        )

    # ─── sensor events (simulated) ────────────────────────────────────

    def _sensor(self, event: str) -> Reply:
        L = self.lang
        parts = event.split()
        kind = parts[0] if parts else ""
        if kind == "lane_drift":
            side = parts[1] if len(parts) > 1 and parts[1] in ("left", "right") else "left"
            self.store.lane_warning(self.truck_id, side)
            side_l = {"left": _t(L, "left", "बाईं", "இடது", "ಎಡ"), "right": _t(L, "right", "दाईं", "வலது", "ಬಲ")}[side]
            text = _t(
                L,
                f"Careful, drifting {side_l}. Stay in your lane.",
                f"ध्यान दीजिए, गाड़ी {side_l} ओर जा रही है। लेन में रहिए।",
                f"கவனம், வண்டி {side_l} பக்கம் விலகுகிறது. லேனில் இருங்கள்.", f"ಎಚ್ಚರ, {side_l} ಕಡೆ ಜಾರುತ್ತಿದ್ದೀರಿ. ನಿಮ್ಮ ಲೇನ್‌ನಲ್ಲಿರಿ.",
            )
            self.last_warning = text
            return Reply(text, L, [ShowWarning(level="danger", title=f"Lane drift {side}", body="Simulated lane-departure signal")], "lane_drift")
        if kind == "alert" and len(parts) > 1:
            lt = self.store.trucks[self.truck_id]
            alert = next((a for a in lt.alerts if str(a.seq) == parts[1]), None)
            if alert is None:
                return Reply("", L, [], "noop")
            r = self.store.restrictions.get(alert.restriction_id) if alert.restriction_id else None
            if alert.type in ("blocked", "held") and r is not None:
                reply = self._reroute(asked=False, alert_restriction=r)
                self.last_warning = reply.text
                reply.actions.insert(0, ShowWarning(level="danger", title=label(r.kind, "en").title() + " ahead", body=self._why_blocked(r, "en"), restriction_id=r.id))
                return reply
            if alert.type == "approach" and r is not None:
                d = next((d for x, d in self.store.restrictions_on_route(self.truck_id) if x.id == r.id), None)
                if d is None:
                    return Reply("", L, [], "noop")
                dist = num(round(d, 1), L)
                text = _t(
                    L,
                    f"Heads up, {label(r.kind, L)} in {dist} km.",
                    f"ध्यान दीजिए, {dist} किलोमीटर पर {label(r.kind, L)} है।",
                    f"கவனம், {dist} கிலோமீட்டரில் {label(r.kind, L)}.", f"ಎಚ್ಚರ, {dist} ಕಿಲೋಮೀಟರ್‌ನಲ್ಲಿ {label(r.kind, L)}.",
                )
                if r.source == "driver":
                    self.last_approach = r.id
                    text += _t(L, " Is it still there when you pass? Say still there, or gone.", " वहाँ से गुज़रें तो बताइए, अभी भी है या हट गया?", " அங்க போகும்போது இன்னும் இருக்கா, இல்லையான்னு சொல்லுங்க.", " ನೀವು ಅಲ್ಲಿ ಹಾದು ಹೋಗುವಾಗ ಅದು ಇನ್ನೂ ಇದೆಯೇ? ಇನ್ನೂ ಇದೆ ಅಥವಾ ಹೋಗಿದೆ ಎಂದು ಹೇಳಿ.")
                return Reply(text, L, [ShowWarning(level="info", title=label(r.kind, "en").title(), body=r.note, restriction_id=r.id)], "approach")
            if alert.type == "sign" and alert.restriction_id:
                return self._sign_alert(alert.restriction_id)
            if alert.type == "advice" and alert.restriction_id:
                return self._advice_alert(alert.restriction_id)
            if alert.type in ("food", "food_near") and alert.restriction_id:
                return self.foodtalk.alert(alert.restriction_id, near=alert.type == "food_near")
            if alert.type == "food_rate" and alert.restriction_id:
                return self.foodtalk.ask_rating(alert.restriction_id)
            if alert.type == "arrived":
                return Reply(
                    _t(L, f"We've reached {self._dest_name(L)}. Trip complete. Drive safe.", f"{self._dest_name(L)} पहुँच गए। सफ़र पूरा हुआ।", f"{self._dest_name(L)} வந்துவிட்டோம். பயணம் முடிந்தது.", f"{self._dest_name(L)} ತಲುಪಿದ್ದೇವೆ. ಪ್ರಯಾಣ ಮುಗಿಯಿತು. ಸುರಕ್ಷಿತವಾಗಿರಿ."),
                    L, [TripState(status="arrived")], "arrived",
                )
        return Reply("", L, [], "noop")

    def _advice_alert(self, advice_id: str) -> Reply:
        a = next((x for x in self.store.watch.tw(self.truck_id).advice if x.id == advice_id), None)
        if a is None or a.status != "open":
            return Reply("", self.lang, [], "noop")
        text = advice_mod.driver_text(a, self.lang)
        title = {"rest": "Time for a break", "speed": "Slow down"}.get(a.kind, "Advice")
        return Reply(text, self.lang, [ShowWarning(level="info", title=title, body=advice_mod.driver_text(a, "en"))], "advice")

    # ─── fleet manager ────────────────────────────────────────────────

    def _which_truck(self, text: str) -> str | None:
        t = text.lower()
        for tid, names in DRIVER_NAMES.items():
            if _has(text, names):
                return tid
        for tid, truck in TRUCKS.items():
            digits = re.sub(r"\D", "", truck.plate)[-4:]
            if digits and digits in re.sub(r"\s", "", t):
                return tid
        m = re.search(r"(?:truck|ट्रक|லாரி|t)\s*-?\s*([123])\b", t)
        if m:
            return f"T{m.group(1)}"
        return None

    def _classify_manager(self, text: str) -> Intent:
        self._expire()
        if self.awaiting:
            if _has(text, W["no"]):
                return Intent("no", {}, 0.9)
            if _has(text, W["yes"]):
                return Intent("yes", {}, 0.9)
        tid = self._which_truck(text)
        if tid and not _has(text, W["all"]):
            return Intent("truck_detail", {"truck": tid}, 0.85)
        if _has(text, W["all"]):
            return Intent("show_all", {}, 0.85)
        if _has(text, STOP_WORDS):
            return Intent("stops_summary", {}, 0.85)
        if _has(text, ["unverified", "sign", "signs", "street photo", "बोर्ड", "साइन", "अपुष्ट", "பலகை", "ಫಲಕ", "ಬೋರ್ಡ್"]):
            return Intent("signs_summary", {}, 0.85)
        if _has(text, FOOD_WORDS) or _has(text, ["food stop", "food stops", "ate", "stopped to eat", "खाया", "சாப்பிட்டார்", "ಊಟ ಮಾಡಿದ"]):
            return Intent("food_summary", {}, 0.85)
        for name, words in (("warnings", W["warnings"]), ("driver_reports", W["reports"]), ("fuel", W["fuel"]),
                            ("where_trucks", W["where"]), ("distance", W["distance"])):
            if _has(text, words):
                return Intent(name, {}, 0.85)
        if _has(text, W["summary"]) or _has(text, W["help"]):
            return Intent("summary", {}, 0.85)
        small = self._small_kind(text)
        if small:
            return Intent("smalltalk", {"kind": small}, 0.85)
        return Intent("unknown", {}, 0.0)

    def _execute_manager(self, it: Intent) -> Reply:
        L = self.lang
        stats = self.store.fleet_stats()
        n = it.name
        if n == "truck_detail" and it.args.get("truck") in TRUCKS:
            return self._truck_detail(it.args["truck"], stats)
        if n == "show_all":
            return Reply(
                _t(L, "Showing all trucks.", "सभी ट्रक दिखा रहे हैं।", "எல்லா லாரிகளையும் காட்டுகிறேன்.", "ಎಲ್ಲಾ ಲಾರಿಗಳನ್ನು ತೋರಿಸುತ್ತಿದ್ದೇನೆ."),
                L, [FleetFilter(truck_ids=list(TRUCKS), metric="km", title="All trucks")], "all",
            )
        if n == "signs_summary":
            return self._signs_summary()
        if n == "stops_summary":
            return self._stops_summary()
        if n == "food_summary":
            return self._food_summary()
        if n == "warnings":
            return self._warnings(stats)
        if n == "driver_reports":
            return self._reports()
        if n == "fuel":
            return self._fuel(stats)
        if n == "where_trucks":
            return self._where()
        if n == "distance":
            return self._distance(stats)
        if n == "summary":
            return self._summary(stats)
        return self._fallback()

    def _stops_summary(self) -> Reply:
        """Stops near bars or liquor shops, and advice drivers did not follow (app/watch.py)."""
        L = self.lang
        w = self.store.watch
        stops = [s for s in w.stops_view(days=7, limit=200) if s["alcohol"] and not s["crawl"]]
        ignored = [a for a in w.advice_view(days=7, limit=200) if a["status"] == "ignored" and a["kind"] != "route"]
        if not stops and not ignored:
            return Reply(_t(L, "In the last 7 days no truck stopped near a bar or liquor shop, and every piece of advice was followed.",
                            "पिछले 7 दिनों में कोई ट्रक बार या शराब की दुकान के पास नहीं रुका, और हर सलाह मानी गई।",
                            "கடந்த 7 நாட்களில் எந்த லாரியும் பார் அல்லது மதுக்கடை அருகே நிற்கவில்லை, எல்லா அறிவுரையும் பின்பற்றப்பட்டது.",
                            "ಕಳೆದ 7 ದಿನಗಳಲ್ಲಿ ಯಾವ ಲಾರಿಯೂ ಬಾರ್ ಅಥವಾ ಮದ್ಯದಂಗಡಿ ಬಳಿ ನಿಲ್ಲಲಿಲ್ಲ, ಎಲ್ಲ ಸಲಹೆಗಳನ್ನೂ ಪಾಲಿಸಲಾಗಿದೆ."), L, [], "stops")
        ns, ni = num(len(stops), L), num(len(ignored), L)
        text = _t(L, f"Last 7 days: {ns} stop{'' if len(stops) == 1 else 's'} near a bar or liquor shop, and {ni} piece{'' if len(ignored) == 1 else 's'} of advice not followed.",
                  f"पिछले 7 दिन: बार या शराब की दुकान के पास {ns} बार रुके, और {ni} सलाह नहीं मानी गई।",
                  f"கடந்த 7 நாட்கள்: பார் அல்லது மதுக்கடை அருகே {ns} நிறுத்தங்கள், {ni} அறிவுரைகள் பின்பற்றப்படவில்லை.",
                  f"ಕಳೆದ 7 ದಿನಗಳು: ಬಾರ್ ಅಥವಾ ಮದ್ಯದಂಗಡಿ ಬಳಿ {ns} ನಿಲುಗಡೆಗಳು, {ni} ಸಲಹೆಗಳನ್ನು ಪಾಲಿಸಿಲ್ಲ.")
        if stops:
            s0 = stops[0]
            who = TRUCKS[s0["truck_id"]].driver.split()[0] if s0["truck_id"] in TRUCKS else s0["truck_id"]
            m = num(round((s0["duration_s"] or 0) / 60), L)
            text += _t(L, f" Latest: {who}, {m} minutes near {s0['alcohol']['name'] or 'one'}.",
                       f" ताज़ा: {who}, {s0['alcohol']['name'] or 'एक दुकान'} के पास {m} मिनट।",
                       f" சமீபத்தியது: {who}, {s0['alcohol']['name'] or 'ஒரு கடை'} அருகே {m} நிமிடம்.",
                       f" ಇತ್ತೀಚಿನದು: {who}, {s0['alcohol']['name'] or 'ಒಂದು ಅಂಗಡಿ'} ಬಳಿ {m} ನಿಮಿಷ.")
            text += _t(L, " Being near is not proof of going in.", " पास होना अंदर जाने का सबूत नहीं है।",
                       " அருகில் இருப்பது உள்ளே போனதற்கு சான்று அல்ல.", " ಹತ್ತಿರ ಇರುವುದು ಒಳಗೆ ಹೋದದ್ದಕ್ಕೆ ಸಾಕ್ಷಿ ಅಲ್ಲ.")
        trucks = sorted({x["truck_id"] for x in stops} | {x["truck_id"] for x in ignored})
        return Reply(text, L, [FleetFilter(truck_ids=trucks, metric="warnings", title="Stops and advice")], "stops")

    def _signs_summary(self) -> Reply:
        L = self.lang
        if not self.store.signs.enabled:
            return Reply(
                _t(L, "The street-photo sign check is off. It needs a free Mapillary token on the server.",
                   "सड़क-फ़ोटो बोर्ड जाँच बंद है। सर्वर पर मुफ़्त Mapillary टोकन चाहिए।",
                   "சாலைப் புகைப்பட பலகை சோதனை அணைந்துள்ளது. சர்வரில் இலவச Mapillary டோக்கன் தேவை.",
                   "ರಸ್ತೆ ಫೋಟೋ ಫಲಕ ಪರಿಶೀಲನೆ ಆಫ್ ಆಗಿದೆ. ಸರ್ವರ್‌ನಲ್ಲಿ ಉಚಿತ Mapillary ಟೋಕನ್ ಬೇಕು."),
                L, [], "signs",
            )
        per: dict[str, int] = {}
        with self.store.lock:
            for tid, lt in self.store.trucks.items():
                per[tid] = len(self.store.signs.unverified_on_route(lt.route, lt.km))
        total = sum(per.values())
        if not total:
            return Reply(
                _t(L, "No unverified signs on the trucks' routes right now.", "अभी ट्रकों के रास्तों पर कोई अपुष्ट बोर्ड नहीं है।", "இப்போது லாரிகளின் வழிகளில் உறுதி செய்யப்படாத பலகை எதுவும் இல்லை.", "ಈಗ ಲಾರಿಗಳ ದಾರಿಗಳಲ್ಲಿ ಖಚಿತವಾಗದ ಫಲಕ ಯಾವುದೂ ಇಲ್ಲ."),
                L, [], "signs",
            )
        worst = max(per, key=per.get)
        return Reply(
            _t(L, f"{total} unverified sign{'s' if total > 1 else ''} from street photos on the trucks' routes, {per[worst]} on {worst}'s route. Check them in the street-photo signs panel.",
               f"ट्रकों के रास्तों पर सड़क की फ़ोटो से {num(total, L)} अपुष्ट बोर्ड हैं, {worst} के रास्ते पर {num(per[worst], L)}। इन्हें सड़क-फ़ोटो बोर्ड वाले हिस्से में जाँचिए।",
               f"லாரிகளின் வழிகளில் சாலைப் புகைப்படங்களிலிருந்து {num(total, L)} உறுதி செய்யப்படாத பலகைகள், {worst} வழியில் {num(per[worst], L)}. அவற்றை சாலைப் புகைப்பட பலகைகள் பகுதியில் சரிபாருங்கள்.",
               f"ಲಾರಿಗಳ ದಾರಿಗಳಲ್ಲಿ ರಸ್ತೆ ಫೋಟೋಗಳಿಂದ {num(total, L)} ಖಚಿತವಾಗದ ಫಲಕಗಳು, {worst} ದಾರಿಯಲ್ಲಿ {num(per[worst], L)}. ಅವನ್ನು ರಸ್ತೆ ಫೋಟೋ ಫಲಕಗಳ ವಿಭಾಗದಲ್ಲಿ ಪರಿಶೀಲಿಸಿ."),
            L, [FleetFocus(truck_id=worst)], "signs",
        )

    def _food_summary(self) -> Reply:
        """Fleet desk: where the drivers stopped to eat, and the next meal stops on their routes."""
        L = self.lang
        food = self.store.food
        visits = food.visits(limit=10)
        picks = {}
        with self.store.lock:
            for tid, lt in self.store.trucks.items():
                if lt.status in ("driving", "paused", "held"):
                    p = food.next_pick(lt)
                    if p:
                        picks[tid] = p
        bits = []
        if visits:
            v = visits[0]
            mins = num(round(v["minutes"]), L)
            bits.append(_t(L, f"Last food stop: {v['truck_id']} at {v['name']}, {round(v['minutes'])} minutes.",
                           f"आख़िरी खाने का स्टॉप: {v['truck_id']}, {v['name']} पर, {mins} मिनट।",
                           f"கடைசி உணவு நிறுத்தம்: {v['truck_id']}, {v['name']}ல், {mins} நிமிடம்.",
                           f"ಕೊನೆಯ ಊಟದ ನಿಲುಗಡೆ: {v['truck_id']}, {v['name']}ನಲ್ಲಿ, {mins} ನಿಮಿಷ."))
        for tid, p in list(picks.items())[:2]:
            km = num(round(p["km"]), L)
            bits.append(_t(L, f"{tid}'s next meal stop: {p['name']} in {round(p['km'])} km.", f"{tid} का अगला खाने का स्टॉप: {p['name']}, {km} किलोमीटर पर।",
                           f"{tid} அடுத்த உணவு நிறுத்தம்: {p['name']}, {km} கிலோமீட்டரில்.", f"{tid} ಮುಂದಿನ ಊಟದ ನಿಲುಗಡೆ: {p['name']}, {km} ಕಿಲೋಮೀಟರ್‌ನಲ್ಲಿ."))
        if not bits:
            bits.append(_t(L, "No food stops yet. The food panel shows the places on each truck's route.", "अभी तक कोई खाने का स्टॉप नहीं। फ़ूड पैनल में हर ट्रक के रास्ते की जगहें हैं।",
                           "இதுவரை உணவு நிறுத்தம் இல்லை. உணவு பகுதியில் ஒவ்வொரு லாரியின் வழியிலுள்ள இடங்கள் உள்ளன.", "ಇನ್ನೂ ಊಟದ ನಿಲುಗಡೆ ಇಲ್ಲ. ಫುಡ್ ಪ್ಯಾನೆಲ್‌ನಲ್ಲಿ ಪ್ರತಿ ಲಾರಿಯ ದಾರಿಯ ಸ್ಥಳಗಳಿವೆ."))
        return Reply(" ".join(bits), L, [], "food_summary")

    def _summary(self, s: dict) -> Reply:
        L = self.lang
        t = s["total"]
        km = round(t["km"] / 10) * 10
        inr = round(t["fuel_inr"] / 1000)
        text = _t(
            L,
            f"Last 7 days: {t['trips']} trips, about {km} km, roughly {round(t['fuel_l'])} litres of diesel, about {inr} thousand rupees. {t['warnings']} warnings and {t['reports']} hazard reports.",
            f"पिछले सात दिन: {num(t['trips'], L)} ट्रिप, लगभग {num(km, L)} किलोमीटर, करीब {num(round(t['fuel_l']), L)} लीटर डीज़ल, लगभग {num(inr, L)} हज़ार रुपये। {num(t['warnings'], L)} चेतावनी और {num(t['reports'], L)} ख़तरे की रिपोर्ट।",
            f"கடந்த ஏழு நாட்கள்: {num(t['trips'], L)} பயணங்கள், சுமார் {num(km, L)} கிலோமீட்டர், {num(round(t['fuel_l']), L)} லிட்டர் டீசல், சுமார் {num(inr, L)} ஆயிரம் ரூபாய். {num(t['warnings'], L)} எச்சரிக்கைகள், {num(t['reports'], L)} ஆபத்து புகார்கள்.", f"ಕಳೆದ ಏಳು ದಿನ: {num(t['trips'], L)} ಟ್ರಿಪ್, ಸುಮಾರು {num(km, L)} ಕಿಲೋಮೀಟರ್, ಸುಮಾರು {num(round(t['fuel_l']), L)} ಲೀಟರ್ ಡೀಸೆಲ್, ಸುಮಾರು {num(inr, L)} ಸಾವಿರ ರೂಪಾಯಿ. {num(t['warnings'], L)} ಎಚ್ಚರಿಕೆ ಮತ್ತು {num(t['reports'], L)} ಅಪಾಯದ ವರದಿ.",
        )
        return Reply(text, L, [FleetFilter(truck_ids=list(TRUCKS), metric="km", title="Last 7 days")], "summary")

    def _warnings(self, s: dict) -> Reply:
        L = self.lang
        rows = sorted(s["trucks"].values(), key=lambda p: -p["warnings"])
        flagged = [p for p in rows if p["warnings"] > 0]
        if not flagged:
            return Reply(_t(L, "No warnings this week.", "इस हफ़्ते कोई चेतावनी नहीं।", "இந்த வாரம் எச்சரிக்கை இல்லை.", "ಈ ವಾರ ಯಾವುದೇ ಎಚ್ಚರಿಕೆ ಇಲ್ಲ."), L, [], "warnings")
        top = flagged[0]
        name = top["driver"].split()[0]
        if L == "hi":
            name = self._hi_name(name)
        elif L == "ta":
            name = self._ta_name(name)
        elif L == "kn":
            name = self._kn_name(name)
        lane = top["warnings_by_kind"].get("lane_drift", 0)
        text = _t(
            L,
            f"{len(flagged)} trucks had warnings. Most: {name}, {top['warnings']}, {lane} of them lane drift.",
            f"{num(len(flagged), L)} ट्रकों को चेतावनी मिली। सबसे ज़्यादा {name} को, {num(top['warnings'], L)}, जिनमें {num(lane, L)} लेन से हटने की।",
            f"{num(len(flagged), L)} லாரிகளுக்கு எச்சரிக்கை. அதிகம் {name}, {num(top['warnings'], L)}, அதில் {num(lane, L)} லேன் விலகல்.", f"{num(len(flagged), L)} {'ಲಾರಿಗೆ' if len(flagged) == 1 else 'ಲಾರಿಗಳಿಗೆ'} ಎಚ್ಚರಿಕೆ ಬಂತು. ಹೆಚ್ಚು {name}, {num(top['warnings'], L)}, ಅದರಲ್ಲಿ {num(lane, L)} ಲೇನ್ ಜಾರಿದ್ದು.",
        )
        return Reply(text, L, [FleetFilter(truck_ids=[p["id"] for p in flagged], metric="warnings", title="Trucks with warnings")], "warnings")

    def _fuel(self, s: dict) -> Reply:
        L = self.lang
        t = s["total"]
        rows = sorted(s["trucks"].values(), key=lambda p: -p["fuel_l"])
        top = rows[0]
        name = top["driver"].split()[0]
        if L == "hi":
            name = self._hi_name(name)
        elif L == "ta":
            name = self._ta_name(name)
        elif L == "kn":
            name = self._kn_name(name)
        inr = round(t["fuel_inr"] / 1000)
        text = _t(
            L,
            f"Estimated diesel: {round(t['fuel_l'])} litres, about {inr} thousand rupees. {name}'s truck used the most, {round(top['fuel_l'])} litres.",
            f"अनुमानित डीज़ल: {num(round(t['fuel_l']), L)} लीटर, लगभग {num(inr, L)} हज़ार रुपये। सबसे ज़्यादा {name} के ट्रक ने, {num(round(top['fuel_l']), L)} लीटर।",
            f"மதிப்பீட்டு டீசல்: {num(round(t['fuel_l']), L)} லிட்டர், சுமார் {num(inr, L)} ஆயிரம் ரூபாய். அதிகம் {name} லாரி, {num(round(top['fuel_l']), L)} லிட்டர்.", f"ಅಂದಾಜು ಡೀಸೆಲ್: {num(round(t['fuel_l']), L)} ಲೀಟರ್, ಸುಮಾರು {num(inr, L)} ಸಾವಿರ ರೂಪಾಯಿ. ಅತಿ ಹೆಚ್ಚು {name} ಲಾರಿ, {num(round(top['fuel_l']), L)} ಲೀಟರ್.",
        )
        return Reply(text, L, [FleetFilter(truck_ids=list(TRUCKS), metric="fuel", title="Estimated diesel")], "fuel")

    def _distance(self, s: dict) -> Reply:
        L = self.lang
        rows = sorted(s["trucks"].values(), key=lambda p: -p["km"])
        parts = []
        for p in rows:
            name = p["driver"].split()[0]
            if L == "hi":
                name = self._hi_name(name)
            elif L == "ta":
                name = self._ta_name(name)
            elif L == "kn":
                name = self._kn_name(name)
            parts.append(f"{name} {num(round(p['km']), L)}")
        text = _t(L, "Kilometres this week: " + ", ".join(parts) + ".", "इस हफ़्ते किलोमीटर: " + ", ".join(parts) + "।", "இந்த வார கிலோமீட்டர்: " + ", ".join(parts) + ".", "ಈ ವಾರದ ಕಿಲೋಮೀಟರ್: " + ", ".join(parts) + ".")
        return Reply(text, L, [FleetFilter(truck_ids=list(TRUCKS), metric="km", title="Distance this week")], "distance")

    def _reports(self) -> Reply:
        L = self.lang
        mine = [r for r in self.store.list_restrictions() if r.source == "driver"]
        if not mine:
            return Reply(_t(L, "No driver reports yet.", "अभी तक ड्राइवरों की कोई रिपोर्ट नहीं।", "இதுவரை டிரைவர் புகார் இல்லை.", "ಇನ್ನೂ ಚಾಲಕರ ವರದಿ ಇಲ್ಲ."), L, [], "reports")
        r = max(mine, key=lambda x: x.created_at)
        who = TRUCKS[r.reported_by].driver.split()[0] if r.reported_by in TRUCKS else "a driver"
        if L == "hi":
            who = self._hi_name(who)
        elif L == "ta":
            who = self._ta_name(who)
        elif L == "kn":
            who = self._kn_name(who)
        rd = road(geo.EDGES[r.edge_id].road, L) if r.edge_id else ""
        val = f" {num(r.value, L)}" if r.value is not None else ""
        text = _t(
            L,
            f"{len(mine)} driver report{'s' if len(mine) > 1 else ''}. Latest: {who} reported {label(r.kind, L)}{val} on {rd}.",
            f"ड्राइवरों की {num(len(mine), L)} रिपोर्ट। ताज़ा: {who} ने {rd} पर {label(r.kind, L)}{val} बताया।",
            f"{num(len(mine), L)} டிரைவர் புகார்கள். சமீபத்தியது: {who}, {rd} இல் {label(r.kind, L)}{val}.", f"{num(len(mine), L)} ಚಾಲಕರ ವರದಿಗಳು. ಇತ್ತೀಚಿನದು: {who}, {rd} ನಲ್ಲಿ {label(r.kind, L)}{val}.",
        )
        return Reply(text, L, [FocusMap(lat=r.lat, lng=r.lng, zoom=12)], "reports")

    def _where(self) -> Reply:
        L = self.lang
        parts = []
        for tid, lt in self.store.trucks.items():
            lat, lng = lt.position()
            near = nearest_place(lat, lng)
            name = TRUCKS[tid].driver.split()[0]
            if L == "hi":
                name = self._hi_name(name)
            elif L == "ta":
                name = self._ta_name(name)
            elif L == "kn":
                name = self._kn_name(name)
            where = place(near, L)
            st = {
                "idle": _t(L, "not started", "अभी शुरू नहीं", "தொடங்கவில்லை", "ಇನ್ನೂ ಪ್ರಾರಂಭವಾಗಿಲ್ಲ"),
                "arrived": _t(L, "arrived", "पहुँच गया", "வந்துவிட்டது", "ತಲುಪಿದೆ"),
                "held": _t(L, "stopped", "रुका हुआ", "நிற்கிறது", "ನಿಂತಿದೆ"),
                "paused": _t(L, "paused", "रुका हुआ", "நிற்கிறது", "ನಿಂತಿದೆ"),
                "driving": _t(L, "driving", "चल रहा है", "ஓடுகிறது", "ಚಲಿಸುತ್ತಿದೆ"),
            }[lt.status]
            parts.append(_t(L, f"{name} near {where}, {st}", f"{name} {where} के पास, {st}", f"{name} {where} அருகில், {st}", f"{name} {where} ಬಳಿ, {st}"))
        sep = _t(L, ". ", "। ", ". ", ". ")
        end = _t(L, ".", "।", ".", ".")
        return Reply(sep.join(parts) + end, L, [FleetFilter(truck_ids=list(TRUCKS), metric="live", title="Live positions")], "where")

    def _truck_detail(self, tid: str, s: dict) -> Reply:
        L = self.lang
        p = s["trucks"][tid]
        lt = self.store.trucks[tid]
        lat, lng = lt.position()
        name = p["driver"].split()[0]
        if L == "hi":
            name = self._hi_name(name)
        elif L == "ta":
            name = self._ta_name(name)
        elif L == "kn":
            name = self._kn_name(name)
        text = _t(
            L,
            f"{name}: {p['trips']} trips, {round(p['km'])} km this week, {p['warnings']} warnings, about {round(p['fuel_l'])} litres of diesel.",
            f"{name}: इस हफ़्ते {num(p['trips'], L)} ट्रिप, {num(round(p['km']), L)} किलोमीटर, {num(p['warnings'], L)} चेतावनी, लगभग {num(round(p['fuel_l']), L)} लीटर डीज़ल।",
            f"{name}: இந்த வாரம் {num(p['trips'], L)} பயணங்கள், {num(round(p['km']), L)} கிலோமீட்டர், {num(p['warnings'], L)} எச்சரிக்கைகள், சுமார் {num(round(p['fuel_l']), L)} லிட்டர் டீசல்.", f"{name}: ಈ ವಾರ {num(p['trips'], L)} ಟ್ರಿಪ್, {num(round(p['km']), L)} ಕಿಲೋಮೀಟರ್, {num(p['warnings'], L)} ಎಚ್ಚರಿಕೆ, ಸುಮಾರು {num(round(p['fuel_l']), L)} ಲೀಟರ್ ಡೀಸೆಲ್.",
        )
        return Reply(text, L, [FleetFocus(truck_id=tid), FocusMap(lat=lat, lng=lng, zoom=11)], "truck")
