"""Music for the road: what to play, chosen from the driver's taste and the trip.

Why there is no music API behind this (checked December 2026):

* Spotify's Web API closed its Recommendations, Related Artists and Audio Features endpoints
  to new apps in November 2024, and since February 2026 a development-mode app needs a
  Premium account and is limited to five users. Nothing there a free app can build on.
* The YouTube Data API is free but allows about 100 searches a day per project, and its
  terms do not allow playing the audio without the video player. Not enough for a fleet.
* Open music data (MusicBrainz, ListenBrainz, Last.fm) knows Western catalogues far better
  than Hindi, Tamil, Kannada, Punjabi or Bhojpuri film and folk music, and ListenBrainz's
  recommendations need a listening history the driver does not have there.
* JioSaavn and Gaana have no public API; the "APIs" on GitHub scrape their private ones.

So Saathi does not host or stream music and does not call any music service. It keeps a
small catalogue of well-known stations (a search such as "Ilaiyaraaja hits", with its
language, kind of music, era and energy), scores them against what the driver likes and
the trip (a night drive wants something lively to sing along to; city traffic, something
calm), and opens the pick in the music app the driver already has: on the phone app by
Android's "play from search" (the app starts playing, no screens to touch), elsewhere by
an ordinary search link. Free, no key, nothing to break when an API changes.

Safety: while the truck moves, only one pick is offered, by voice; choosing between several
and changing what the driver likes is for when the truck is stopped. A driver who says they
are sleepy is told to stop and rest first; music is not a cure for sleepiness.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any

from . import hearing

IST = timezone(timedelta(hours=5, minutes=30))

# ─── vocabulary ───────────────────────────────────────────────────────────

# Languages of music (more than the four the co-pilot speaks: a Hindi-speaking driver may
# love Punjabi or Bhojpuri songs).
MUSIC_LANGS = ("hi", "ta", "kn", "te", "pa", "bho", "ml", "mr", "en")
GENRES = ("film", "devotional", "folk", "ghazal", "sufi", "classical", "dance", "pop")
ERAS = ("retro", "90s", "2000s", "new")
MOODS = ("upbeat", "calm", "romantic", "nostalgic")

LANG_LABEL = {
    "hi": {"en": "Hindi", "hi": "हिंदी", "ta": "இந்தி", "kn": "ಹಿಂದಿ"},
    "ta": {"en": "Tamil", "hi": "तमिल", "ta": "தமிழ்", "kn": "ತಮಿಳು"},
    "kn": {"en": "Kannada", "hi": "कन्नड़", "ta": "கன்னடம்", "kn": "ಕನ್ನಡ"},
    "te": {"en": "Telugu", "hi": "तेलुगु", "ta": "தெலுங்கு", "kn": "ತೆಲುಗು"},
    "pa": {"en": "Punjabi", "hi": "पंजाबी", "ta": "பஞ்சாபி", "kn": "ಪಂಜಾಬಿ"},
    "bho": {"en": "Bhojpuri", "hi": "भोजपुरी", "ta": "போஜ்புரி", "kn": "ಭೋಜಪುರಿ"},
    "ml": {"en": "Malayalam", "hi": "मलयालम", "ta": "மலையாளம்", "kn": "ಮಲಯಾಳಂ"},
    "mr": {"en": "Marathi", "hi": "मराठी", "ta": "மராத்தி", "kn": "ಮರಾಠಿ"},
    "en": {"en": "English", "hi": "अंग्रेज़ी", "ta": "ஆங்கிலம்", "kn": "ಇಂಗ್ಲಿಷ್"},
}
GENRE_LABEL = {
    "film": {"en": "film songs", "hi": "फ़िल्मी गाने", "ta": "சினிமா பாடல்கள்", "kn": "ಸಿನಿಮಾ ಹಾಡುಗಳು"},
    "devotional": {"en": "devotional", "hi": "भजन", "ta": "பக்தி பாடல்கள்", "kn": "ಭಕ್ತಿ ಗೀತೆಗಳು"},
    "folk": {"en": "folk", "hi": "लोक गीत", "ta": "நாட்டுப்புற பாடல்கள்", "kn": "ಜಾನಪದ"},
    "ghazal": {"en": "ghazals", "hi": "ग़ज़ल", "ta": "கஜல்", "kn": "ಗಜಲ್"},
    "sufi": {"en": "sufi and qawwali", "hi": "सूफ़ी और क़व्वाली", "ta": "சூஃபி", "kn": "ಸೂಫಿ"},
    "classical": {"en": "classical", "hi": "शास्त्रीय", "ta": "கர்நாடக இசை", "kn": "ಶಾಸ್ತ್ರೀಯ"},
    "dance": {"en": "dance numbers", "hi": "डांस वाले गाने", "ta": "குத்து பாடல்கள்", "kn": "ಡ್ಯಾನ್ಸ್ ಹಾಡುಗಳು"},
    "pop": {"en": "pop", "hi": "पॉप", "ta": "பாப்", "kn": "ಪಾಪ್"},
}
ERA_LABEL = {
    "retro": {"en": "old songs", "hi": "पुराने गाने", "ta": "பழைய பாடல்கள்", "kn": "ಹಳೆಯ ಹಾಡುಗಳು"},
    "90s": {"en": "90s songs", "hi": "नब्बे के दशक के गाने", "ta": "தொண்ணூறுகளின் பாடல்கள்", "kn": "ತೊಂಬತ್ತರ ದಶಕದ ಹಾಡುಗಳು"},
    "2000s": {"en": "2000s songs", "hi": "दो हज़ार के दशक के गाने", "ta": "இரண்டாயிரங்களின் பாடல்கள்", "kn": "ಎರಡು ಸಾವಿರದ ದಶಕದ ಹಾಡುಗಳು"},
    "new": {"en": "new songs", "hi": "नए गाने", "ta": "புதிய பாடல்கள்", "kn": "ಹೊಸ ಹಾಡುಗಳು"},
}

# Words for each preference, in English, Hindi (Devanagari and Latin letters), Tamil and Kannada.
LANG_WORDS = {
    "hi": ["hindi", "bollywood", "हिंदी", "हिन्दी", "बॉलीवुड", "இந்தி", "ஹிந்தி", "ಹಿಂದಿ"],
    "ta": ["tamil", "kollywood", "तमिल", "தமிழ்", "தமிழ", "ತಮಿಳು"],
    "kn": ["kannada", "sandalwood", "कन्नड़", "कन्नड", "கன்னட", "ಕನ್ನಡ"],
    "te": ["telugu", "tollywood", "तेलुगु", "தெலுங்கு", "ತೆಲುಗು"],
    "pa": ["punjabi", "panjabi", "पंजाबी", "ਪੰਜਾਬੀ", "பஞ்சாபி", "ಪಂಜಾಬಿ"],
    "bho": ["bhojpuri", "भोजपुरी"],
    "ml": ["malayalam", "मलयालम", "மலையாள", "ಮಲಯಾಳ"],
    "mr": ["marathi", "मराठी"],
    "en": ["english songs", "english music", "english gaane", "अंग्रेज़ी गाने", "इंग्लिश गाने", "ஆங்கில பாடல்", "ಇಂಗ್ಲಿಷ್ ಹಾಡು"],
}
GENRE_WORDS = {
    "film": ["film", "filmi", "movie songs", "cinema", "फ़िल्मी", "फिल्मी", "सिनेमा", "சினிமா", "படப்பாடல்", "திரைப்பட", "ಸಿನಿಮಾ", "ಚಿತ್ರಗೀತೆ"],
    "devotional": ["devotional", "bhajan", "bhajans", "bhakti", "aarti", "kirtan", "gurbani", "shabad", "chalisa", "mantra",
                   "भजन", "भक्ति", "आरती", "कीर्तन", "गुरबाणी", "शबद", "चालीसा",
                   "பக்தி", "சாமி பாட்டு", "முருகன் பாடல்", "ಭಕ್ತಿ", "ಭಜನೆ", "ದೇವರ ಹಾಡು"],
    "folk": ["folk", "lok geet", "janapada", "gaana songs", "लोक गीत", "लोकगीत", "नाट्टुप्पुर", "நாட்டுப்புற", "கானா", "ಜಾನಪದ"],
    "ghazal": ["ghazal", "ghazals", "ग़ज़ल", "गजल", "கஜல்", "ಗಜಲ್"],
    "sufi": ["sufi", "qawwali", "qawali", "सूफ़ी", "सूफी", "क़व्वाली", "कव्वाली", "சூஃபி", "ಸೂಫಿ"],
    "classical": ["classical", "carnatic", "hindustani", "instrumental", "शास्त्रीय", "क्लासिकल", "கர்நாடக இசை", "ಶಾಸ್ತ್ರೀಯ"],
    "dance": ["dance", "dj", "party", "item song", "kuthu", "bhangra", "डांस", "नाच", "पार्टी", "भांगड़ा", "குத்து", "டான்ஸ்", "ಡ್ಯಾನ್ಸ್", "ಕುಣಿ"],
    "pop": ["pop", "indie", "पॉप", "பாப்", "ಪಾಪ್"],
}
ERA_WORDS = {
    "retro": ["old", "old songs", "retro", "evergreen", "classic hits", "purane", "purana", "puraane", "पुराने", "पुराना", "सदाबहार",
              "பழைய", "ಹಳೆಯ", "ಹಳೇ"],
    "90s": ["90s", "nineties", "1990", "नब्बे", "90 के", "தொண்ணூறு", "ತೊಂಬತ್ತ"],
    "2000s": ["2000s", "two thousands"],
    "new": ["new", "latest", "nayi", "naye", "naya", "नए", "नई", "नया", "लेटेस्ट", "புதிய", "புது", "ಹೊಸ"],
}
MOOD_WORDS = {
    "upbeat": ["upbeat", "fast", "energetic", "josh", "mast", "masti", "lively", "peppy", "joshila", "जोश", "मस्त", "मस्ती", "तेज़", "तेज",
               "உற்சாக", "ஜாலி", "குத்து", "ಉತ್ಸಾಹ", "ಜೋಶ್", "ಮಸ್ತ್"],
    "calm": ["calm", "slow", "soft", "relax", "relaxing", "peaceful", "sukoon", "shanti", "धीमे", "शांत", "सुकून", "आराम",
             "அமைதி", "மெதுவா", "ಶಾಂತ", "ನಿಧಾನ"],
    "romantic": ["romantic", "love songs", "pyaar", "pyar", "ishq", "प्यार", "इश्क़", "इश्क", "रोमांटिक", "காதல்", "ரொமான்டிக்", "ಪ್ರೇಮ", "ಪ್ರೀತಿ", "ರೊಮ್ಯಾಂಟಿಕ್"],
    "nostalgic": ["nostalgic", "yaadein", "यादें", "நினைவு", "ನೆನಪು"],
}
# "I'm sleepy": music is not the answer, but the pick should be lively and the driver is told to rest.
TIRED_WORDS = ["sleepy", "tired", "drowsy", "neend", "nind", "thak", "नींद", "थक", "सुस्ती", "தூக்கம்", "களைப்பு", "சோர்வு", "ನಿದ್ದೆ", "ಸುಸ್ತು", "ದಣಿವು"]

# The kind of word that makes a line about music at all.
MUSIC_WORDS = ["music", "song", "songs", "playlist", "gaana", "gana", "gaane", "gane", "geet", "sangeet",
               "गाना", "गाने", "गीत", "संगीत", "म्यूज़िक", "म्यूजिक", "भजन",
               "பாட்டு", "பாடல்", "பாட்டுகள்", "மியூசிக்", "இசை",
               "ಹಾಡು", "ಹಾಡುಗಳು", "ಹಾಡನ್ನು", "ಸಂಗೀತ", "ಮ್ಯೂಸಿಕ್", "ಗೀತೆ"]
PLAY_WORDS = ["play", "put on", "start the music", "turn on", "lagao", "laga do", "chalao", "chala do", "bajao", "baja do", "sunao", "suna do",
              "लगाओ", "लगा दो", "लगाइए", "चलाओ", "चला दो", "चलाइए", "बजाओ", "बजा दो", "बजाइए", "सुनाओ", "सुना दो", "सुनाइए",
              "போடு", "போடுங்க", "போட்டு", "ஒலிக்க", "ப்ளே", "கேட்கணும்",
              "ಹಾಕು", "ಹಾಕಿ", "ಪ್ಲೇ", "ಕೇಳಿಸು", "ಕೇಳಬೇಕು"]
LIKE_WORDS = ["i like", "i love", "my favourite", "my favorite", "i prefer", "i enjoy", "pasand", "पसंद", "अच्छे लगते", "अच्छा लगता",
              "பிடிக்கும்", "பிடிச்ச", "விருப்பம்", "ಇಷ್ಟ", "ಇಷ್ಟವಾಗ"]
NOT_WORDS = ["don't like", "dont like", "do not like", "hate", "no more", "not this", "pasand nahi", "pasand nahin", "mat lagao", "mat chalao",
             "पसंद नहीं", "नहीं पसंद", "मत लगाओ", "मत चलाओ", "मत बजाओ", "बेकार",
             "பிடிக்கல", "பிடிக்காது", "வேண்டாம்", "ಇಷ್ಟ ಇಲ್ಲ", "ಇಷ್ಟವಿಲ್ಲ", "ಬೇಡ"]
STOP_WORDS = ["stop the music", "stop music", "music off", "stop the song", "stop song", "pause the music", "pause music", "band karo", "band kar do", "bandh karo",
              "बंद करो", "बंद कर दो", "बंद कीजिए", "रोक दो", "நிறுத்து", "நிறுத்துங்க", "ஆஃப்", "ನಿಲ್ಲಿಸು", "ನಿಲ್ಲಿಸಿ", "ಆಫ್"]
RESUME_WORDS = ["resume the music", "resume music", "play again", "continue the music", "phir se", "फिर से", "दोबारा", "மறுபடியும்", "ಮತ್ತೆ"]
NEXT_SONG_WORDS = ["next song", "skip", "skip this", "skip song", "agla gaana", "agla gana", "doosra gaana", "dusra gaana", "अगला गाना", "दूसरा गाना",
                   "அடுத்த பாட்டு", "அடுத்த பாடல்", "ಮುಂದಿನ ಹಾಡು", "ಬೇರೆ ಹಾಡು"]
OTHER_WORDS = ["something else", "something different", "different music", "other music", "change the music", "kuch aur", "kuchh aur", "kuch alag",
               "कुछ और", "कुछ अलग", "दूसरी तरह", "வேற ஏதாவது", "வேறு மாதிரி", "ಬೇರೆ ಏನಾದರೂ", "ಬೇರೆ ತರಹ"]
GOOD_WORDS = ["good song", "nice song", "great song", "this is good", "i like this", "love this", "badhiya", "accha gaana", "बढ़िया", "बढ़िया गाना", "अच्छा गाना", "मज़ा आ गया",
              "நல்ல பாட்டு", "சூப்பர்", "ಚೆನ್ನಾಗಿದೆ", "ಸೂಪರ್"]

# Well-known singers and composers drivers name. Each maps to a catalogue station; a name we
# do not know still works (it becomes its own search, "<name> songs").
ARTISTS = {
    "kishore": (["kishore", "किशोर"], "kishore-hits"),
    "rafi": (["rafi", "रफ़ी", "रफी"], "rafi-lata"),
    "lata": (["lata", "लता"], "rafi-lata"),
    "arijit": (["arijit", "अरिजीत", "अरिजित"], "arijit"),
    "kumar sanu": (["kumar sanu", "udit", "alka", "कुमार सानू", "उदित", "अलका"], "bolly-90s"),
    "jagjit": (["jagjit", "जगजीत"], "ghazal"),
    "nusrat": (["nusrat", "नुसरत"], "sufi"),
    "gurdas": (["gurdas", "गुरदास"], "punjabi-classic"),
    "ilaiyaraaja": (["ilaiyaraaja", "ilayaraja", "ilaiyaraja", "raja sir", "இளையராஜா", "इलैयाराजा"], "ilaiyaraaja"),
    "rahman": (["rahman", "ar rahman", "a r rahman", "ரஹ்மான்", "रहमान"], "rahman-tamil"),
    "spb": (["spb", "s p b", "balasubrahmanyam", "balasubramaniam", "balu", "எஸ்.பி.பி", "எஸ்பிபி", "எஸ் பி பி", "ಎಸ್‌ಪಿಬಿ", "ಎಸ್ ಪಿ ಬಿ"], "spb-tamil"),
    "rajkumar": (["rajkumar", "annavru", "ರಾಜಕುಮಾರ್", "ರಾಜ್‌ಕುಮಾರ್", "ಅಣ್ಣಾವ್ರು"], "rajkumar"),
}


# ─── the catalogue ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Station:
    """One thing to play: a search the driver's music app understands, and what it is like."""

    id: str
    title: dict  # {"en": ..., "hi": ..., "ta": ..., "kn": ...}
    query: str  # what to search for in the music app
    lang: str  # language of the songs
    genres: tuple[str, ...]
    era: str  # retro | 90s | 2000s | new | any
    energy: int  # 1 (quiet) .. 5 (lively)
    moods: tuple[str, ...] = ()
    singalong: bool = False  # songs most drivers know the words to

    def name(self, lang: str) -> str:
        return self.title.get(lang) or self.title["en"]

    def as_dict(self, lang: str = "en") -> dict:
        return {"id": self.id, "title": self.name(lang), "query": self.query, "lang": self.lang, "genres": list(self.genres),
                "era": self.era, "energy": self.energy, "moods": list(self.moods), "singalong": self.singalong}


