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
import uuid
from dataclasses import dataclass, field

from voqalize.sdk import Action

from . import geo
from .actions import (
    AddHazardPin,
    ClearCard,
    ConfirmReport,
    FleetFilter,
    FleetFocus,
    FocusMap,
    SetLanguage,
    ShowRoute,
    ShowWarning,
    TripState,
)
from .geo import NODES, TRUCKS, Restriction
from .lang import SUPPORTED, detect, num, parse_number
from .retrieval import retrieve
from .store import Store

SENSOR = "[sensor]"


@dataclass
class Reply:
    text: str
    lang: str
    actions: list[Action] = field(default_factory=list)
    intent: str = ""


# ─── vocabulary ───────────────────────────────────────────────────────────

KIND_LABEL = {
    "low_clearance": {"en": "low bridge", "hi": "नीचा पुल", "ta": "தாழ்வான பாலம்"},
    "weight_limit": {"en": "weight limit", "hi": "वज़न सीमा", "ta": "எடை வரம்பு"},
    "road_closed": {"en": "road closed", "hi": "सड़क बंद", "ta": "சாலை மூடல்"},
    "no_entry": {"en": "no entry for trucks", "hi": "ट्रकों की नो एंट्री", "ta": "லாரிகளுக்கு நோ என்ட்ரி"},
    "police_check": {"en": "police check", "hi": "पुलिस चेकिंग", "ta": "போலீஸ் சோதனை"},
    "accident": {"en": "accident", "hi": "दुर्घटना", "ta": "விபத்து"},
    "pothole": {"en": "potholes", "hi": "गड्ढे", "ta": "பள்ளங்கள்"},
    "construction": {"en": "construction work", "hi": "निर्माण कार्य", "ta": "கட்டுமான பணி"},
    "waterlogging": {"en": "waterlogging", "hi": "जलभराव", "ta": "தண்ணீர் தேக்கம்"},
}

ROAD_SPOKEN = {
    "NH44": {"hi": "एन एच चवालीस", "ta": "என் எச் நாற்பத்தி நான்கு"},
    "UER-II": {"hi": "यू ई आर टू", "ta": "யு இ ஆர் டூ"},
    "Dwarka Expressway": {"hi": "द्वारका एक्सप्रेसवे", "ta": "துவாரகா எக்ஸ்பிரஸ்வே"},
    "NH48": {"hi": "एन एच अड़तालीस", "ta": "என் எச் நாற்பத்தி எட்டு"},
    "KMP Expressway": {"hi": "के एम पी एक्सप्रेसवे", "ta": "கே எம் பி எக்ஸ்பிரஸ்வே"},
    "Outer Ring Road": {"hi": "आउटर रिंग रोड", "ta": "அவுட்டர் ரிங் ரோடு"},
    "Ring Road": {"hi": "रिंग रोड", "ta": "ரிங் ரோடு"},
    "NH9 Rohtak Road": {"hi": "रोहतक रोड", "ta": "ரோதக் ரோடு"},
    "Bahadurgarh link": {"hi": "बहादुरगढ़ लिंक रोड", "ta": "பகதூர்கர் லிங்க் ரோடு"},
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
    "T1": ["gurpreet", "गुरप्रीत", "குர்ப்ரீத்"],
    "T2": ["ramesh", "रमेश", "ரமேஷ்"],
    "T3": ["murugan", "मुरुगन", "முருகன்"],
}


def road(name: str, lang: str) -> str:
    return ROAD_SPOKEN.get(name, {}).get(lang, name)


def place(node_id: str, lang: str) -> str:
    return PLACE_SPOKEN.get(node_id, {}).get(lang, NODES[node_id].name)


def label(kind: str, lang: str) -> str:
    return KIND_LABEL.get(kind, {}).get(lang, kind.replace("_", " "))


def nearest_place(lat: float, lng: float) -> str:
    return min(NODES.values(), key=lambda n: geo.haversine_km((lat, lng), n.pos)).id


def _has(text: str, words: list[str]) -> bool:
    t = text.lower()
    for w in words:
        if re.fullmatch(r"[a-z' ]+", w):
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t):
                return True
        elif w in t:
            return True
    return False


# Hazard words, checked in this order (the first match wins).
HAZARD_WORDS: list[tuple[str, list[str]]] = [
    ("weight_limit", ["weight", "ton", "tons", "tonne", "tonnes", "टन", "वज़न", "वजन", "भार", "wajan", "vajan", "எடை", "டன்"]),
    ("no_entry", ["no entry", "नो एंट्री", "प्रवेश निषेध", "entry band", "நோ என்ட்ரி", "நுழைவு இல்லை"]),
    ("low_clearance", [
        "low bridge", "bridge", "underpass", "clearance", "height", "overhead", "flyover",
        "पुल", "अंडरपास", "ऊंचाई", "ऊँचाई", "ऊंचा", "हाइट", "pul", "oonchai", "unchai", "uchai", "height",
        "பாலம்", "உயரம்", "சுரங்கப்பாதை", "அண்டர்பாஸ்", "ஹைட்",
    ]),
    ("road_closed", ["closed", "blocked", "road block", "बंद", "रास्ता बंद", "sadak band", "rasta band", "மூடப்பட்", "மூடல்", "அடைப்பு", "மூடியிருக்கு"]),
    ("police_check", ["police", "checking", "checkpost", "पुलिस", "चेकिंग", "நாக்கா", "போலீஸ்", "சோதனை", "செக்கிங்"]),
    ("accident", ["accident", "crash", "एक्सीडेंट", "दुर्घटना", "टक्कर", "விபத்து", "ஆக்சிடென்ட்"]),
    ("pothole", ["pothole", "potholes", "गड्ढा", "गड्ढे", "gaddha", "gadde", "பள்ளம்"]),
    ("construction", ["construction", "road work", "निर्माण", "काम चल", "கட்டுமான", "வேலை நடக்"]),
    ("waterlogging", ["waterlogging", "flooded", "water logging", "जलभराव", "पानी भरा", "paani bhara", "தண்ணீர் தேக்க", "வெள்ளம்"]),
]

QUESTION_WORDS = ["?", "is there", "any ", "kya", "क्या", "कोई", "koi", "ஏதாவது", "இருக்கா", "உள்ளதா", "இருக்கிறதா"]

