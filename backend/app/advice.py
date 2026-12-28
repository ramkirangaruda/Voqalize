"""Advice the co-pilot gives a driver, and what the driver did with it.

Kinds
-----
``rest``   take a break: after long continuous driving, or when the driver says they are
           sleepy. Usually names a safe place ahead (fuel station, rest area, dhaba).
           Followed when the truck stops long enough within the grace time.
``speed``  slow down: over the truck limit for the road for a while.
           Followed when the speed comes back under the limit within the grace time.
``avoid``  a restriction ahead blocks this truck (low bridge, weight limit, no entry) and the
           co-pilot rerouted. Ignored if the truck is then seen driving past that spot.
``route``  the suggested route. Ignored when the driver leaves it (a departure seen by GPS).

Each piece of advice is a row in ``advice`` with status open, then followed / ignored /
expired. Whether an ignored one reaches the owner is the owner's rule (app/owner.py).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field


@dataclass
class Advice:
    id: str
    truck_id: str
    trip_id: str | None
    kind: str  # rest | speed | avoid | route
    reason: str  # driving_time | driver_tired | over_limit | restriction | left_route
    clock: float  # the truck's clock when given (GPS time, or simulated time)
    issued_at: float  # wall clock
    lat: float
    lng: float
    detail: dict = field(default_factory=dict)
    status: str = "open"
    outcome: str = ""

    @staticmethod
    def new_id() -> str:
        return "A" + uuid.uuid4().hex[:8]


def _t(lang: str, en: str, hi: str, ta: str, kn: str) -> str:
    return {"en": en, "hi": hi, "ta": ta, "kn": kn}.get(lang, en)


def _km(d: float) -> str:
    return f"{d:.1f}".rstrip("0").rstrip(".") if d < 10 else f"{d:.0f}"


def driver_text(a: Advice, lang: str) -> str:
    """What the co-pilot says to the driver, in their language."""
    d = a.detail
    if a.kind == "rest":
        h = d.get("driving_h", 0)
        hs = f"{h:.1f}".rstrip("0").rstrip(".")
        sug = d.get("suggest")
        where = ""
        if sug:
            name, dist = sug.get("name") or sug.get("kind", ""), _km(sug.get("km", 0))
            where = _t(
                lang,
                f" {name} is {dist} km ahead.",
                f" आगे {dist} किलोमीटर पर {name} है।",
                f" {dist} கிலோமீட்டரில் {name} இருக்கு.",
                f" ಮುಂದೆ {dist} ಕಿಲೋಮೀಟರ್‌ನಲ್ಲಿ {name} ಇದೆ.",
            )
        if a.reason == "driver_tired":
            return _t(
                lang,
                "If you feel sleepy, please pull over at the next safe spot and rest." + where,
                "अगर नींद आ रही है तो अगली सुरक्षित जगह पर गाड़ी रोककर आराम कर लीजिए।" + where,
                "தூக்கம் வந்தா அடுத்த பாதுகாப்பான இடத்துல நிறுத்தி ஓய்வு எடுங்க." + where,
                "ನಿದ್ದೆ ಬಂದರೆ ಮುಂದಿನ ಸುರಕ್ಷಿತ ಜಾಗದಲ್ಲಿ ಲಾರಿ ನಿಲ್ಲಿಸಿ ವಿಶ್ರಾಂತಿ ಪಡೆಯಿರಿ." + where,
            )
        return _t(
            lang,
            f"You have been driving {hs} hours. Please take a half-hour break soon." + where,
            f"आप {hs} घंटे से गाड़ी चला रहे हैं। जल्दी आधे घंटे का आराम कर लीजिए।" + where,
            f"நீங்க {hs} மணி நேரமா ஓட்டுறீங்க. சீக்கிரம் அரை மணி நேரம் ஓய்வு எடுங்க." + where,
            f"ನೀವು {hs} ಗಂಟೆಯಿಂದ ಓಡಿಸುತ್ತಿದ್ದೀರಿ. ಬೇಗ ಅರ್ಧ ಗಂಟೆ ವಿಶ್ರಾಂತಿ ಪಡೆಯಿರಿ." + where,
        )
    if a.kind == "speed":
        lim, spd = int(d.get("limit_kmh", 60)), int(round(d.get("speed_kmh", 0)))
        return _t(
            lang,
            f"Please slow down. The limit for trucks here is {lim}, you are at {spd}.",
            f"थोड़ा धीरे चलिए। यहाँ ट्रक की सीमा {lim} है, आप {spd} पर हैं।",
            f"கொஞ்சம் மெதுவா போங்க. இங்க லாரிக்கு வேக வரம்பு {lim}, நீங்க {spd}ல போறீங்க.",
            f"ದಯವಿಟ್ಟು ನಿಧಾನವಾಗಿ ಓಡಿಸಿ. ಇಲ್ಲಿ ಲಾರಿಗೆ ಮಿತಿ {lim}, ನೀವು {spd}ರಲ್ಲಿ ಇದ್ದೀರಿ.",
        )
    return ""


def owner_text(a: Advice) -> str:
    """One English line for the owner: what was advised."""
    d = a.detail
    if a.kind == "rest":
        base = "Driver said they were sleepy; Saathi asked them to rest" if a.reason == "driver_tired" else (
            f"Saathi asked for a break after {d.get('driving_h', 0):.1f} h of driving")
        sug = d.get("suggest")
        return base + (f" and suggested {sug.get('name') or sug.get('kind')} ({sug.get('kind')}, {_km(sug.get('km', 0))} km ahead)" if sug else "")
    if a.kind == "speed":
        return f"Saathi asked to slow down: {d.get('speed_kmh', 0):.0f} km/h where the truck limit is {d.get('limit_kmh', 0):.0f}"
    if a.kind == "avoid":
        return f"Saathi rerouted around a {d.get('label', 'restriction')} that blocks this truck"
    if a.kind == "route":
        return "Saathi's suggested route"
    return a.kind