def _st(id: str, en: str, hi: str, ta: str, kn: str, query: str, lang: str, genres: tuple, era: str, energy: int,
        moods: tuple = (), singalong: bool = False) -> Station:
    return Station(id, {"en": en, "hi": hi, "ta": ta, "kn": kn}, query, lang, genres, era, energy, moods, singalong)


CATALOGUE: list[Station] = [
    # Hindi
    _st("kishore-hits", "Kishore Kumar hits", "किशोर कुमार के हिट गाने", "கிஷோர் குமார் பாடல்கள்", "ಕಿಶೋರ್ ಕುಮಾರ್ ಹಾಡುಗಳು",
        "Kishore Kumar hit songs", "hi", ("film",), "retro", 4, ("upbeat", "nostalgic"), True),
    _st("rafi-lata", "Rafi and Lata classics", "रफ़ी और लता के सदाबहार गाने", "ரஃபி, லதா பழைய பாடல்கள்", "ರಫಿ ಮತ್ತು ಲತಾ ಹಳೆಯ ಹಾಡುಗಳು",
        "Mohammed Rafi Lata Mangeshkar classic songs", "hi", ("film",), "retro", 2, ("romantic", "nostalgic", "calm"), True),
    _st("bolly-90s", "90s Bollywood hits", "नब्बे के दशक के बॉलीवुड गाने", "தொண்ணூறுகளின் இந்தி பாடல்கள்", "ತೊಂಬತ್ತರ ದಶಕದ ಹಿಂದಿ ಹಾಡುಗಳು",
        "90s Bollywood hits Kumar Sanu Udit Narayan Alka Yagnik", "hi", ("film",), "90s", 3, ("romantic", "nostalgic"), True),
    _st("bolly-dance", "Bollywood dance hits", "बॉलीवुड डांस वाले गाने", "இந்தி டான்ஸ் பாடல்கள்", "ಹಿಂದಿ ಡ್ಯಾನ್ಸ್ ಹಾಡುಗಳು",
        "Bollywood dance hits", "hi", ("film", "dance"), "new", 5, ("upbeat",), True),
    _st("bolly-2000s", "2000s Bollywood hits", "दो हज़ार के दशक के बॉलीवुड गाने", "இரண்டாயிரங்களின் இந்தி பாடல்கள்", "ಎರಡು ಸಾವಿರದ ದಶಕದ ಹಿಂದಿ ಹಾಡುಗಳು",
        "2000s Bollywood hit songs", "hi", ("film",), "2000s", 4, ("upbeat", "nostalgic"), True),
    _st("arijit", "Arijit Singh songs", "अरिजीत सिंह के गाने", "அரிஜித் சிங் பாடல்கள்", "ಅರಿಜಿತ್ ಸಿಂಗ್ ಹಾಡುಗಳು",
        "Arijit Singh songs", "hi", ("film",), "new", 2, ("romantic", "calm")),
    _st("ghazal", "Jagjit Singh ghazals", "जगजीत सिंह की ग़ज़लें", "ஜக்ஜித் சிங் கஜல்கள்", "ಜಗಜೀತ್ ಸಿಂಗ್ ಗಜಲ್‌ಗಳು",
        "Jagjit Singh ghazals", "hi", ("ghazal",), "retro", 1, ("calm", "romantic")),
    _st("sufi", "Nusrat Fateh Ali Khan qawwali", "नुसरत फ़तेह अली ख़ान की क़व्वाली", "நுஸ்ரத் ஃபதே அலி கான் கவ்வாலி", "ನುಸ್ರತ್ ಫತೇಹ್ ಅಲಿ ಖಾನ್ ಕವ್ವಾಲಿ",
        "Nusrat Fateh Ali Khan qawwali", "hi", ("sufi",), "retro", 3, ()),
    _st("bhajan", "Morning bhajans", "सुबह के भजन", "காலை பஜனைகள்", "ಬೆಳಗಿನ ಭಜನೆಗಳು",
        "morning bhajans Hindi", "hi", ("devotional",), "any", 2, ("calm",), True),
    _st("hanuman", "Hanuman Chalisa and bhajans", "हनुमान चालीसा और भजन", "ஹனுமான் சாலிசா", "ಹನುಮಾನ್ ಚಾಲೀಸಾ",
        "Hanuman Chalisa bhajan", "hi", ("devotional",), "any", 3, (), True),
    _st("rajasthani", "Rajasthani folk songs", "राजस्थानी लोक गीत", "ராஜஸ்தானி நாட்டுப்புற பாடல்கள்", "ರಾಜಸ್ಥಾನಿ ಜಾನಪದ ಹಾಡುಗಳು",
        "Rajasthani folk songs", "hi", ("folk",), "any", 3, ()),
    # Punjabi and Bhojpuri
    _st("bhangra", "Punjabi bhangra hits", "पंजाबी भांगड़ा", "பஞ்சாபி பாங்க்ரா", "ಪಂಜಾಬಿ ಭಾಂಗ್ರಾ",
        "Punjabi bhangra hits", "pa", ("dance", "pop"), "new", 5, ("upbeat",), True),
    _st("punjabi-classic", "Gurdas Maan and old Punjabi songs", "गुरदास मान और पुराने पंजाबी गाने", "பழைய பஞ்சாபி பாடல்கள்", "ಹಳೆಯ ಪಂಜಾಬಿ ಹಾಡುಗಳು",
        "Gurdas Maan songs", "pa", ("folk", "pop"), "retro", 3, ("nostalgic",), True),
    _st("gurbani", "Gurbani shabad kirtan", "गुरबाणी शबद कीर्तन", "குர்பானி கீர்த்தனை", "ಗುರ್ಬಾಣಿ ಕೀರ್ತನೆ",
        "Gurbani shabad kirtan", "pa", ("devotional",), "any", 1, ("calm",)),
    _st("bhojpuri", "Bhojpuri hits", "भोजपुरी हिट गाने", "போஜ்புரி பாடல்கள்", "ಭೋಜಪುರಿ ಹಾಡುಗಳು",
        "Bhojpuri hit songs", "bho", ("film", "folk", "dance"), "new", 5, ("upbeat",), True),
    # Tamil
    _st("ilaiyaraaja", "Ilaiyaraaja hits", "इलैयाराजा के गाने", "இளையராஜா ஹிட் பாடல்கள்", "ಇಳಯರಾಜ ಹಾಡುಗಳು",
        "Ilaiyaraaja hits", "ta", ("film",), "retro", 3, ("nostalgic", "romantic"), True),
    _st("rahman-tamil", "A. R. Rahman Tamil hits", "ए. आर. रहमान के तमिल गाने", "ஏ.ஆர். ரஹ்மான் ஹிட் பாடல்கள்", "ಎ.ಆರ್. ರೆಹಮಾನ್ ತಮಿಳು ಹಾಡುಗಳು",
        "A R Rahman Tamil hits", "ta", ("film",), "90s", 4, ("upbeat", "romantic"), True),
    _st("spb-tamil", "S. P. B. Tamil songs", "एस. पी. बी. के तमिल गाने", "எஸ்.பி.பி பாடல்கள்", "ಎಸ್.ಪಿ.ಬಿ ತಮಿಳು ಹಾಡುಗಳು",
        "S P Balasubrahmanyam Tamil hit songs", "ta", ("film",), "retro", 3, ("nostalgic", "romantic"), True),
    _st("tamil-kuthu", "Tamil kuthu songs", "तमिल कुथु गाने", "குத்து பாடல்கள்", "ತಮಿಳು ಕುತ್ತು ಹಾಡುಗಳು",
        "Tamil kuthu songs", "ta", ("film", "dance"), "new", 5, ("upbeat",), True),
    _st("gaana", "Chennai gaana songs", "चेन्नई गाना गीत", "கானா பாடல்கள்", "ಚೆನ್ನೈ ಗಾನಾ ಹಾಡುಗಳು",
        "Tamil gaana songs", "ta", ("folk",), "new", 5, ("upbeat",), True),
    _st("tamil-devotional", "Tamil devotional songs", "तमिल भक्ति गीत", "பக்தி பாடல்கள்", "ತಮಿಳು ಭಕ್ತಿ ಗೀತೆಗಳು",
        "Tamil devotional songs T M Soundararajan", "ta", ("devotional",), "retro", 2, ("calm",), True),
    _st("tamil-melody", "Tamil melody songs", "तमिल मेलोडी गाने", "மெலடி பாடல்கள்", "ತಮಿಳು ಮೆಲೋಡಿ ಹಾಡುಗಳು",
        "Tamil melody songs", "ta", ("film",), "new", 2, ("calm", "romantic")),
    # Kannada
    _st("rajkumar", "Dr. Rajkumar songs", "डॉ. राजकुमार के गाने", "டாக்டர் ராஜ்குமார் பாடல்கள்", "ಡಾ. ರಾಜಕುಮಾರ್ ಹಾಡುಗಳು",
        "Dr Rajkumar Kannada songs", "kn", ("film",), "retro", 3, ("nostalgic",), True),
    _st("kannada-hits", "New Kannada hits", "नए कन्नड़ गाने", "புதிய கன்னட பாடல்கள்", "ಹೊಸ ಕನ್ನಡ ಹಿಟ್ ಹಾಡುಗಳು",
        "Kannada hit songs", "kn", ("film",), "new", 4, ("upbeat",), True),
    _st("kannada-melody", "Kannada melodies, S. P. B. and S. Janaki", "कन्नड़ मेलोडी", "கன்னட மெலடி பாடல்கள்", "ಎಸ್‌ಪಿಬಿ, ಎಸ್. ಜಾನಕಿ ಮೆಲೋಡಿ ಹಾಡುಗಳು",
        "Kannada melody songs SPB S Janaki", "kn", ("film",), "retro", 2, ("romantic", "calm", "nostalgic")),
    _st("janapada", "Kannada janapada songs", "कन्नड़ लोक गीत", "கன்னட நாட்டுப்புற பாடல்கள்", "ಜಾನಪದ ಗೀತೆಗಳು",
        "Kannada janapada geethegalu", "kn", ("folk",), "any", 3, (), True),
    _st("kannada-bhakti", "Kannada devotional songs", "कन्नड़ भक्ति गीत", "கன்னட பக்தி பாடல்கள்", "ಭಕ್ತಿ ಗೀತೆಗಳು",
        "Kannada bhakti geethegalu", "kn", ("devotional",), "any", 2, ("calm",), True),
    # Telugu, Malayalam, Marathi
    _st("telugu-mass", "Telugu mass songs", "तेलुगु मास गाने", "தெலுங்கு மாஸ் பாடல்கள்", "ತೆಲುಗು ಮಾಸ್ ಹಾಡುಗಳು",
        "Telugu mass songs", "te", ("film", "dance"), "new", 5, ("upbeat",), True),
    _st("telugu-melody", "Telugu melodies", "तेलुगु मेलोडी", "தெலுங்கு மெலடி", "ತೆಲುಗು ಮೆಲೋಡಿ",
        "Telugu melody songs", "te", ("film",), "any", 2, ("calm", "romantic")),
    _st("malayalam", "Malayalam evergreen songs", "मलयालम सदाबहार गाने", "மலையாள பழைய பாடல்கள்", "ಮಲಯಾಳಂ ಹಳೆಯ ಹಾಡುಗಳು",
        "Malayalam evergreen songs", "ml", ("film",), "retro", 2, ("nostalgic", "calm")),
    _st("marathi", "Marathi hits", "मराठी हिट गाने", "மராத்தி பாடல்கள்", "ಮರಾಠಿ ಹಾಡುಗಳು",
        "Marathi hit songs", "mr", ("film", "folk"), "any", 4, ("upbeat",), True),
    # English and instrumental
    _st("road-trip", "English road trip songs", "अंग्रेज़ी रोड ट्रिप गाने", "ஆங்கில பயண பாடல்கள்", "ಇಂಗ್ಲಿಷ್ ರೋಡ್ ಟ್ರಿಪ್ ಹಾಡುಗಳು",
        "road trip songs", "en", ("pop",), "any", 4, ("upbeat",), True),
    _st("flute", "Indian flute instrumentals", "बाँसुरी की धुनें", "புல்லாங்குழல் இசை", "ಕೊಳಲು ವಾದನ",
        "Indian flute instrumental", "hi", ("classical",), "any", 1, ("calm",)),
]
BY_ID = {s.id: s for s in CATALOGUE}