W = {
    "start": ["start", "begin", "navigate", "let's go", "lets go", "go to", "route", "शुरू", "चलो", "चलें", "रास्ता", "रूट", "shuru", "chalo", "raasta", "rasta", "தொடங்கு", "ஆரம்பி", "போகலாம்", "வழி", "ரூட்"],
    "ahead": ["ahead", "next", "coming up", "on the way", "on my route", "आगे", "रास्ते में", "aage", "raaste", "raste", "முன்னால்", "அடுத்து", "வழியில்"],
    "far": ["how far", "distance", "eta", "how long", "remaining", "reach", "कितना", "कितनी", "दूर", "कब", "पहुँच", "पहुंच", "kitna", "kitni", "door", "kab", "pahunch", "எவ்வளவு", "தூரம்", "எப்போது", "நேரம்"],
    "reroute": ["another route", "other route", "different route", "reroute", "alternate", "दूसरा रास्ता", "दूसरा रूट", "doosra", "dusra", "வேறு வழி", "மாற்று வழி"],
    "pause": ["stop", "pause", "wait", "रुको", "रोको", "ruko", "roko", "நிறுத்து", "நில்லு"],
    "resume": ["resume", "continue", "carry on", "आगे बढ़ो", "चलते रहो", "chalte raho", "தொடரு", "தொடர்ந்து"],
    "yes": ["yes", "yeah", "yep", "ok", "okay", "sure", "save", "correct", "haan", "han", "ha", "hanji", "sahi", "theek", "thik", "हाँ", "हां", "हा", "जी", "ठीक", "सही", "सेव", "ஆம்", "ஆமா", "சரி", "சேவ்", "ஓகே"],
    "no": ["no", "nope", "cancel", "don't", "dont", "wrong", "nahi", "nahin", "mat", "galat", "नहीं", "नही", "ना", "मत", "गलत", "இல்லை", "வேண்டாம்", "தவறு", "கேன்சல்"],
    "help": ["help", "what can you", "madad", "मदद", "क्या कर सकते", "உதவி"],
    "summary": ["summary", "overview", "report", "today", "this week", "how is", "how's", "status", "सारांश", "रिपोर्ट", "हाल", "आज", "हफ्ते", "हफ़्ते", "सारा", "saransh", "aaj", "சுருக்கம்", "அறிக்கை", "நிலை", "இன்று"],
    "warnings": ["warning", "warnings", "violation", "violations", "alert", "alerts", "unsafe", "चेतावनी", "वार्निंग", "गलती", "warning", "எச்சரிக்கை", "வார்னிங்"],
    "fuel": ["fuel", "diesel", "cost", "spend", "डीजल", "डीज़ल", "ईंधन", "खर्च", "kharcha", "டீசல்", "எரிபொருள்", "செலவு"],
    "distance": ["distance", "km", "kilometre", "kilometer", "how much did", "दूरी", "किलोमीटर", "चले", "தூரம்", "கிலோமீட்டர்"],
    "reports": ["reported", "reports", "drivers report", "driver report", "ड्राइवरों ने", "ड्राइवर ने", "डराइवर", "டிரைவர்கள்", "டிரைவர் புகார்", "hazard", "hazards", "restriction", "restrictions", "रिपोर्ट किया", "खतरे", "ख़तरे", "पाबंदी", "புகார்", "ஆபத்து"],
    "where": ["where", "location", "live", "कहाँ", "कहां", "kahan", "எங்கே", "இருப்பிடம்"],
    "all": ["show all", "everyone", "all trucks", "reset", "सब दिखाओ", "सारे ट्रक", "எல்லா", "அனைத்து"],
}

SMALL = {
    "greet": ["hello", "hi", "hey", "hallo", "hullo", "good morning", "good afternoon", "good evening", "namaste", "namaskar", "namaskaar", "ram ram", "sat sri akal", "jai hind", "salaam", "salam", "vanakkam",
              "नमस्ते", "नमस्कार", "नमस्कर", "नमसते", "नमस्त", "प्रणाम", "आदाब", "हेलो", "हैलो", "हलो", "हेल्लो", "हैल्लो", "हाय", "राम राम", "सत श्री अकाल", "जय हिंद", "सलाम", "गुड मॉर्निंग", "गुड इवनिंग", "गुड मॉर्निंग",
              "வணக்கம்", "ஹலோ", "ஹாய்", "குட் மார்னிங்", "குட் ஈவினிங்"],
    "hear": ["can you hear", "hear me", "do you understand", "can you understand", "understand me", "samajh aa raha", "samajh raha", "samajh rahe", "samajh sakte", "sun sakte", "are you there", "are you listening", "are you with me", "is anyone there", "testing", "mic check", "sunai", "sunayi", "sun rahe", "sun rahi", "sun raha", "awaaz", "awaz",
             "सुनाई", "समझ आ रहा", "समझ आ रही", "समझ में आ रहा", "समझ पा रहे", "समझ पा रही", "समझ रहे", "समझ रही", "समझ सकते", "समझ सकती", "समझते हो", "समझते हैं", "समझ आता", "समझता है", "समझती है", "सुन रहे", "सुन रही", "सुन रहा", "सुन पा", "सुन सकते", "सुन सकती", "सुन सकता", "सुन लो", "सुनिए", "सुन भी", "आवाज़", "आवाज", "कोई है", "आप वहाँ", "आप वहां", "टेस्टिंग", "सुनो",
             "புரியுதா", "புரிகிறதா", "புரிஞ்சுதா", "புரிந்து கொள்ள", "கேட்கிறதா", "கேக்குதா", "கேட்குதா", "கேட்குதா", "கேக்கிறதா", "இருக்கீங்களா", "இருக்கிறீர்களா", "குரல் கேட்", "டெஸ்டிங்"],
    "thanks": ["thank", "thanks", "thank you", "dhanyavad", "dhanyavaad", "shukriya", "shukria", "धन्यवाद", "शुक्रिया", "थैंक", "थैंक्स", "आभार", "நன்றி", "நன்றிங்க", "தேங்க்ஸ்"],
    "bye": ["bye", "goodbye", "good night", "see you", "alvida", "chalta hu", "chalta hoon", "रखता हूँ", "रखता हूं", "अलविदा", "फिर मिलते", "गुड नाइट", "शुभ रात्रि", "बाय", "பை", "குட் நைட்", "போய்ட்டு வரேன்", "பிறகு பார்க்கலாம்"],
    "who": ["who are you", "your name", "what are you", "what is your name", "tum kaun", "aap kaun", "tumhara naam", "aapka naam", "तुम कौन", "आप कौन", "तुम्हारा नाम", "आपका नाम", "तू कौन", "நீ யார்", "நீங்க யார்", "உன் பெயர்", "உங்கள் பெயர்", "நீங்கள் யார்"],
    "howru": ["how are you", "how r you", "kaise ho", "kaise hain", "kaisa hai", "aap kaise", "क्या हाल", "कैसे हो", "कैसे हैं", "कैसी हो", "कैसा है", "नमस्ते कैसे", "எப்படி இருக்கீங்க", "எப்படி இருக்க", "நலமா", "சௌக்கியமா"],
    "ack": ["ok", "okay", "alright", "got it", "fine", "accha", "achha", "theek hai", "thik hai", "ठीक है", "अच्छा", "ठीक", "बढ़िया", "समझ गया", "समझ गयी", "சரி", "ஓகே", "புரிந்தது", "சரிங்க"],
    "whereami": ["where am i", "my location", "mein kahan", "main kahan", "mai kahan", "मैं कहाँ", "मैं कहां", "मै कहाँ", "मै कहां", "मेरी लोकेशन", "मेरी जगह", "நான் எங்கே", "என் இடம்", "என் இருப்பிடம்"],
    "offtopic": ["weather", "music", "song", "joke", "news", "cricket", "movie", "mausam", "gaana", "gana", "चुटकुला", "मौसम", "गाना", "गाने", "संगीत", "समाचार", "खबर", "क्रिकेट", "फिल्म", "வானிலை", "பாட்டு", "பாடல்", "ஜோக்", "செய்தி"],
    "tired": ["sleepy", "tired", "neend", "thak", "नींद", "थक", "सुस्त", "தூக்கம்", "களைப்பு", "சோர்வு"],
}

