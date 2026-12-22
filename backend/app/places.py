"""Finding a destination by name.

Two sources, in this order:

1. A built-in list of places a truck in Delhi NCR or Bengaluru is likely to be sent to, with
   names in English, Hindi, Tamil and Kannada. It works offline and answers instantly. The
   coordinates are approximate town or area centres, good enough to pick a road, not a
   loading dock.
2. OpenStreetMap's Nominatim search, for anything else (a factory, a mandi, a village). It is
   free but shared: at most one request per second, a real User-Agent, results cached, and
   searches go out only when the built-in list has no confident answer. Set
   ``PLACES_ONLINE=0`` to turn it off, for example on a demo laptop with no internet.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field

import httpx

USER_AGENT = "HighwaySaathi-buildathon-prototype/0.4 (truck navigation demo)"
NOMINATIM = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")


@dataclass
class Place:
    name: str  # the name to show and to say in English
    lat: float
    lng: float
    names: dict[str, str] = field(default_factory=dict)  # spoken/written names by language: hi, ta, kn
    aliases: tuple[str, ...] = ()
    detail: str = ""  # e.g. "Haryana"
    source: str = "builtin"

    def spoken(self, lang: str) -> str:
        if lang in self.names:
            return self.names[lang]
        if not self.names and lang != "en":
            known = _BY_NAME.get(_norm(self.name))  # a place made from coordinates may still be one we know
            if known and lang in known.names:
                return known.names[lang]
        return self.name

    def as_dict(self, lang: str = "en") -> dict:
        return {
            "name": self.name,
            "label": self.spoken(lang),
            "detail": self.detail,
            "lat": round(self.lat, 5),
            "lng": round(self.lng, 5),
            "source": self.source,
        }


def _p(name, lat, lng, hi="", ta="", kn="", aliases=(), detail=""):
    names = {k: v for k, v in (("hi", hi), ("ta", ta), ("kn", kn)) if v}
    return Place(name, lat, lng, names, tuple(aliases), detail)


GAZETTEER: list[Place] = [
    # Delhi NCR
    _p("Delhi", 28.6139, 77.2090, "दिल्ली", "டெல்லி", "ದೆಹಲಿ", ["new delhi", "dilli"], "Delhi"),
    _p("Manesar", 28.3570, 76.9380, "मानेसर", "மானேசர்", "ಮಾನೇಸರ್", ["maneser"], "Haryana"),
    _p("Gurugram", 28.4595, 77.0266, "गुरुग्राम", "குருகிராம்", "ಗುರುಗ್ರಾಮ್", ["gurgaon", "gudgaon", "गुड़गांव"], "Haryana"),
    _p("Noida", 28.5355, 77.3910, "नोएडा", "நொய்டா", "ನೋಯ್ಡಾ", [], "Uttar Pradesh"),
    _p("Greater Noida", 28.4744, 77.5040, "ग्रेटर नोएडा", "கிரேட்டர் நொய்டா", "ಗ್ರೇಟರ್ ನೋಯ್ಡಾ", [], "Uttar Pradesh"),
    _p("Ghaziabad", 28.6692, 77.4538, "गाज़ियाबाद", "காசியாபாத்", "ಘಾಜಿಯಾಬಾದ್", ["ghaziabad", "गाजियाबाद"], "Uttar Pradesh"),
    _p("Faridabad", 28.4089, 77.3178, "फ़रीदाबाद", "பரிதாபாத்", "ಫರಿದಾಬಾದ್", ["फरीदाबाद"], "Haryana"),
    _p("Sonipat", 28.9931, 77.0151, "सोनीपत", "சோனிபட்", "ಸೋನಿಪತ್", ["sonepat"], "Haryana"),
    _p("Panipat", 29.3909, 76.9635, "पानीपत", "பானிபட்", "ಪಾಣಿಪತ್", [], "Haryana"),
    _p("Karnal", 29.6857, 76.9905, "करनाल", "கர்னால்", "ಕರ್ನಾಲ್", [], "Haryana"),
    _p("Ambala", 30.3782, 76.7767, "अंबाला", "அம்பாலா", "ಅಂಬಾಲಾ", ["अम्बाला"], "Haryana"),
    _p("Chandigarh", 30.7333, 76.7794, "चंडीगढ़", "சண்டிகர்", "ಚಂಡೀಗಢ", ["चंडीगढ"], "Chandigarh"),
    _p("Rohtak", 28.8955, 76.6066, "रोहतक", "ரோத்தக்", "ರೋಹ್ಟಕ್", [], "Haryana"),
    _p("Bahadurgarh", 28.6920, 76.9240, "बहादुरगढ़", "பகதூர்கர்", "ಬಹದೂರ್‌ಗಢ", [], "Haryana"),
    _p("Kundli", 28.8780, 77.1180, "कुंडली", "குண்டலி", "ಕುಂಡ್ಲಿ", ["kundli border"], "Haryana"),
    _p("Rewari", 28.1990, 76.6180, "रेवाड़ी", "ரேவாரி", "ರೇವಾರಿ", [], "Haryana"),
    _p("Dharuhera", 28.2060, 76.7980, "धारूहेड़ा", "தாருஹேரா", "ಧಾರುಹೇರಾ", [], "Haryana"),
    _p("Bawal", 28.0850, 76.5830, "बावल", "பாவல்", "ಬಾವಲ್", [], "Haryana"),
    _p("Bhiwadi", 28.2100, 76.8600, "भिवाड़ी", "பிவாடி", "ಭಿವಾಡಿ", [], "Rajasthan"),
    _p("Neemrana", 27.9890, 76.3880, "नीमराना", "நீம்ராணா", "ನೀಮ್ರಾನಾ", [], "Rajasthan"),
    _p("Behror", 27.8890, 76.2830, "बहरोड़", "பெஹ்ரோர்", "ಬೆಹ್ರೋರ್", [], "Rajasthan"),
    _p("Alwar", 27.5530, 76.6346, "अलवर", "அல்வர்", "ಅಲ್ವಾರ್", [], "Rajasthan"),
    _p("Jaipur", 26.9124, 75.7873, "जयपुर", "ஜெய்ப்பூர்", "ಜೈಪುರ", [], "Rajasthan"),
    _p("Agra", 27.1767, 78.0081, "आगरा", "ஆக்ரா", "ಆಗ್ರಾ", [], "Uttar Pradesh"),
    _p("Mathura", 27.4924, 77.6737, "मथुरा", "மதுரா", "ಮಥುರಾ", [], "Uttar Pradesh"),
    _p("Meerut", 28.9845, 77.7064, "मेरठ", "மீரட்", "ಮೀರಟ್", [], "Uttar Pradesh"),
    _p("Palwal", 28.1487, 77.3320, "पलवल", "பல்வால்", "ಪಲ್ವಲ್", [], "Haryana"),
    _p("Azadpur Mandi", 28.7070, 77.1750, "आज़ादपुर मंडी", "ஆசாத்பூர் மண்டி", "ಆಜಾದ್‌ಪುರ ಮಂಡಿ", ["azadpur", "आजादपुर"], "Delhi"),
    _p("Narela", 28.8530, 77.0930, "नरेला", "நரேலா", "ನರೇಲಾ", [], "Delhi"),
    _p("Bawana", 28.7920, 77.0420, "बवाना", "பவானா", "ಬವಾನಾ", [], "Delhi"),
    _p("Mundka", 28.6830, 77.0300, "मुंडका", "முண்ட்கா", "ಮುಂಡ್ಕಾ", [], "Delhi"),
    _p("Okhla", 28.5300, 77.2700, "ओखला", "ஓக்லா", "ಓಖ್ಲಾ", [], "Delhi"),
    _p("Tughlakabad ICD", 28.5010, 77.2790, "तुगलकाबाद", "துக்ளகாபாத்", "ತುಘಲಕಾಬಾದ್", ["tughlakabad", "icd tughlakabad"], "Delhi"),
    _p("Mahipalpur", 28.5450, 77.1290, "महिपालपुर", "மகிபால்பூர்", "ಮಹಿಪಾಲ್‌ಪುರ", [], "Delhi"),
    _p("Dhaula Kuan", 28.5920, 77.1630, "धौला कुआँ", "தவுலா குவான்", "ಧೌಲಾ ಕುವಾನ್", ["dhaula kuan"], "Delhi"),
    _p("Delhi Airport", 28.5562, 77.1000, "दिल्ली हवाई अड्डा", "டெல்லி விமான நிலையம்", "ದೆಹಲಿ ವಿಮಾನ ನಿಲ್ದಾಣ", ["igi airport", "indira gandhi airport"], "Delhi"),
    # Bengaluru city
    _p("Bengaluru", 12.9716, 77.5946, "बेंगलुरु", "பெங்களூரு", "ಬೆಂಗಳೂರು", ["bangalore", "bengalooru", "बैंगलोर", "பெங்களூர்"], "Karnataka"),
    _p("Majestic (KSR Bengaluru)", 12.9767, 77.5713, "मेजेस्टिक", "மெஜெஸ்டிக்", "ಮೆಜೆಸ್ಟಿಕ್", ["majestic", "kempegowda bus station"], "Bengaluru"),
    _p("KR Market", 12.9650, 77.5770, "केआर मार्केट", "கே.ஆர். மார்க்கெட்", "ಕೆ.ಆರ್. ಮಾರುಕಟ್ಟೆ", ["city market", "kr market"], "Bengaluru"),
    _p("Peenya Industrial Area", 13.0285, 77.5197, "पीन्या", "பீன்யா", "ಪೀಣ್ಯ", ["peenya", "peenya industrial estate"], "Bengaluru"),
    _p("Jalahalli", 13.0460, 77.5190, "जालहल्ली", "ஜாலஹள்ளி", "ಜಾಲಹಳ್ಳಿ", [], "Bengaluru"),
    _p("Yeshwanthpur", 13.0285, 77.5409, "यशवंतपुर", "யஷ்வந்த்பூர்", "ಯಶವಂತಪುರ", ["yeshwantpur", "yeshwanthpura"], "Bengaluru"),
    _p("Hebbal", 13.0358, 77.5970, "हेब्बाल", "ஹெப்பால்", "ಹೆಬ್ಬಾಳ", ["hebbala"], "Bengaluru"),
    _p("Yelahanka", 13.1007, 77.5963, "येलहंका", "எலஹங்கா", "ಯಲಹಂಕ", [], "Bengaluru"),
    _p("Whitefield", 12.9698, 77.7500, "व्हाइटफ़ील्ड", "வொயிட்ஃபீல்ட்", "ವೈಟ್‌ಫೀಲ್ಡ್", ["itpl", "itpb"], "Bengaluru"),
    _p("KR Puram", 13.0070, 77.6960, "केआर पुरम", "கே.ஆர். புரம்", "ಕೆ.ಆರ್. ಪುರಂ", ["krishnarajapuram", "k r puram"], "Bengaluru"),
    _p("Marathahalli", 12.9591, 77.6974, "मराठाहल्ली", "மாரத்தஹள்ளி", "ಮಾರತ್ತಹಳ್ಳಿ", ["marathalli"], "Bengaluru"),
    _p("Indiranagar", 12.9784, 77.6408, "इंदिरानगर", "இந்திராநகர்", "ಇಂದಿರಾನಗರ", [], "Bengaluru"),
    _p("Koramangala", 12.9352, 77.6245, "कोरमंगला", "கோரமங்களா", "ಕೋರಮಂಗಲ", [], "Bengaluru"),
    _p("Silk Board", 12.9170, 77.6230, "सिल्क बोर्ड", "சில்க் போர்டு", "ಸಿಲ್ಕ್ ಬೋರ್ಡ್", ["silk board junction"], "Bengaluru"),
    _p("Bommanahalli", 12.9081, 77.6238, "बोम्मनहल्ली", "பொம்மனஹள்ளி", "ಬೊಮ್ಮನಹಳ್ಳಿ", [], "Bengaluru"),
    _p("Electronic City", 12.8456, 77.6603, "इलेक्ट्रॉनिक सिटी", "எலக்ட்ரானிக் சிட்டி", "ಎಲೆಕ್ಟ್ರಾನಿಕ್ ಸಿಟಿ", ["e city", "ecity"], "Bengaluru"),
    _p("Bommasandra", 12.8140, 77.6990, "बोम्मासंद्रा", "பொம்மசந்திரா", "ಬೊಮ್ಮಸಂದ್ರ", [], "Karnataka"),
    _p("Jigani", 12.7800, 77.6340, "जिगनी", "ஜிகனி", "ಜಿಗಣಿ", [], "Karnataka"),
    _p("Anekal", 12.7110, 77.6950, "अनेकल", "ஆனேக்கல்", "ಆನೇಕಲ್", [], "Karnataka"),
    _p("Attibele", 12.7790, 77.7690, "अत्तिबेले", "அத்திப்பள்ளி", "ಅತ್ತಿಬೆಲೆ", ["attibele border"], "Karnataka"),
    _p("Sarjapur", 12.8600, 77.7870, "सरजापुर", "சர்ஜாபுர்", "ಸರ್ಜಾಪುರ", [], "Bengaluru"),
    _p("Kengeri", 12.9100, 77.4830, "केंगेरी", "கெங்கேரி", "ಕೆಂಗೇರಿ", [], "Bengaluru"),
    _p("Kempegowda Airport", 13.1986, 77.7066, "बेंगलुरु हवाई अड्डा", "பெங்களூரு விமான நிலையம்", "ಕೆಂಪೇಗೌಡ ವಿಮಾನ ನಿಲ್ದಾಣ", ["bangalore airport", "bengaluru airport", "kial", "bial"], "Karnataka"),
    _p("Devanahalli", 13.2460, 77.7130, "देवनहल्ली", "தேவனஹள்ளி", "ದೇವನಹಳ್ಳಿ", [], "Karnataka"),
    _p("Hoskote", 13.0707, 77.7980, "होसकोटे", "ஹோஸ்கோட்டே", "ಹೊಸಕೋಟೆ", [], "Karnataka"),
    _p("Nelamangala", 13.0960, 77.3900, "नेलमंगला", "நெலமங்களா", "ನೆಲಮಂಗಲ", [], "Karnataka"),
    _p("Dobbaspet", 13.2330, 77.2800, "डोब्बस्पेट", "தொட்டபேட்டை", "ದಾಬಸ್‌ಪೇಟೆ", ["dabaspet", "dobbaspete"], "Karnataka"),
    _p("Doddaballapur", 13.2940, 77.5370, "दोड्डबल्लापुर", "தொட்டபள்ளாபுரா", "ದೊಡ್ಡಬಳ್ಳಾಪುರ", ["doddaballapura"], "Karnataka"),
    _p("Bidadi", 12.7970, 77.3880, "बिडदी", "பிடதி", "ಬಿಡದಿ", ["bidadi industrial area"], "Karnataka"),
    _p("Ramanagara", 12.7217, 77.2810, "रामनगर", "ராமநகரா", "ರಾಮನಗರ", [], "Karnataka"),
    _p("Channapatna", 12.6513, 77.2070, "चन्नपटना", "சென்னபட்டணா", "ಚನ್ನಪಟ್ಟಣ", [], "Karnataka"),
    _p("Mandya", 12.5218, 76.8951, "मांड्या", "மண்டியா", "ಮಂಡ್ಯ", [], "Karnataka"),
    _p("Mysuru", 12.2958, 76.6394, "मैसूर", "மைசூரு", "ಮೈಸೂರು", ["mysore", "mysooru", "मैसूरु"], "Karnataka"),
    _p("Tumakuru", 13.3392, 77.1140, "तुमकुरु", "தும்கூரு", "ತುಮಕೂರು", ["tumkur"], "Karnataka"),
    _p("Chikkaballapur", 13.4355, 77.7315, "चिक्कबल्लापुर", "சிக்கபள்ளாபுரா", "ಚಿಕ್ಕಬಳ್ಳಾಪುರ", [], "Karnataka"),
    _p("Kolar", 13.1360, 78.1290, "कोलार", "கோலார்", "ಕೋಲಾರ", [], "Karnataka"),
    _p("Malur", 13.0050, 77.9380, "मालूर", "மாலூர்", "ಮಾಲೂರು", [], "Karnataka"),
    _p("Hosur", 12.7409, 77.8253, "होसुर", "ஓசூர்", "ಹೊಸೂರು", [], "Tamil Nadu"),
    _p("Krishnagiri", 12.5186, 78.2137, "कृष्णगिरि", "கிருஷ்ணகிரி", "ಕೃಷ್ಣಗಿರಿ", [], "Tamil Nadu"),
    _p("Hassan", 13.0068, 76.1004, "हासन", "ஹாசன்", "ಹಾಸನ", [], "Karnataka"),
]


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower().strip().replace("\u200c", "").replace("\u200d", "")
    s = s.replace("़", "")  # Hindi nukta: ज़ -> ज
    return re.sub(r"[\s\-_.,']+", " ", s)


def _stem(k: str) -> str:
    """Drop trailing vowel signs and viram so that Indic words match their inflected forms
    (Kannada ಮೈಸೂರು inside ಮೈಸೂರಿಗೆ, Tamil ஜெய்ப்பூர் inside ஜெய்ப்பூருக்கு)."""
    while len(k) > 3 and unicodedata.category(k[-1]) in ("Mc", "Mn"):
        k = k[:-1]
    return k


def _index() -> list[tuple[Place, list[str]]]:
    out = []
    for p in GAZETTEER:
        keys = {_norm(p.name), *[_norm(a) for a in p.aliases], *[_norm(v) for v in p.names.values()]}
        keys |= {_stem(k) for k in keys if not k.isascii()}
        out.append((p, sorted(keys)))
    return out


_INDEX = _index()
_BY_NAME = {_norm(p.name): p for p in GAZETTEER}
for _p_ in GAZETTEER:
    for _a in _p_.aliases:
        _BY_NAME.setdefault(_norm(_a), _p_)


def builtin_search(q: str, limit: int = 5) -> list[tuple[float, Place]]:
    """Score each built-in place against ``q``: 3 exact name, 2 whole word or prefix, 1 contains."""
    nq = _norm(q)
    if len(nq) < 2:
        return []
    scored: list[tuple[float, Place]] = []
    for p, keys in _INDEX:
        best = 0.0
        for k in keys:
            if k == nq:
                best = max(best, 3.0)
            elif k.startswith(nq) or re.search(rf"(?<!\w){re.escape(nq)}(?!\w)", k):
                best = max(best, 2.0 - 0.01 * len(k))
            elif nq in k and len(nq) >= 3:
                best = max(best, 1.0)
            elif len(k) >= 3 and (
                k in nq if not k.isascii() else re.search(rf"(?<!\w){re.escape(k)}(?!\w)", nq)
            ):
                # The query is a longer phrase that contains a place name ("take me to Hosur please").
                best = max(best, 1.5 + 0.01 * len(k))
        if best:
            scored.append((best, p))
    scored.sort(key=lambda x: -x[0])
    return scored[:limit]


# ─── Nominatim ───────────────────────────────────────────────────────────────

_lock = threading.Lock()
_last_call = 0.0
_cache: dict[str, list[dict]] = {}
_CACHE_FILE = os.environ.get("PLACES_CACHE") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "places_cache.json"
)
try:
    with open(_CACHE_FILE, encoding="utf-8") as _f:
        _cache.update(json.load(_f))
except (OSError, ValueError):
    pass


def online() -> bool:
    return os.environ.get("PLACES_ONLINE", "1") not in ("0", "false", "no")


def _save_cache() -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_FILE), exist_ok=True)
        with open(_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(dict(list(_cache.items())[-500:]), f, ensure_ascii=False)
    except OSError:
        pass


def nominatim_search(q: str, lang: str = "en", limit: int = 5, near: tuple[float, float] | None = None) -> list[Place]:
    """Search OpenStreetMap. Cached, and limited to one request per second."""
    global _last_call
    key = f"{lang}|{_norm(q)}"
    if key in _cache:
        return [Place(**d) for d in _cache[key]]
    if not online():
        return []
    params = {"q": q, "format": "jsonv2", "limit": str(limit), "countrycodes": "in", "accept-language": f"{lang},en"}
    if near:
        lat, lng = near
        params["viewbox"] = f"{lng - 2.5},{lat + 2.5},{lng + 2.5},{lat - 2.5}"
    with _lock:
        wait = 1.1 - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait)
        try:
            r = httpx.get(NOMINATIM, params=params, headers={"User-Agent": USER_AGENT}, timeout=5.0)
            _last_call = time.time()
            r.raise_for_status()
            rows = r.json()
        except (httpx.HTTPError, ValueError):
            _last_call = time.time()
            return []
    out: list[Place] = []
    for row in rows:
        try:
            parts = [p.strip() for p in row.get("display_name", "").split(",")]
            name = row.get("name") or parts[0]
            detail = ", ".join(parts[1:3]) if len(parts) > 1 else ""
            out.append(Place(name, float(row["lat"]), float(row["lon"]), {}, (), detail, "osm"))
        except (KeyError, ValueError):
            continue
    _cache[key] = [p.__dict__ for p in out]
    _save_cache()
    return out


def search(q: str, lang: str = "en", limit: int = 6, near: tuple[float, float] | None = None, online_ok: bool = True) -> list[Place]:
    """Built-in matches first; ask OpenStreetMap only when none of them is a confident match."""
    local = builtin_search(q, limit)
    results = [p for _, p in local]
    confident = bool(local) and local[0][0] >= 2.0
    if online_ok and not confident and len(_norm(q)) >= 3:
        have = {(round(p.lat, 2), round(p.lng, 2)) for p in results}
        for p in nominatim_search(q, lang, limit, near):
            if (round(p.lat, 2), round(p.lng, 2)) not in have:
                results.append(p)
    return results[:limit]


def best(q: str, lang: str = "en", near: tuple[float, float] | None = None) -> Place | None:
    r = search(q, lang, 1, near)
    return r[0] if r else None


def suggest(near: tuple[float, float] | None, limit: int = 8) -> list[Place]:
    """Places to offer before the driver has typed anything: the closest built-in places,
    with the bigger cities first among equals."""
    if near is None:
        return GAZETTEER[:limit]
    from .geo import haversine_km

    ranked = sorted(GAZETTEER, key=lambda p: haversine_km(near, (p.lat, p.lng)))
    return ranked[:limit]