# ─── the driver's apps ────────────────────────────────────────────────────

# Search links that open each app (or its website) on a search. No key, no account.
# The Android package names let the phone app ask that app to play straight from the search.
PROVIDERS = {
    "youtube_music": {"name": "YouTube Music", "package": "com.google.android.apps.youtube.music",
                      "url": "https://music.youtube.com/search?q={q}"},
    "spotify": {"name": "Spotify", "package": "com.spotify.music", "url": "https://open.spotify.com/search/{q}"},
    "jiosaavn": {"name": "JioSaavn", "package": "com.jio.media.jiobeats", "url": "https://www.jiosaavn.com/search/{q}"},
    "youtube": {"name": "YouTube", "package": "com.google.android.youtube", "url": "https://www.youtube.com/results?search_query={q}"},
}
DEFAULT_PROVIDER = "youtube_music"
PROVIDER_WORDS = {
    "youtube_music": ["youtube music", "yt music", "यूट्यूब म्यूज़िक", "யூடியூப் மியூசிக்", "ಯೂಟ್ಯೂಬ್ ಮ್ಯೂಸಿಕ್"],
    "spotify": ["spotify", "स्पॉटिफाई", "ஸ்பாட்டிஃபை", "ಸ್ಪಾಟಿಫೈ"],
    "jiosaavn": ["jiosaavn", "saavn", "jio saavn", "जियो सावन", "सावन", "ஜியோசாவன்", "ಜಿಯೋಸಾವನ್"],
    "youtube": ["youtube", "यूट्यूब", "யூடியூப்", "ಯೂಟ್ಯೂಬ್"],
}