REPORTED_WORDS = [
    "has been reported", "have been reported", "been reported", "reported on", "reports on", "reports ahead", "any reports", "what reports", "reports on my route",
    "what did drivers", "what do drivers", "drivers say", "drivers reported", "driver reports",
    "रिपोर्ट हुआ", "रिपोर्ट हुई", "रिपोर्ट किया गया", "क्या रिपोर्ट", "कोई रिपोर्ट", "रिपोर्ट्स", "रिपोर्ट बताओ", "ड्राइवरों ने", "ड्राइवर ने क्या", "किसी ने बताया", "क्या बताया गया",
    "என்ன புகார்", "புகார்கள்", "ரிப்போர்ட்ஸ்", "ரிப்போர்ட் ஆகி", "டிரைவர்கள் என்ன", "யாராவது சொன்னாங்களா",
]
STILL_THERE = ["still there", "still here", "it is there", "it's there", "yes it is there", "அभी भी है", "अभी भी है", "अब भी है", "वहीं है", "वो है", "இன்னும் இருக்கு", "இன்னும் உள்ளது", "இன்னும் இருக்கிறது"]
GONE = ["it's gone", "its gone", "is gone", "not there", "no longer", "removed", "cleared", "not anymore", "nahi hai", "अब नहीं", "हट गया", "हट गई", "हटा दिया", "ख़त्म हो गया", "खत्म हो गया", "वहाँ नहीं", "वहां नहीं", "இப்போ இல்ல", "இப்போது இல்லை", "இல்லை இப்போ", "நீக்கப்பட்டது", "போயிடுச்சு"]

LANG_SWITCH = {
    "hi": ["hindi", "हिंदी", "हिन्दी", "இந்தி", "ஹிந்தி"],
    "ta": ["tamil", "तमिल", "தமிழ"],
    "en": ["english", "अंग्रेज़ी", "अंग्रेजी", "इंग्लिश", "ஆங்கிலம்", "இங்கிலீஷ்"],
}


def _t(lang: str, en: str, hi: str, ta: str) -> str:
    return {"en": en, "hi": hi, "ta": ta}.get(lang, en)