def links(query: str) -> dict[str, str]:
    q = urllib.parse.quote(query, safe="")
    return {k: p["url"].format(q=q) for k, p in PROVIDERS.items()}


# ─── matching words ───────────────────────────────────────────────────────

_INDIC = "\u0900-\u097F\u0A00-\u0A7F\u0B80-\u0BFF\u0C00-\u0C7F\u0C80-\u0CFF\u0D00-\u0D7F\u200c\u200d"


def has(text: str, words: list[str]) -> bool:
    """The co-pilot's word rule: a Latin word stands alone; an Indic word starts a word
    (a short one must be the whole word)."""
    t = hearing.normalize(text)
    for w in words:
        w = hearing.normalize(w)
        if re.fullmatch(r"[a-z0-9' ]+", w):
            if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", t):
                return True
        elif re.fullmatch(r"[^a-z]+", w):
            tail = r"(?![" + _INDIC + r"])" if len(w) <= 3 else ""
            if re.search(r"(?<![a-z0-9" + _INDIC + r"])" + re.escape(w) + tail, t):
                return True
        elif w in t:
            return True
    return False


# ─── preferences ──────────────────────────────────────────────────────────


def empty_prefs() -> dict:
    return {"langs": [], "genres": [], "eras": [], "moods": [], "artists": [], "avoid_genres": [], "avoid_langs": [],
            "provider": "", "updated_at": 0.0}


def clean_prefs(p: dict | None) -> dict:
    """Prefs as stored, with anything unknown dropped (they also come from the page)."""
    out = empty_prefs()
    p = p or {}

    def pick(key: str, allowed) -> list[str]:
        vals = p.get(key) or []
        if isinstance(vals, str):
            vals = [vals]
        seen: list[str] = []
        for v in vals:
            v = str(v).strip()
            if v in allowed and v not in seen:
                seen.append(v)
        return seen[:8]

    out["langs"] = pick("langs", MUSIC_LANGS)
    out["genres"] = pick("genres", GENRES)
    out["eras"] = pick("eras", ERAS)
    out["moods"] = pick("moods", MOODS)
    out["avoid_genres"] = [g for g in pick("avoid_genres", GENRES) if g not in out["genres"]]
    out["avoid_langs"] = [g for g in pick("avoid_langs", MUSIC_LANGS) if g not in out["langs"]]
    arts = p.get("artists") or []
    if isinstance(arts, str):
        arts = [arts]
    out["artists"] = []
    for a in arts:
        a = " ".join(re.sub(r"[^\w .'-]", " ", str(a)).split())[:40]
        if a and a.lower() not in [x.lower() for x in out["artists"]]:
            out["artists"].append(a)
    out["artists"] = out["artists"][:6]
    prov = str(p.get("provider") or "")
    out["provider"] = prov if prov in PROVIDERS else ""
    try:
        out["updated_at"] = float(p.get("updated_at") or 0.0)
    except (TypeError, ValueError):
        out["updated_at"] = 0.0
    return out


_CLAUSE = re.compile(r"[,;.!?।]+|\s+(?:but|and not|except|lekin|par|magar|लेकिन|पर|मगर|ஆனா|ஆனால்|ಆದರೆ)\s+", re.I)
_NO_START = re.compile(r"^\s*(?:no|not|without|never|bina|बिना|नहीं|ना)\b", re.I)


def _parse_clause(text: str) -> dict:
    found = {"langs": [], "genres": [], "eras": [], "moods": [], "artists": []}
    for code, words in LANG_WORDS.items():
        if has(text, words):
            found["langs"].append(code)
    for g, words in GENRE_WORDS.items():
        if has(text, words):
            found["genres"].append(g)
    for e, words in ERA_WORDS.items():
        if has(text, words):
            found["eras"].append(e)
    for m, words in MOOD_WORDS.items():
        if has(text, words):
            found["moods"].append(m)
    for key, (words, _sid) in ARTISTS.items():
        if has(text, words):
            found["artists"].append(key)
    return found