class CoPilot:
    """One caller's conversation. Holds only what this conversation needs (the
    language, a report waiting for a yes); everything shared lives in the store."""

    def __init__(self, store: Store, role: str = "driver", truck_id: str = "T2", lang: str | None = None) -> None:
        self.store = store
        self.role = "manager" if role == "manager" else "driver"
        self.truck_id = truck_id if truck_id in TRUCKS else "T2"
        self.lang = lang if lang in SUPPORTED else (TRUCKS[self.truck_id].lang if self.role == "driver" else "en")
        self.pending: dict | None = None
        self.last_warning: str | None = None
        self.misses = 0
        self.last_approach: str | None = None

    # ─── entry points ─────────────────────────────────────────────────

    def greet(self) -> Reply:
        L = self.lang
        if self.role == "manager":
            return Reply(
                _t(
                    L,
                    "Fleet desk here. Ask me for today's summary, warnings, fuel, or where a truck is.",
                    "फ़्लीट डेस्क। आज का सारांश, चेतावनी, डीज़ल या किसी ट्रक की जगह पूछिए।",
                    "ஃப்ளீட் டெஸ்க். இன்றைய சுருக்கம், எச்சரிக்கைகள், டீசல், அல்லது லாரி எங்கே என்று கேளுங்கள்.",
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
                f"வணக்கம் {self._ta_name(first)}. நான் உங்கள் கோ-பைலட். பயணம் தொடங்கு, முன்னால் என்ன, அல்லது ஆபத்தை சொல்லுங்கள்.",
            ),
            L,
            [SetLanguage(lang=L)],
            intent="greet",
        )

    def handle(self, text: str, heard_lang: str = "") -> Reply:
        text = (text or "").strip()
        if text.lower().startswith(SENSOR):
            return self._sensor(text[len(SENSOR):].strip())
        lang = self._pick_lang(text, heard_lang)
        switched = None
        for code, words in LANG_SWITCH.items():
            if _has(text, words) and re.search(r"(speak|talk|bolo|बोलो|बात|में|mein|switch|change|பேசு|பேசுங்க|ல்)", text.lower()):
                switched = code
        if switched:
            self.lang = switched
            return Reply(
                _t(switched, "Okay, I'll speak English.", "ठीक है, अब हिंदी में बात करेंगे।", "சரி, இனி தமிழில் பேசுவோம்."),
                switched,
                [SetLanguage(lang=switched)],
                intent="language",
            )
        if lang != self.lang:
            self.lang = lang
        reply = self._manager(text) if self.role == "manager" else self._driver(text)
        if reply.intent != "fallback":
            self.misses = 0
        return reply

    # ─── language ─────────────────────────────────────────────────────

    def _pick_lang(self, text: str, heard: str) -> str:
        heard = (heard or "").split("-")[0].lower()
        guess = detect(text, self.lang)
        # Script is the strongest evidence; trust it over the recogniser's tag.
        if guess in ("hi", "ta") and guess != "en":
            return guess
        if heard in SUPPORTED:
            return heard
        # One short English word ("ok", "yes") should not flip a Hindi call to English.
        if guess == "en" and len(text.split()) <= 2:
            return self.lang
        return guess

    @staticmethod
    def _hi_name(first: str) -> str:
        return {"Gurpreet": "गुरप्रीत", "Ramesh": "रमेश", "Murugan": "मुरुगन"}.get(first, first)

    @staticmethod
    def _ta_name(first: str) -> str:
        return {"Gurpreet": "குர்ப்ரீத்", "Ramesh": "ரமேஷ்", "Murugan": "முருகன்"}.get(first, first)

    # ─── driver ───────────────────────────────────────────────────────

    def _driver(self, text: str) -> Reply:
        L = self.lang
        if self.pending:
            if _has(text, W["no"]):
                self.pending = None
                return Reply(_t(L, "Okay, not saved.", "ठीक है, सेव नहीं किया।", "சரி, சேமிக்கவில்லை."), L, [ClearCard()], "report_cancel")
            if self.pending.get("value") is None and self.pending["kind"] in ("low_clearance", "weight_limit"):
                v = parse_number(text)
                if v is not None:
                    self.pending["value"] = v
                    self.pending["text"] = f"{self.pending.get('text', '')} {text}".strip()
                    return self._confirm_pending()
            if _has(text, W["yes"]):
                return self._save_pending()
        kind = self._hazard_kind(text)
        is_question = _has(text, QUESTION_WORDS)
        if self.last_approach and _has(text, STILL_THERE):
            return self._vote(True)
        if self.last_approach and _has(text, GONE):
            return self._vote(False)
        if _has(text, REPORTED_WORDS):
            return self._reported(text, kind)
        if kind and not is_question:
            return self._start_report(kind, text)
        if _has(text, W["help"]):
            return self._help()
        if _has(text, W["reroute"]):
            return self._reroute(asked=True)
        if _has(text, W["pause"]):
            self.store.pause(self.truck_id, True)
            return Reply(_t(L, "Paused.", "रोक दिया।", "நிறுத்தினேன்."), L, [TripState(status="paused")], "pause")
        if _has(text, W["resume"]):
            self.store.pause(self.truck_id, False)
            return Reply(_t(L, "Moving again.", "फिर से चल पड़े।", "மீண்டும் புறப்பட்டோம்."), L, [TripState(status="driving")], "resume")
        if _has(text, W["far"]) and not _has(text, ["start", "शुरू", "தொடங்கு"]):
            return self._how_far()
        if _has(text, W["ahead"]) or (kind and is_question):
            return self._ahead()
        if _has(text, W["start"]):
            return self._start_trip()
        if _has(text, ["why", "क्यों", "kyon", "kyu", "ஏன்"]) and self.last_warning:
            return Reply(self.last_warning, L, [], "why")
        small = self._smalltalk(text)
        if small:
            return small
        return self._fallback()

    # ─── small talk and fallback ──────────────────────────────────────

    def _smalltalk(self, text: str) -> Reply | None:
        """Greetings, "can you hear me", thanks and the like. Short, warm, and always
        ends by pointing back at what the co-pilot is for."""
        L = self.lang
        n = len(text.split())
        manager = self.role == "manager"
        if _has(text, SMALL["hear"]):
            return Reply(_t(L, "Yes, I can hear you clearly. Go ahead.", "जी, आपकी आवाज़ साफ़ सुनाई दे रही है। बोलिए।", "ஆமா, உங்க குரல் தெளிவா கேக்குது. சொல்லுங்க."), L, intent="hear")
        if _has(text, SMALL["thanks"]):
            return Reply(_t(L, "Any time. Drive safe.", "कोई बात नहीं। सुरक्षित चलाइए।", "பரவாயில்லை. பாதுகாப்பா ஓட்டுங்க."), L, intent="thanks")
        if _has(text, SMALL["bye"]):
            return Reply(_t(L, "Bye. Drive safe, I'm here when you need me.", "ठीक है, अलविदा। सुरक्षित चलाइए, ज़रूरत हो तो बुलाइए।", "சரி, பை. பாதுகாப்பா ஓட்டுங்க, தேவைனா கூப்பிடுங்க."), L, intent="bye")
        if _has(text, SMALL["who"]):
            what = _t(
                L,
                "the fleet desk assistant. I answer questions about trips, warnings and diesel." if manager else "Saathi, your truck co-pilot. I keep you off roads your truck can't pass, and I save hazards drivers report.",
                "फ़्लीट डेस्क असिस्टेंट हूँ। ट्रिप, चेतावनी और डीज़ल के सवाल पूछिए।" if manager else "साथी, आपका ट्रक को-पायलट। मैं आपको ऐसे रास्तों से बचाता हूँ जहाँ आपका ट्रक नहीं निकल सकता, और ड्राइवरों के बताए ख़तरे सेव करता हूँ।",
                "ஃப்ளீட் டெஸ்க் உதவியாளர். பயணங்கள், எச்சரிக்கைகள், டீசல் பற்றி கேளுங்க." if manager else "சாத்தி, உங்க லாரி கோ-பைலட். உங்க லாரி போக முடியாத வழிகளை தவிர்க்கிறேன், டிரைவர்கள் சொல்லும் ஆபத்துகளை சேமிக்கிறேன்.",
            )
            return Reply(_t(L, "I'm ", "मैं ", "நான் ") + what, L, intent="who")
        if _has(text, SMALL["howru"]):
            return Reply(_t(L, "I'm good, thanks. How can I help?", "मैं ठीक हूँ, शुक्रिया। बताइए, क्या मदद करूँ?", "நான் நல்லா இருக்கேன். என்ன உதவி வேணும்?"), L, intent="howru")
        if _has(text, SMALL["greet"]) and n <= 6:
            first = TRUCKS[self.truck_id].driver.split()[0]
            who = {"hi": self._hi_name(first) + " जी", "ta": self._ta_name(first)}.get(L, first)
            if manager:
                return Reply(_t(L, "Hello. Ask me about trips, warnings, diesel or a driver.", "नमस्ते। ट्रिप, चेतावनी, डीज़ल या किसी ड्राइवर के बारे में पूछिए।", "வணக்கம். பயணங்கள், எச்சரிக்கைகள், டீசல், டிரைவர் பற்றி கேளுங்க."), L, intent="greet")
            return Reply(_t(L, f"Hello {first}. Ready when you are. Say start trip.", f"नमस्ते {who}। मैं तैयार हूँ। बोलिए, सफ़र शुरू करो।", f"வணக்கம் {who}. நான் தயார். பயணம் தொடங்கு என்று சொல்லுங்க."), L, intent="greet")
        if _has(text, SMALL["tired"]) and not manager:
            return Reply(
                _t(L, "If you feel sleepy, please pull over at the next safe spot and rest. I'll be here.", "अगर नींद आ रही है तो अगली सुरक्षित जगह पर गाड़ी रोककर थोड़ा आराम कर लीजिए। मैं यहीं हूँ।", "தூக்கம் வந்தா அடுத்த பாதுகாப்பான இடத்துல நிறுத்தி ஓய்வு எடுங்க. நான் இங்கதான் இருக்கேன்."),
                L, intent="tired",
            )
        if not manager and _has(text, SMALL["whereami"]):
            lat, lng = self.store.trucks[self.truck_id].position()
            near = nearest_place(lat, lng)
            where = place(near, L) if L != "en" else NODES[near].name
            return Reply(_t(L, f"You're near {where}.", f"आप {where} के पास हैं।", f"நீங்க {where} அருகில் இருக்கீங்க."), L, [FocusMap(lat=lat, lng=lng, zoom=13)], "whereami")
        if _has(text, SMALL["offtopic"]):
            return Reply(
                _t(L, "I can't do that one, I only help with the road. Ask what's ahead or how far.", "वो मैं नहीं कर सकता, मैं सिर्फ़ सड़क में मदद करता हूँ। पूछिए आगे क्या है या कितना दूर है।", "அது என்னால முடியாது, நான் சாலைக்கு மட்டும்தான் உதவுவேன். முன்னால் என்ன, எவ்வளவு தூரம்னு கேளுங்க."),
                L, intent="offtopic",
            )
        if n <= 3 and _has(text, SMALL["ack"] + W["yes"]):
            return Reply(_t(L, "Okay.", "ठीक है।", "சரி."), L, intent="ack")
        return None

    def _fallback(self) -> Reply:
        L = self.lang
        self.misses += 1
        if self.role == "manager":
            return Reply(
                _t(L, "I didn't get that. Try: today's summary, which trucks had warnings, diesel cost, where the trucks are, or a driver's name.",
                   "समझ नहीं आया। आप ये पूछ सकते हैं: आज का सारांश, किन ट्रकों को चेतावनी मिली, डीज़ल का खर्च, ट्रक कहाँ हैं, या किसी ड्राइवर का नाम।",
                   "புரியல. இப்படி கேளுங்க: இன்றைய சுருக்கம், எந்த லாரிக்கு எச்சரிக்கை, டீசல் செலவு, லாரிகள் எங்கே, அல்லது டிரைவர் பெயர்."),
                L, intent="fallback",
            )
        if self.misses == 1:
            return Reply(
                _t(L, "Sorry, say that again? You can ask what's ahead, how far, or report a hazard.",
                   "माफ़ कीजिए, दोबारा बोलिए? आप पूछ सकते हैं आगे क्या है, कितना दूर है, या कोई ख़तरा बता सकते हैं।",
                   "மன்னிக்கவும், மறுபடி சொல்லுங்க? முன்னால் என்ன, எவ்வளவு தூரம்னு கேட்கலாம், இல்லனா ஆபத்தை சொல்லலாம்."),
                L, intent="fallback",
            )
        return Reply(
            _t(L, "I can: start the trip, tell you what's ahead, how far, find another route, or save a hazard, like: low bridge, three and a half metres, here.",
               "मैं ये कर सकता हूँ: सफ़र शुरू करना, आगे क्या है बताना, कितना दूर है, दूसरा रास्ता ढूँढना, या ख़तरा सेव करना, जैसे: यहाँ साढ़े तीन मीटर का पुल है।",
               "நான் இதெல்லாம் செய்வேன்: பயணம் தொடங்குவேன், முன்னால் என்ன, எவ்வளவு தூரம், வேறு வழி, ஆபத்தை சேமிப்பேன். உதாரணம்: இங்கே மூன்றரை மீட்டர் பாலம்."),
            L, intent="fallback",
        )

    def _age(self, ts: float, L: str) -> str:
        import time as _time
        h = max(0.0, (_time.time() - ts) / 3600)
        if h < 1:
            return _t(L, "just now", "अभी अभी", "இப்போதுதான்")
        if h < 24:
            n = round(h)
            return _t(L, f"{n} hours ago", f"{num(n, L)} घंटे पहले", f"{num(n, L)} மணி நேரம் முன்பு")
        n = round(h / 24)
        return _t(L, f"{n} days ago", f"{num(n, L)} दिन पहले", f"{num(n, L)} நாள் முன்பு")

    def _describe_hit(self, h, L: str) -> str:
        r = h.r
        val = ""
        if r.value is not None:
            unit = _t(L, "metres" if r.kind == "low_clearance" else "tonnes", "मीटर" if r.kind == "low_clearance" else "टन", "மீட்டர்" if r.kind == "low_clearance" else "டன்")
            val = f" {num(r.value, L)} {unit}"
        where = h.ahead_km if h.ahead_km is not None else h.away_km
        dist = num(round(where, 1) if where < 10 else round(where), L)
        conf = ""
        if r.source == "driver" and r.confirms > 1:
            conf = _t(L, f", confirmed by {r.confirms} drivers", f", {num(r.confirms, L)} ड्राइवरों ने पक्का किया", f", {num(r.confirms, L)} டிரைவர்கள் உறுதி செய்தனர்")
        elif r.source == "driver":
            conf = _t(L, f", reported {self._age(r.created_at, L)}", f", {self._age(r.created_at, L)} बताया गया", f", {self._age(r.created_at, L)} தெரிவிக்கப்பட்டது")
        return _t(L, f"{label(r.kind, L)}{val}, {dist} km{conf}", f"{label(r.kind, L)}{val}, {dist} किलोमीटर{conf}", f"{label(r.kind, L)}{val}, {dist} கிலோமீட்டர்{conf}")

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
                     "எதுவும் தெரிவிக்கப்படவில்லை.")
            return Reply(msg, L, [], "reported")
        drivers = sum(1 for h in hits if h.r.source == "driver")
        lead = _t(
            L,
            f"{len(hits)} report{'s' if len(hits) > 1 else ''} " + ("on your route" if not kind else "found") + (f", {drivers} from drivers" if drivers else "") + ". ",
            f"{num(len(hits), L)} रिपोर्ट " + ("आपके रास्ते पर" if not kind else "मिलीं") + (f", {num(drivers, L)} ड्राइवरों की" if drivers else "") + "। ",
            f"{num(len(hits), L)} புகார் " + ("உங்கள் வழியில்" if not kind else "கிடைத்தது") + (f", {num(drivers, L)} டிரைவர்கள் தெரிவித்தவை" if drivers else "") + ". ",
        )
        body = _t(L, ". ", "। ", ". ").join(self._describe_hit(h, L) for h in hits) + _t(L, ".", "।", ".")
        r0 = hits[0].r
        return Reply(lead + body, L, [FocusMap(lat=r0.lat, lng=r0.lng, zoom=12)], "reported")

    def _vote(self, still_there: bool) -> Reply:
        L = self.lang
        rid, self.last_approach = self.last_approach, None
        r = self.store.vote(rid, self.truck_id, still_there) if rid else None
        if r is None:
            return Reply(_t(L, "Okay.", "ठीक है।", "சரி."), L, intent="vote")
        if still_there:
            text = _t(L, f"Thanks, confirmed. {r.confirms} drivers now agree.", f"धन्यवाद, पक्का कर दिया। अब {num(r.confirms, L)} ड्राइवर यही कह रहे हैं।", f"நன்றி, உறுதி செய்தேன். இப்போது {num(r.confirms, L)} டிரைவர்கள் ஒப்புக்கொண்டனர்.")
        elif not r.active:
            text = _t(L, "Thanks. Enough drivers say it's gone, so I've removed it from everyone's routes.", "धन्यवाद। काफ़ी ड्राइवर कह रहे हैं कि अब नहीं है, इसलिए सबके रूट से हटा दिया।", "நன்றி. போதுமான டிரைவர்கள் இல்லைனு சொன்னதால எல்லார் வழியிலிருந்தும் நீக்கிட்டேன்.")
        else:
            text = _t(L, "Thanks, noted that it may be gone. I'll keep it until another driver says the same.", "धन्यवाद, नोट कर लिया कि शायद हट गया है। एक और ड्राइवर कहे तो हटा दूँगा।", "நன்றி, இல்லாம போயிருக்கலாம்னு குறிச்சேன். இன்னொரு டிரைவரும் சொன்னா நீக்கிடுவேன்.")
        return Reply(text, L, [], "vote")

    def _help(self) -> Reply:
        L = self.lang
        return Reply(
            _t(
                L,
                "Say start trip, what's ahead, or how far. To report, say for example: low bridge, three and a half metres, here.",
                "बोलिए सफ़र शुरू करो, आगे क्या है, या कितना दूर है। ख़तरा बताने के लिए बोलिए, जैसे: यहाँ साढ़े तीन मीटर का पुल है।",
                "பயணம் தொடங்கு, முன்னால் என்ன, அல்லது எவ்வளவு தூரம் என்று சொல்லுங்கள். புகார் செய்ய: இங்கே மூன்றரை மீட்டர் பாலம் என்று சொல்லுங்கள்.",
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
            roads=lt.route.roads,
            km=round(lt.route.km, 1),
            minutes=round(lt.route.hours * 60),
            rerouted=rerouted,
            avoided=avoided or [],
        )

    def _main_roads(self, roads: list[str], lang: str, limit: int = 2) -> str:
        # Prefer the named highways over short links.
        picked = [r for r in roads if r not in ("NH44", "Bahadurgarh link")][:limit] or roads[:limit]
        joiner = _t(lang, " and ", " और ", " மற்றும் ")
        return joiner.join(road(r, lang) for r in picked)

    def _start_trip(self) -> Reply:
        L = self.lang
        t = TRUCKS[self.truck_id]
        lt = self.store.start_trip(self.truck_id)
        if lt.route is None:
            return Reply(
                _t(L, "I can't find a legal route for this truck. Please call the fleet desk.",
                   "इस ट्रक के लिए कोई सही रास्ता नहीं मिला। फ़्लीट डेस्क को फ़ोन कीजिए।",
                   "இந்த லாரிக்கு சரியான வழி இல்லை. ஃப்ளீட் டெஸ்க்கை அழையுங்கள்."),
                L, [], "start_none",
            )
        # What would the fastest route be with no restrictions, and what did we avoid?
        free = geo.shortest_route(geo.START, geo.END, t, [])
        avoided = [
            r for r in self.store.list_restrictions()
            if r.edge_id and r.blocks(t) and free and free.uses_edge(r.edge_id)
        ]
        km = lt.route.km
        mins = round(lt.route.hours * 60)
        via = self._main_roads(lt.route.roads, L)
        dest = place("MAN", L) if L != "en" else "Manesar"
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
                f"பயணம் தொடங்கியது. {why} {via} வழியாக போவோம், {num(round(km), L)} கிலோமீட்டர், சுமார் {num(mins, L)} நிமிடம்.",
            )
            actions.append(ShowWarning(level="warn", title=label(r.kind, "en").title(), body=self._why_blocked(r, "en"), restriction_id=r.id))
        else:
            text = _t(
                L,
                f"Trip started. {dest} is {num(round(km), L)} km via {via}, about {mins} minutes.",
                f"सफ़र शुरू। {dest} {num(round(km), L)} किलोमीटर है, {via} से, लगभग {num(mins, L)} मिनट।",
                f"பயணம் தொடங்கியது. {dest} {num(round(km), L)} கிலோமீட்டர், {via} வழியாக, சுமார் {num(mins, L)} நிமிடம்.",
            )
        return Reply(text, L, actions, "start")

    def _why_blocked(self, r: Restriction, L: str) -> str:
        t = TRUCKS[self.truck_id]
        rd = road(geo.EDGES[r.edge_id].road, L) if r.edge_id else ""
        if r.kind == "low_clearance":
            return _t(
                L,
                f"Your truck is {num(t.height_m, L)} metres tall and the {rd} underpass is {num(r.value, L)} metres, so I'm avoiding it.",
                f"आपका ट्रक {num(t.height_m, L)} मीटर ऊँचा है और {rd} पर पुल {num(r.value, L)} मीटर का है, इसलिए वो रास्ता छोड़ रहे हैं।",
                f"உங்கள் லாரி {num(t.height_m, L)} மீட்டர் உயரம், {rd} பாலம் {num(r.value, L)} மீட்டர் தான், அதனால் அந்த வழியை தவிர்க்கிறேன்.",
            )
        if r.kind == "weight_limit":
            return _t(
                L,
                f"Your truck weighs {num(t.gvw_t, L)} tonnes and the {rd} limit is {num(r.value, L)}, so I'm avoiding it.",
                f"आपका ट्रक {num(t.gvw_t, L)} टन का है और {rd} पर सीमा {num(r.value, L)} टन है, इसलिए वो रास्ता छोड़ रहे हैं।",
                f"உங்கள் லாரி {num(t.gvw_t, L)} டன், {rd} வரம்பு {num(r.value, L)} டன், அதனால் அந்த வழியை தவிர்க்கிறேன்.",
            )
        return _t(
            L,
            f"{label(r.kind, L).capitalize()} on {rd}, so I'm avoiding it.",
            f"{rd} पर {label(r.kind, L)} है, इसलिए वो रास्ता छोड़ रहे हैं।",
            f"{rd} இல் {label(r.kind, L)}, அதனால் அந்த வழியை தவிர்க்கிறேன்.",
        )

    def _ahead(self) -> Reply:
        L = self.lang
        t = TRUCKS[self.truck_id]
        items = self.store.restrictions_on_route(self.truck_id)[:2]
        lt = self.store.trucks[self.truck_id]
        if lt.status == "idle":
            items = items[:2]
        if not items:
            return Reply(
                _t(L, "Nothing reported ahead. Road looks clear.", "आगे कुछ रिपोर्ट नहीं है। रास्ता साफ़ है।", "முன்னால் எதுவும் இல்லை. வழி தெளிவாக உள்ளது."),
                L, [], "ahead",
            )
        parts = []
        for r, d in items:
            lbl = label(r.kind, L)
            val = ""
            if r.value is not None:
                unit = _t(L, "metres" if r.kind == "low_clearance" else "tonnes", "मीटर" if r.kind == "low_clearance" else "टन", "மீட்டர்" if r.kind == "low_clearance" else "டன்")
                val = f" {num(r.value, L)} {unit}"
            ok = ""
            if r.kind in ("low_clearance", "weight_limit"):
                ok = _t(L, ", you fit" if not r.blocks(t) else ", you don't fit", ", आप निकल जाएँगे" if not r.blocks(t) else ", आप नहीं निकलेंगे",
                        ", நீங்கள் போகலாம்" if not r.blocks(t) else ", நீங்கள் போக முடியாது")
            dist = num(round(d, 1) if d < 10 else round(d), L)
            conf = ""
            if r.source == "driver" and r.confirms > 1:
                conf = _t(L, f", confirmed by {r.confirms} drivers", f", {num(r.confirms, L)} ड्राइवरों ने पक्का किया", f", {num(r.confirms, L)} டிரைவர்கள் உறுதி செய்தனர்")
            parts.append(_t(L, f"{lbl}{val} in {dist} km{ok}{conf}", f"{dist} किलोमीटर पर {lbl}{val}{ok}{conf}", f"{dist} கிலோமீட்டரில் {lbl}{val}{ok}{conf}"))
        first, *rest = parts
        text = _t(L, f"Next, {first}.", f"आगे, {first}।", f"அடுத்து, {first}.")
        if rest:
            text += _t(L, f" Then {rest[0]}.", f" फिर {rest[0]}।", f" பிறகு {rest[0]}.")
        r0 = items[0][0]
        return Reply(text, L, [FocusMap(lat=r0.lat, lng=r0.lng, zoom=13)], "ahead")

    def _how_far(self) -> Reply:
        L = self.lang
        lt = self.store.trucks[self.truck_id]
        if lt.route is None:
            return self._start_trip()
        remaining = max(0.0, lt.route.km - lt.km)
        mins = round(lt.route.hours * 60 * (remaining / lt.route.km)) if lt.route.km else 0
        dest = place("MAN", L) if L != "en" else "Manesar"
        return Reply(
            _t(
                L,
                f"{num(round(remaining), L)} km to {dest}, about {mins} minutes.",
                f"{dest} {num(round(remaining), L)} किलोमीटर, लगभग {num(mins, L)} मिनट।",
                f"{dest} {num(round(remaining), L)} கிலோமீட்டர், சுமார் {num(mins, L)} நிமிடம்.",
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
                   "இங்கிருந்து சரியான வழி இல்லை. பாதுகாப்பாக நிறுத்தி ஃப்ளீட் டெஸ்க்கை அழையுங்கள்."),
                L, [ShowWarning(level="danger", title="No legal route", body="Stop safely and call the fleet desk.")], "reroute_none",
            )
        after = self.store.trucks[self.truck_id].route
        if asked and not summary["blockers"] and before and after and before.roads == after.roads:
            return Reply(
                _t(L, "This is already the fastest legal route for your truck.", "आपके ट्रक के लिए यही सबसे तेज़ सही रास्ता है।", "உங்கள் லாரிக்கு இதுதான் வேகமான சரியான வழி."),
                L, [a for a in [self._route_action()] if a], "reroute_same",
            )
        via = self._main_roads(summary["new_roads"], L)
        extra = max(0, summary.get("added_minutes", 0))
        lead = ""
        if alert_restriction is not None:
            lead = self._alert_lead(alert_restriction, L) + " "
        text = lead + _t(
            L,
            f"Rerouting via {via}" + (f", {extra} minutes extra." if extra else "."),
            f"{via} से नया रास्ता ले रहे हैं" + (f", {num(extra, L)} मिनट ज़्यादा लगेंगे।" if extra else "।"),
            f"{via} வழியாக புது வழி" + (f", {num(extra, L)} நிமிடம் கூடுதல்." if extra else "."),
        )
        actions: list[Action] = [a for a in [self._route_action(rerouted=True, avoided=summary["blockers"])] if a]
        actions.append(TripState(status=self.store.trucks[self.truck_id].status))
        return Reply(text, L, actions, "reroute")

    def _alert_lead(self, r: Restriction, L: str) -> str:
        t = TRUCKS[self.truck_id]
        who = _t(L, "A driver reported", "एक ड्राइवर ने बताया है,", "ஒரு டிரைவர் தெரிவித்தார்,") if r.source == "driver" else _t(L, "Restriction ahead:", "आगे पाबंदी है:", "முன்னால் கட்டுப்பாடு:")
        rd = road(geo.EDGES[r.edge_id].road, L) if r.edge_id else ""
        if r.kind == "low_clearance":
            return _t(
                L,
                f"{who} a {num(r.value, L)} metre low bridge on {rd}. Your truck is {num(t.height_m, L)} metres.",
                f"{who} {rd} पर {num(r.value, L)} मीटर का नीचा पुल। आपका ट्रक {num(t.height_m, L)} मीटर है।",
                f"{who} {rd} இல் {num(r.value, L)} மீட்டர் தாழ்வான பாலம். உங்கள் லாரி {num(t.height_m, L)} மீட்டர்.",
            )
        if r.kind == "weight_limit":
            return _t(
                L,
                f"{who} a {num(r.value, L)} tonne limit on {rd}. Your truck is {num(t.gvw_t, L)} tonnes.",
                f"{who} {rd} पर {num(r.value, L)} टन की सीमा। आपका ट्रक {num(t.gvw_t, L)} टन है।",
                f"{who} {rd} இல் {num(r.value, L)} டன் வரம்பு. உங்கள் லாரி {num(t.gvw_t, L)} டன்.",
            )
        return _t(L, f"{who} {label(r.kind, L)} on {rd}.", f"{who} {rd} पर {label(r.kind, L)}।", f"{who} {rd} இல் {label(r.kind, L)}.")

    # ─── hazard reports ───────────────────────────────────────────────

    @staticmethod
    def _hazard_kind(text: str) -> str | None:
        for kind, words in HAZARD_WORDS:
            if _has(text, words):
                return kind
        return None

    def _start_report(self, kind: str, text: str) -> Reply:
        lt = self.store.trucks[self.truck_id]
        lat, lng = lt.position()
        value = parse_number(text) if kind in ("low_clearance", "weight_limit") else None
        # A height over 10 m or a weight under 1 t is a mishearing, not a limit.
        if kind == "low_clearance" and value is not None and not (1.5 <= value <= 10):
            value = None
        if kind == "weight_limit" and value is not None and not (1 <= value <= 80):
            value = None
        self.pending = {"kind": kind, "value": value, "lat": lat, "lng": lng, "ref": uuid.uuid4().hex, "text": text}
        if value is None and kind in ("low_clearance", "weight_limit"):
            L = self.lang
            q = (
                _t(L, "How high is it, in metres?", "कितनी ऊँचाई है, मीटर में?", "எவ்வளவு உயரம், மீட்டரில்?")
                if kind == "low_clearance"
                else _t(L, "What is the limit, in tonnes?", "कितने टन की सीमा है?", "எத்தனை டன் வரம்பு?")
            )
            return Reply(q, L, [FocusMap(lat=lat, lng=lng, zoom=14)], "report_ask_value")
        return self._confirm_pending()

    def _pending_label(self, L: str) -> str:
        p = self.pending or {}
        lbl = label(p["kind"], L)
        if p.get("value") is not None:
            unit = (
                _t(L, "metres", "मीटर", "மீட்டர்") if p["kind"] == "low_clearance" else _t(L, "tonnes", "टन", "டன்")
            )
            lbl = f"{lbl}, {num(p['value'], L)} {unit}"
        return lbl

    def _confirm_pending(self) -> Reply:
        L = self.lang
        p = self.pending
        assert p is not None
        near = nearest_place(p["lat"], p["lng"])
        where = place(near, L) if L != "en" else NODES[near].name
        text = _t(
            L,
            f"{self._pending_label(L).capitalize()}, near {where}. Save it for all drivers?",
            f"{self._pending_label(L)}, {where} के पास। सभी ड्राइवरों के लिए सेव करूँ?",
            f"{self._pending_label(L)}, {where} அருகில். எல்லா டிரைவர்களுக்கும் சேமிக்கட்டுமா?",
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
                f" பின்னால் வரும் {num(n, L)} லாரிக்கு வழி மாற்றப்படும்.",
            )
        if created:
            text = _t(L, "Saved. Every driver can see it now. Thank you.", "सेव हो गया। अब सभी ड्राइवर इसे देख सकते हैं। धन्यवाद।", "சேமித்தேன். இப்போது எல்லா டிரைவர்களும் பார்க்கலாம். நன்றி.") + tail
        else:
            text = _t(
                L,
                f"This was already reported nearby. I added your confirmation: now {r.confirms} drivers agree.",
                f"यह यहाँ पहले से रिपोर्ट है। आपकी पुष्टि जोड़ दी, अब {num(r.confirms, L)} ड्राइवर सहमत हैं।",
                f"இது ஏற்கனவே இங்கே தெரிவிக்கப்பட்டிருக்கு. உங்க உறுதிப்படுத்தலை சேர்த்தேன், இப்போது {num(r.confirms, L)} டிரைவர்கள் ஒப்புக்கொண்டனர்.",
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
            side_l = {"left": _t(L, "left", "बाईं", "இடது"), "right": _t(L, "right", "दाईं", "வலது")}[side]
            text = _t(
                L,
                f"Careful, drifting {side_l}. Stay in your lane.",
                f"ध्यान दीजिए, गाड़ी {side_l} ओर जा रही है। लेन में रहिए।",
                f"கவனம், வண்டி {side_l} பக்கம் விலகுகிறது. லேனில் இருங்கள்.",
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
                dist = num(round(d, 1), L) if d is not None else ""
                text = _t(
                    L,
                    f"Heads up, {label(r.kind, L)} in {dist} km.",
                    f"ध्यान दीजिए, {dist} किलोमीटर पर {label(r.kind, L)} है।",
                    f"கவனம், {dist} கிலோமீட்டரில் {label(r.kind, L)}.",
                )
                if r.source == "driver":
                    self.last_approach = r.id
                    text += _t(L, " Is it still there when you pass? Say still there, or gone.", " वहाँ से गुज़रें तो बताइए, अभी भी है या हट गया?", " அங்க போகும்போது இன்னும் இருக்கா, இல்லையான்னு சொல்லுங்க.")
                return Reply(text, L, [ShowWarning(level="info", title=label(r.kind, "en").title(), body=r.note, restriction_id=r.id)], "approach")
            if alert.type == "arrived":
                return Reply(
                    _t(L, "We've reached Manesar. Trip complete. Drive safe.", "मानेसर पहुँच गए। सफ़र पूरा हुआ।", "மானேசர் வந்துவிட்டோம். பயணம் முடிந்தது."),
                    L, [TripState(status="arrived")], "arrived",
                )
        return Reply("", L, [], "noop")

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

    def _manager(self, text: str) -> Reply:
        L = self.lang
        stats = self.store.fleet_stats()
        tid = self._which_truck(text)
        if tid and not _has(text, W["all"]):
            return self._truck_detail(tid, stats)
        if _has(text, W["all"]):
            return Reply(
                _t(L, "Showing all trucks.", "सभी ट्रक दिखा रहे हैं।", "எல்லா லாரிகளையும் காட்டுகிறேன்."),
                L, [FleetFilter(truck_ids=list(TRUCKS), metric="km", title="All trucks")], "all",
            )
        if _has(text, W["warnings"]):
            return self._warnings(stats)
        if _has(text, W["reports"]):
            return self._reports()
        if _has(text, W["fuel"]):
            return self._fuel(stats)
        if _has(text, W["where"]):
            return self._where()
        if _has(text, W["distance"]):
            return self._distance(stats)
        if _has(text, W["summary"]) or _has(text, W["help"]):
            return self._summary(stats)
        small = self._smalltalk(text)
        return small or self._fallback()

    def _summary(self, s: dict) -> Reply:
        L = self.lang
        t = s["total"]
        km = round(t["km"] / 10) * 10
        inr = round(t["fuel_inr"] / 1000)
        text = _t(
            L,
            f"Last 7 days: {t['trips']} trips, about {km} km, roughly {round(t['fuel_l'])} litres of diesel, about {inr} thousand rupees. {t['warnings']} warnings and {t['reports']} hazard reports.",
            f"पिछले सात दिन: {num(t['trips'], L)} ट्रिप, लगभग {num(km, L)} किलोमीटर, करीब {num(round(t['fuel_l']), L)} लीटर डीज़ल, लगभग {num(inr, L)} हज़ार रुपये। {num(t['warnings'], L)} चेतावनी और {num(t['reports'], L)} ख़तरे की रिपोर्ट।",
            f"கடந்த ஏழு நாட்கள்: {num(t['trips'], L)} பயணங்கள், சுமார் {num(km, L)} கிலோமீட்டர், {num(round(t['fuel_l']), L)} லிட்டர் டீசல், சுமார் {num(inr, L)} ஆயிரம் ரூபாய். {num(t['warnings'], L)} எச்சரிக்கைகள், {num(t['reports'], L)} ஆபத்து புகார்கள்.",
        )
        return Reply(text, L, [FleetFilter(truck_ids=list(TRUCKS), metric="km", title="Last 7 days")], "summary")

    def _warnings(self, s: dict) -> Reply:
        L = self.lang
        rows = sorted(s["trucks"].values(), key=lambda p: -p["warnings"])
        flagged = [p for p in rows if p["warnings"] > 0]
        if not flagged:
            return Reply(_t(L, "No warnings this week.", "इस हफ़्ते कोई चेतावनी नहीं।", "இந்த வாரம் எச்சரிக்கை இல்லை."), L, [], "warnings")
        top = flagged[0]
        name = top["driver"].split()[0]
        if L == "hi":
            name = self._hi_name(name)
        elif L == "ta":
            name = self._ta_name(name)
        lane = top["warnings_by_kind"].get("lane_drift", 0)
        text = _t(
            L,
            f"{len(flagged)} trucks had warnings. Most: {name}, {top['warnings']}, {lane} of them lane drift.",
            f"{num(len(flagged), L)} ट्रकों को चेतावनी मिली। सबसे ज़्यादा {name} को, {num(top['warnings'], L)}, जिनमें {num(lane, L)} लेन से हटने की।",
            f"{num(len(flagged), L)} லாரிகளுக்கு எச்சரிக்கை. அதிகம் {name}, {num(top['warnings'], L)}, அதில் {num(lane, L)} லேன் விலகல்.",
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
        inr = round(t["fuel_inr"] / 1000)
        text = _t(
            L,
            f"Estimated diesel: {round(t['fuel_l'])} litres, about {inr} thousand rupees. {name}'s truck used the most, {round(top['fuel_l'])} litres.",
            f"अनुमानित डीज़ल: {num(round(t['fuel_l']), L)} लीटर, लगभग {num(inr, L)} हज़ार रुपये। सबसे ज़्यादा {name} के ट्रक ने, {num(round(top['fuel_l']), L)} लीटर।",
            f"மதிப்பீட்டு டீசல்: {num(round(t['fuel_l']), L)} லிட்டர், சுமார் {num(inr, L)} ஆயிரம் ரூபாய். அதிகம் {name} லாரி, {num(round(top['fuel_l']), L)} லிட்டர்.",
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
            parts.append(f"{name} {num(round(p['km']), L)}")
        text = _t(L, "Kilometres this week: " + ", ".join(parts) + ".", "इस हफ़्ते किलोमीटर: " + ", ".join(parts) + "।", "இந்த வார கிலோமீட்டர்: " + ", ".join(parts) + ".")
        return Reply(text, L, [FleetFilter(truck_ids=list(TRUCKS), metric="km", title="Distance this week")], "distance")

    def _reports(self) -> Reply:
        L = self.lang
        mine = [r for r in self.store.list_restrictions() if r.source == "driver"]
        if not mine:
            return Reply(_t(L, "No driver reports yet.", "अभी तक ड्राइवरों की कोई रिपोर्ट नहीं।", "இதுவரை டிரைவர் புகார் இல்லை."), L, [], "reports")
        r = max(mine, key=lambda x: x.created_at)
        who = TRUCKS[r.reported_by].driver.split()[0] if r.reported_by in TRUCKS else "a driver"
        if L == "hi":
            who = self._hi_name(who)
        elif L == "ta":
            who = self._ta_name(who)
        rd = road(geo.EDGES[r.edge_id].road, L) if r.edge_id else ""
        val = f" {num(r.value, L)}" if r.value is not None else ""
        text = _t(
            L,
            f"{len(mine)} driver report{'s' if len(mine) > 1 else ''}. Latest: {who} reported {label(r.kind, L)}{val} on {rd}.",
            f"ड्राइवरों की {num(len(mine), L)} रिपोर्ट। ताज़ा: {who} ने {rd} पर {label(r.kind, L)}{val} बताया।",
            f"{num(len(mine), L)} டிரைவர் புகார்கள். சமீபத்தியது: {who}, {rd} இல் {label(r.kind, L)}{val}.",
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
            where = place(near, L) if L != "en" else NODES[near].name
            st = {
                "idle": _t(L, "not started", "अभी शुरू नहीं", "தொடங்கவில்லை"),
                "arrived": _t(L, "arrived", "पहुँच गया", "வந்துவிட்டது"),
                "held": _t(L, "stopped", "रुका हुआ", "நிற்கிறது"),
                "paused": _t(L, "paused", "रुका हुआ", "நிற்கிறது"),
                "driving": _t(L, "driving", "चल रहा है", "ஓடுகிறது"),
            }[lt.status]
            parts.append(_t(L, f"{name} near {where}, {st}", f"{name} {where} के पास, {st}", f"{name} {where} அருகில், {st}"))
        sep = _t(L, ". ", "। ", ". ")
        end = _t(L, ".", "।", ".")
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
        text = _t(
            L,
            f"{name}: {p['trips']} trips, {round(p['km'])} km this week, {p['warnings']} warnings, about {round(p['fuel_l'])} litres of diesel.",
            f"{name}: इस हफ़्ते {num(p['trips'], L)} ट्रिप, {num(round(p['km']), L)} किलोमीटर, {num(p['warnings'], L)} चेतावनी, लगभग {num(round(p['fuel_l']), L)} लीटर डीज़ल।",
            f"{name}: இந்த வாரம் {num(p['trips'], L)} பயணங்கள், {num(round(p['km']), L)} கிலோமீட்டர், {num(p['warnings'], L)} எச்சரிக்கைகள், சுமார் {num(round(p['fuel_l']), L)} லிட்டர் டீசல்.",
        )
        return Reply(text, L, [FleetFocus(truck_id=tid), FocusMap(lat=lat, lng=lng, zoom=11)], "truck")