def parse(text: str) -> dict:
    """What a line says about music taste: languages, kinds, eras, moods, singers, the app,
    and what the driver does not want ("old Kannada songs, no devotional": the second part
    goes to ``avoid_*``). Only what was said; nothing is guessed."""
    found = {"langs": [], "genres": [], "eras": [], "moods": [], "artists": [], "avoid_langs": [], "avoid_genres": [],
             "provider": "", "negative": False, "tired": False}
    if not text:
        return found
    for clause in [c for c in _CLAUSE.split(text) if c and c.strip()]:
        got = _parse_clause(clause)
        neg = has(clause, NOT_WORDS) or bool(_NO_START.match(clause))
        if neg and (got["langs"] or got["genres"]):
            found["negative"] = True
            for g in got["genres"]:
                if g not in found["avoid_genres"]:
                    found["avoid_genres"].append(g)
            # "no Hindi" is about the language; "no Hindi bhajans" is about bhajans only.
            if not got["genres"]:
                for code in got["langs"]:
                    if code not in found["avoid_langs"]:
                        found["avoid_langs"].append(code)
            continue
        if neg:
            found["negative"] = True
        for k in ("langs", "genres", "eras", "moods", "artists"):
            for v in got[k]:
                if v not in found[k]:
                    found[k].append(v)
    for prov in ("youtube_music", "spotify", "jiosaavn", "youtube"):
        if has(text, PROVIDER_WORDS[prov]):
            found["provider"] = prov
            break
    found["tired"] = has(text, TIRED_WORDS)
    return found


def merge(prefs: dict, said: dict) -> tuple[dict, list[str]]:
    """Add what the driver likes and take away what they don't. Returns the new prefs and
    what changed, as short tokens for the reply ("lang:ta", "-genre:devotional")."""
    p = clean_prefs(prefs)
    changed: list[str] = []
    for g in said.get("avoid_genres", []):
        if g in p["genres"]:
            p["genres"].remove(g)
        if g not in p["avoid_genres"]:
            p["avoid_genres"].append(g)
            changed.append(f"-genre:{g}")
    for code in said.get("avoid_langs", []):
        if code in p["langs"]:
            p["langs"].remove(code)
        if code not in p["avoid_langs"]:
            p["avoid_langs"].append(code)
            changed.append(f"-lang:{code}")
    for key, tag in (("langs", "lang"), ("genres", "genre"), ("eras", "era"), ("moods", "mood")):
        for v in said.get(key, []):
            if v not in p[key]:
                p[key].append(v)
                changed.append(f"{tag}:{v}")
            avoid = "avoid_" + key
            if avoid in p and v in p[avoid]:
                p[avoid].remove(v)
    for a in said.get("artists", []):
        if a.lower() not in [x.lower() for x in p["artists"]]:
            p["artists"].append(a)
            changed.append(f"artist:{a}")
    if said.get("provider") and said["provider"] != p["provider"]:
        p["provider"] = said["provider"]
        changed.append(f"app:{said['provider']}")
    p["updated_at"] = time.time()
    return clean_prefs(p), changed


# ─── the trip ─────────────────────────────────────────────────────────────


@dataclass
class Context:
    """What the trip says about the music. Every field is optional."""

    hour: int = 12  # local hour, 0-23
    moving: bool = False
    tired: bool = False
    km_left: float | None = None
    drive_min: float = 0.0  # minutes driven on this trip so far
    speak_lang: str = "en"  # the language the co-pilot speaks with this driver

    @property
    def night(self) -> bool:
        return self.hour >= 22 or self.hour < 5

    @property
    def early(self) -> bool:
        return 5 <= self.hour < 8


def local_hour(now: float | None = None) -> int:
    return datetime.fromtimestamp(now if now is not None else time.time(), IST).hour


def trip_context(store: Any, truck_id: str, speak_lang: str = "en", hour: int | None = None, tired: bool = False) -> Context:
    """The Context for one truck from the shared state: moving or not, how far is left, how
    long this trip has been going."""
    lt = store.trucks[truck_id]
    moving = lt.status == "driving"
    km_left = max(0.0, lt.route.km - lt.km) if (lt.route is not None and moving) else None
    drive_min = 0.0
    if moving and lt.trip_id:
        try:
            row = store.db.execute("SELECT started FROM trips WHERE id=?", (lt.trip_id,)).fetchone()
            if row and row["started"]:
                drive_min = max(0.0, (time.time() - float(row["started"])) / 60.0)
        except Exception:
            drive_min = 0.0
    return Context(hour=local_hour() if hour is None else int(hour) % 24, moving=moving, tired=tired, km_left=km_left,
                   drive_min=drive_min, speak_lang=speak_lang)


@dataclass
class Pick:
    station: Station
    score: float
    why: list[str] = field(default_factory=list)  # reason tokens, in order of weight

    def as_dict(self, lang: str, provider: str = "") -> dict:
        d = self.station.as_dict(lang)
        d.update({"score": round(self.score, 2), "why": self.why, "reason": reason(self, lang), "links": links(self.station.query),
                  "provider": provider or DEFAULT_PROVIDER})
        return d


def _artist_station(name: str) -> Station:
    """A singer we have no station for: their name is the search."""
    key = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "artist"
    title = {"en": f"{name} songs", "hi": f"{name} के गाने", "ta": f"{name} பாடல்கள்", "kn": f"{name} ಹಾಡುಗಳು"}
    return Station(f"artist:{key}", title, f"{name} songs", "", ("film",), "any", 3, (), True)


def target_energy(ctx: Context, request_moods: list[str]) -> tuple[float, str]:
    """How lively the music should be, and the main reason."""
    if "upbeat" in request_moods:
        return 5.0, "asked_upbeat"
    if "calm" in request_moods:
        return 2.0, "asked_calm"
    if ctx.tired:
        return 4.6, "tired"
    if ctx.moving and ctx.night:
        return 4.3, "night"
    if ctx.moving and ctx.drive_min >= 150:
        return 4.0, "long_drive"
    if ctx.moving and ctx.km_left is not None and ctx.km_left <= 12:
        return 2.6, "nearly_there"
    if ctx.early:
        return 2.5, "morning"
    return 3.5, ""


def recommend(prefs: dict | None, ctx: Context, request: dict | None = None, history: list[dict] | None = None,
              n: int = 4, now: float | None = None) -> list[Pick]:
    """The best few stations for this driver right now, most suitable first and not all
    alike. ``request`` is what the driver asked for this time (parsed words); it filters,
    where prefs only weigh. ``history`` is the driver's recent music events, newest first."""
    p = clean_prefs(prefs)
    req = request or {}
    now = now if now is not None else time.time()
    history = history or []
    want_langs = list(req.get("langs", []))
    want_genres = list(req.get("genres", []))
    want_eras = list(req.get("eras", []))
    avoid_langs = set(p["avoid_langs"]) | set(req.get("avoid_langs", []))
    avoid_genres = set(p["avoid_genres"]) | set(req.get("avoid_genres", []))
    req_moods = list(req.get("moods", []))
    req_artists = list(req.get("artists", []))
    target, why_energy = target_energy(ctx, req_moods)

    disliked: set[str] = set()
    liked: set[str] = set()
    recent: dict[str, float] = {}
    for ev in history:
        sid, kind, ts = ev.get("station"), ev.get("kind"), float(ev.get("ts") or 0)
        if kind == "dislike" and now - ts < 30 * 86400 and sid not in liked:
            disliked.add(sid)
        elif kind == "like" and sid not in disliked:
            liked.add(sid)
        elif kind in ("played", "skip") and sid not in recent:
            recent[sid] = now - ts

    pool: list[Station] = list(CATALOGUE)
    for a in p["artists"] + req_artists:
        if a in ARTISTS:
            continue
        st = _artist_station(a)
        if st.id not in {s.id for s in pool}:
            pool.append(st)

    def allowed(s: Station, strict: bool) -> bool:
        if s.id in disliked:
            return False
        if s.lang in avoid_langs or any(g in avoid_genres for g in s.genres):
            return False
        # A sleepy driver at night gets nothing that lulls (ghazals, kirtan, flute).
        if (ctx.tired or (ctx.night and ctx.moving)) and s.energy <= 1 and "calm" not in req_moods:
            return False
        if not strict:
            return True
        if req_artists:
            ids = {ARTISTS[a][1] if a in ARTISTS else _artist_station(a).id for a in req_artists}
            return s.id in ids
        if want_langs and s.lang not in want_langs:
            return False
        if want_genres and not any(g in s.genres for g in want_genres):
            return False
        if want_eras and s.era not in want_eras and s.era != "any":
            return False
        return True

    cands = [s for s in pool if allowed(s, True)]
    if not cands:
        cands = [s for s in pool if allowed(s, False)]

    fav_artist_ids = {ARTISTS[a][1] if a in ARTISTS else _artist_station(a).id for a in p["artists"]}
    picks: list[Pick] = []
    for s in cands:
        score, why = 0.0, []
        if s.lang and s.lang in p["langs"]:
            score += 3.0
            why.append(f"lang:{s.lang}")
        elif s.lang and not p["langs"] and s.lang == ctx.speak_lang:
            score += 2.0
            why.append(f"speaks:{s.lang}")  # not said as a liking: only the language we talk in
        if any(g in p["genres"] for g in s.genres):
            score += 2.0
            why.append("genre:" + next(g for g in s.genres if g in p["genres"]))
        if s.era in p["eras"]:
            score += 1.5
            why.append(f"era:{s.era}")
        if s.id in fav_artist_ids:
            score += 4.0
            why.insert(0, "artist")
        if any(m in p["moods"] for m in s.moods):
            score += 0.8
        if s.singalong:
            score += 0.3  # songs people know travel better than discoveries on a highway
        if any(m in req_moods for m in s.moods):
            score += 1.5
        if s.id in liked:
            score += 2.0
            why.append("liked")
        if s.id in recent and recent[s.id] < 3 * 3600:
            score -= 3.0  # variety: not the same thing again within a few hours
        # How lively, for this moment of the trip.
        score -= 0.9 * abs(s.energy - target)
        if why_energy in ("night", "tired", "long_drive") and s.singalong:
            score += 1.0  # singing along is what keeps a driver talking and awake
            why.append(why_energy)
        elif why_energy in ("nearly_there", "morning", "asked_calm", "asked_upbeat"):
            why.append(why_energy)
        if ctx.early and "devotional" in s.genres and ("devotional" in p["genres"] or "devotional" in want_genres):
            score += 1.5
            if "morning" not in why:
                why.append("morning")
        picks.append(Pick(s, score, why))

    picks.sort(key=lambda k: (-k.score, k.station.id))
    # Not all alike: after the first, each pick loses a little for every earlier pick of the
    # same language and kind.
    out: list[Pick] = []
    rest = picks[:]
    while rest and len(out) < n:
        def adjusted(k: Pick) -> float:
            same = sum(1 for o in out if o.station.lang == k.station.lang and set(o.station.genres) & set(k.station.genres))
            return k.score - 1.2 * same
        best = max(rest, key=lambda k: (adjusted(k), -picks.index(k)))
        out.append(best)
        rest.remove(best)
    return out


# ─── words the driver hears ───────────────────────────────────────────────


def _t(lang: str, en: str, hi: str, ta: str, kn: str) -> str:
    return {"en": en, "hi": hi, "ta": ta, "kn": kn}.get(lang, en)


def _label(table: dict, key: str, lang: str) -> str:
    return table.get(key, {}).get(lang) or table.get(key, {}).get("en") or key


def reason(pick: Pick, lang: str) -> str:
    """One short "why this" line for the card (and, shortened, for the voice)."""
    parts: list[str] = []
    for w in pick.why[:2]:
        if w == "artist":
            parts.append(_t(lang, "your favourite singer", "आपके पसंदीदा गायक", "உங்களுக்கு பிடித்த பாடகர்", "ನಿಮ್ಮ ಇಷ್ಟದ ಗಾಯಕ"))
        elif w.startswith("lang:"):
            parts.append(_t(lang, "you like {}", "आपको {} पसंद है", "உங்களுக்கு {} பிடிக்கும்", "ನಿಮಗೆ {} ಇಷ್ಟ").format(_label(LANG_LABEL, w[5:], lang)))
        elif w.startswith("genre:"):
            parts.append(_t(lang, "you like {}", "आपको {} पसंद हैं", "உங்களுக்கு {} பிடிக்கும்", "ನಿಮಗೆ {} ಇಷ್ಟ").format(_label(GENRE_LABEL, w[6:], lang)))
        elif w.startswith("era:"):
            parts.append(_t(lang, "you like {}", "आपको {} पसंद हैं", "உங்களுக்கு {} பிடிக்கும்", "ನಿಮಗೆ {} ಇಷ್ಟ").format(_label(ERA_LABEL, w[4:], lang)))
        elif w.startswith("speaks:"):
            parts.append(_t(lang, "in {}", "{} में", "{}ல", "{}ದಲ್ಲಿ").format(_label(LANG_LABEL, w[7:], lang)))
        elif w == "liked":
            parts.append(_t(lang, "you liked it before", "पिछली बार आपको पसंद आया था", "முன்னாடி உங்களுக்கு பிடிச்சது", "ಹಿಂದೆ ನಿಮಗೆ ಇಷ್ಟವಾಗಿತ್ತು"))
        elif w == "night":
            parts.append(_t(lang, "lively songs to sing along to at night", "रात में साथ गाने लायक जोशीले गाने", "இரவில் கூட பாடக்கூடிய உற்சாக பாடல்கள்", "ರಾತ್ರಿ ಜೊತೆಗೆ ಹಾಡಬಹುದಾದ ಉತ್ಸಾಹದ ಹಾಡುಗಳು"))
        elif w == "tired":
            parts.append(_t(lang, "lively songs, but please rest soon", "जोशीले गाने, पर जल्दी आराम कीजिए", "உற்சாக பாடல்கள், ஆனா சீக்கிரம் ஓய்வு எடுங்க", "ಉತ್ಸಾಹದ ಹಾಡುಗಳು, ಆದರೆ ಬೇಗ ವಿಶ್ರಾಂತಿ ಪಡೆಯಿರಿ"))
        elif w == "long_drive":
            parts.append(_t(lang, "a long drive, so songs you know", "लंबा सफ़र है, जाने-पहचाने गाने", "நீண்ட பயணம், தெரிஞ்ச பாடல்கள்", "ದೀರ್ಘ ಪ್ರಯಾಣ, ಗೊತ್ತಿರುವ ಹಾಡುಗಳು"))
        elif w == "nearly_there":
            parts.append(_t(lang, "nearly there, something calm", "मंज़िल पास है, कुछ शांत", "இலக்கு அருகில், அமைதியா ஏதாவது", "ಗಮ್ಯಸ್ಥಾನ ಹತ್ತಿರ, ಸ್ವಲ್ಪ ಶಾಂತ"))
        elif w == "morning":
            parts.append(_t(lang, "for the morning", "सुबह के लिए", "காலைக்கு ஏற்றது", "ಬೆಳಿಗ್ಗೆಗೆ"))
        elif w == "asked_upbeat":
            parts.append(_t(lang, "something lively, as you asked", "आपके कहे मुताबिक़ जोशीला", "நீங்க கேட்ட மாதிரி உற்சாகமா", "ನೀವು ಕೇಳಿದಂತೆ ಉತ್ಸಾಹದ್ದು"))
        elif w == "asked_calm":
            parts.append(_t(lang, "something calm, as you asked", "आपके कहे मुताबिक़ शांत", "நீங்க கேட்ட மாதிரி அமைதியா", "ನೀವು ಕೇಳಿದಂತೆ ಶಾಂತವಾದದ್ದು"))
    return ", ".join(dict.fromkeys(parts))


def describe_changes(changed: list[str], lang: str) -> str:
    """ "Tamil, old songs" from ["lang:ta", "era:retro"]."""
    out: list[str] = []
    for c in changed:
        neg = c.startswith("-")
        kind, _, val = c.lstrip("-").partition(":")
        word = {"lang": lambda: _label(LANG_LABEL, val, lang), "genre": lambda: _label(GENRE_LABEL, val, lang),
                "era": lambda: _label(ERA_LABEL, val, lang), "mood": lambda: val, "artist": lambda: val.title(),
                "app": lambda: PROVIDERS[val]["name"]}.get(kind, lambda: val)()
        out.append(_t(lang, "no {}", "{} नहीं", "{} வேண்டாம்", "{} ಬೇಡ").format(word) if neg else word)
    return ", ".join(out)


# ─── the driver's music, stored ───────────────────────────────────────────


class MusicDesk:
    """Each driver's taste and what they played, liked and skipped. One per server.

    Keyed by truck: in this app one driver drives one truck. Nothing here is shown on the
    fleet desk; what a driver listens to is theirs."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self._prefs: dict[str, dict] = {}

    def prefs(self, truck_id: str) -> dict:
        if truck_id not in self._prefs:
            row = self.db.execute("SELECT prefs FROM music_prefs WHERE truck_id=?", (truck_id,)).fetchone()
            try:
                self._prefs[truck_id] = clean_prefs(json.loads(row["prefs"]) if row else None)
            except (TypeError, ValueError):
                self._prefs[truck_id] = empty_prefs()
        return dict(self._prefs[truck_id])

    def save_prefs(self, truck_id: str, prefs: dict) -> dict:
        p = clean_prefs(prefs)
        p["updated_at"] = time.time()
        blob = json.dumps(p, ensure_ascii=False)
        if self.db.execute("SELECT 1 FROM music_prefs WHERE truck_id=?", (truck_id,)).fetchone():
            self.db.execute("UPDATE music_prefs SET prefs=?, updated_at=? WHERE truck_id=?", (blob, p["updated_at"], truck_id))
        else:
            self.db.execute("INSERT INTO music_prefs (truck_id, prefs, updated_at) VALUES (?, ?, ?)", (truck_id, blob, p["updated_at"]))
        self.db.commit()
        self._prefs[truck_id] = p
        return dict(p)

    def learn(self, truck_id: str, text: str) -> tuple[dict, list[str]]:
        """Read a sentence ("I like old Tamil songs, no devotional") into the driver's prefs."""
        new, changed = merge(self.prefs(truck_id), parse(text))
        if changed:
            new = self.save_prefs(truck_id, new)
        return new, changed

    def log(self, truck_id: str, station: str, kind: str, context: dict | None = None) -> None:
        if kind not in ("played", "like", "dislike", "skip"):
            raise ValueError(f"unknown music event {kind!r}")
        self.db.execute(
            "INSERT INTO music_events (truck_id, station, kind, ts, context) VALUES (?, ?, ?, ?, ?)",
            (truck_id, station[:80], kind, time.time(), json.dumps(context or {}, ensure_ascii=False)[:500]),
        )
        self.db.commit()

    def history(self, truck_id: str, limit: int = 60) -> list[dict]:
        rows = self.db.execute(
            "SELECT station, kind, ts FROM music_events WHERE truck_id=? ORDER BY ts DESC LIMIT ?", (truck_id, limit)
        ).fetchall()
        return [{"station": r["station"], "kind": r["kind"], "ts": r["ts"]} for r in rows]

    def suggest(self, truck_id: str, ctx: Context, request: dict | None = None, n: int = 4) -> list[Pick]:
        return recommend(self.prefs(truck_id), ctx, request, self.history(truck_id), n=n)

    @staticmethod
    def known(sid: str) -> bool:
        """A station id the page may send back: one from the catalogue or a singer's search."""
        return sid in BY_ID or (sid.startswith("artist:") and 7 < len(sid) <= 60)


# ─── what a line asks for ─────────────────────────────────────────────────

# Words that make a line about music even without "song" in it.
STRONG_GENRE = ["bhajan", "bhajans", "qawwali", "ghazal", "kirtan", "gurbani", "kuthu", "bhangra",
                "भजन", "क़व्वाली", "कव्वाली", "ग़ज़ल", "गजल", "कीर्तन", "गुरबाणी", "भांगड़ा",
                "குத்து பாட்டு", "கானா", "ಭಜನೆ", "ಜಾನಪದ ಗೀತೆ"]


def classify(text: str, active: bool = False) -> tuple[str, dict, float] | None:
    """Read one line as a music request, or None when it is not about music.

    Returns (intent, args, confidence):
    - ``play_music`` with the parsed words ("Kishore Kumar ke gaane lagao", "பாட்டு போடு");
    - ``music_pref`` ("I like old Tamil songs", "मुझे भजन पसंद नहीं");
    - ``music_control`` with ``op`` = pause | resume | next_song | other | like | dislike.

    ``active`` is True when music was started in this conversation lately: then a short
    "skip" or "something else" is about the music. Stopping needs a music word ("gaana band
    karo"): a bare "stop" is the trip's pause, never the music's.
    """
    if not text or not text.strip():
        return None
    said = parse(text)
    named = any(said[k] for k in ("langs", "genres", "eras", "artists", "avoid_langs", "avoid_genres"))
    music = has(text, MUSIC_WORDS) or has(text, STRONG_GENRE) or bool(said["artists"])
    if music or active:
        if music and has(text, STOP_WORDS):
            return "music_control", {"op": "pause"}, 0.9
        if music and active and has(text, RESUME_WORDS) and not has(text, OTHER_WORDS):
            return "music_control", {"op": "resume"}, 0.85
        if has(text, NEXT_SONG_WORDS):
            return "music_control", {"op": "next_song"}, 0.9 if music else 0.8
        if has(text, OTHER_WORDS) and not named:
            return "music_control", {"op": "other"}, 0.9 if music else 0.65
        if active and has(text, GOOD_WORDS):
            return "music_control", {"op": "like"}, 0.85
        if active and has(text, NOT_WORDS) and not named:
            return "music_control", {"op": "dislike"}, 0.85
    if not music:
        return None
    if (named or said["moods"] or said["provider"]) and (has(text, LIKE_WORDS) or said["negative"]) and not has(text, PLAY_WORDS):
        return "music_pref", said, 0.9
    if has(text, PLAY_WORDS):
        return "play_music", said, 0.9
    # "gaana", "Tamil songs", "bhajan": probably a request to play, but ask first.
    return "play_music", said, 0.6
