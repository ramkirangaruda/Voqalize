"""Food stops along the route: cheap, good dhabas and restaurants a truck can actually stop at.

A driver who eats well at a fair price, with room to park the truck, is a happier and safer
driver. This module finds the places to eat along every route a truck may drive, scores them
for a truck driver, and picks the one to suggest for the next meal ("Lunch stop in 40 km:
Sharma Dhaba, cheap, truck parking, drivers give it 4.3").

**Where the places come from (all free).**

- OpenStreetMap: restaurants, fast food, food courts, cafes and tea stalls, highway service
  areas, plus what is next to them (truck parking, rest areas, fuel pumps). Built once into
  ``backend/data/food.json.gz`` by ``tools/build_food.py`` (from Geofabrik's extracts, or the
  Overpass API) and read from that file; the app never calls a map service while running.
- Drivers: a star rating and the meal price after a stop (by voice or a tap), whether a truck
  can park there, whether it is pure veg, and places the map does not have yet ("yahan accha
  dhaba hai"). Stored in the database and shared with every driver, like hazard reports.

**Honest limits, said on screen.** OpenStreetMap has no ratings and almost never a price, and
many highway dhabas are not mapped at all. Until drivers rate a place, "cheap" is a guess from
what the place is (a dhaba or a canteen, not a chain), never a number, and "good" is unknown.
No paid or scraped ratings are used.

**The score** (0-100, with the reasons in words): truck parking (mapped, next to a truck park,
rest area or fuel pump, or what drivers say), price (drivers' median meal price, else the kind
of place), drivers' stars (averaged with a prior, so one rating cannot make a place), the
truck's veg or non-veg preference, open at the time the truck gets there, how far off the
road it is, and whether it is on the driver's side of a divided highway (India drives on the
left, so a place on the right of a dual carriageway means a U-turn for a truck).

**Meal times.** The truck's arrival time at each stop comes from the route's own drive times.
The next meal window the trip runs through (breakfast 7-10, lunch 12:30-3, dinner 7:30-10:30)
gets the best stop the truck reaches inside it. On a long trip with no meal in it, a tea break
is suggested after about three hours of driving.
"""

from __future__ import annotations

import bisect
import gzip
import json
import math
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from loguru import logger

from . import geo

DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "food.json.gz"
ATTRIBUTION = "Places: OpenStreetMap contributors (ODbL). Ratings and prices: our drivers."

# ─── what a place is ─────────────────────────────────────────────────────────

# Names that say "a cheap place to eat" in India (a dhaba, a canteen, a mess, a tea stall, a
# South Indian "hotel" or darshini), in the scripts drivers and mappers use.
_CHEAP = re.compile(
    r"\b(dhabb?a|dhaaba|dabha|bhojn?alaya?|bhojanalay|mess|canteen|tiffin|udupi|darshini|chai|tea|"
    r"chaiwala|chai wala|tea stall|tea shop|military hotel|hotel|thali|bhavan|bhawan|sagar)\b"
    r"|ढाबा|ढाबे|भोजनालय|भोजनालया|चाय|होटल|ಡಾಬಾ|ದಾಬಾ|ಹೋಟೆಲ್|ದರ್ಶಿನಿ|ಉಪಹಾರ|ಖಾನಾವಳಿ|ಟೀ|உணவகம்|மெஸ்|ஹோட்டல்|டீ|தாபா",
    re.I,
)
_DHABA = re.compile(r"\b(dhabb?a|dhaaba|dabha|dhabas)\b|ढाबा|ढाबे|ಡಾಬಾ|ದಾಬಾ|தாபா", re.I)
_TEA = re.compile(r"\b(chai|tea|chaiwala|chai wala|chaayos)\b|चाय|ಟೀ|ಚಹಾ|டீ", re.I)
# Chains: fine food, but not what a driver means by a cheap meal, and rarely room for a truck.
_COSTLY = re.compile(
    r"\b(mcdonald'?s?|kfc|domino'?s?|pizza hut|starbucks|burger king|subway|barbeque nation|"
    r"cafe coffee day|ccd|costa coffee|taco bell|dunkin|baskin|haldiram'?s?|bikanervala|sagar ratna|"
    r"wow!? momo|faasos|behrouz|tim hortons|chili'?s|hard rock|social|theobroma|the beer cafe|chaayos|chai point|third wave|blue tokai|wow china|"
    r"mad over donuts|krispy kreme|nando'?s|pizza express)\b",
    re.I,
)
_PURE_VEG = re.compile(
    r"\b(pure veg|pure vegetarian|shudh|shuddh|vaishno|vaishnav|vaishnavi|jain|veg only)\b"
    r"|शुद्ध|वैष्णो|वैष्णव|शाकाहारी|ಸಸ್ಯಾಹಾರಿ|சைவ",
    re.I,
)
_MEAT = re.compile(
    r"\b(non[- ]?veg|chicken|mutton|meat|fish|biryani|kebab|kabab|tandoori chicken|military)\b"
    r"|चिकन|मटन|मांसाहारी|बिरयानी|ಮಾಂಸಾಹಾರಿ|ಬಿರಿಯಾನಿ|ಮಿಲಿಟರಿ|அசைவ|பிரியாணி|சிக்கன்",
    re.I,
)

KINDS = ("dhaba", "restaurant", "fast_food", "food_court", "cafe", "tea", "services")
KIND_LABEL = {
    "dhaba": {"en": "dhaba", "hi": "ढाबा", "ta": "தாபா", "kn": "ಡಾಬಾ"},
    "restaurant": {"en": "restaurant", "hi": "रेस्टोरेंट", "ta": "உணவகம்", "kn": "ಹೋಟೆಲ್"},
    "fast_food": {"en": "snack place", "hi": "नाश्ते की दुकान", "ta": "சிற்றுண்டி கடை", "kn": "ತಿಂಡಿ ಅಂಗಡಿ"},
    "food_court": {"en": "food court", "hi": "फ़ूड कोर्ट", "ta": "உணவு அரங்கம்", "kn": "ಫುಡ್ ಕೋರ್ಟ್"},
    "cafe": {"en": "cafe", "hi": "कैफ़े", "ta": "கஃபே", "kn": "ಕೆಫೆ"},
    "tea": {"en": "tea stall", "hi": "चाय की दुकान", "ta": "டீக்கடை", "kn": "ಟೀ ಅಂಗಡಿ"},
    "services": {"en": "highway food plaza", "hi": "हाईवे फ़ूड प्लाज़ा", "ta": "நெடுஞ்சாலை உணவு மையம்", "kn": "ಹೆದ್ದಾರಿ ಫುಡ್ ಪ್ಲಾಜಾ"},
}

# What the map says about parking for a truck at or next to a place, best first.
#   mapped:  the place itself is tagged for trucks (hgv=yes, truck parking)
#   near:    a truck park, rest area or highway service area within NEAR_KM
#   fuel:    a fuel pump within NEAR_KM (big forecourt; trucks pull in)
#   likely:  a highway dhaba or food plaza with nothing mapped (usually has open ground)
#   "":      nothing known
PARKING_LEVELS = ("mapped", "near", "fuel", "likely", "")
NEAR_KM = 0.15


def classify_osm(tags: dict) -> dict | None:
    """One OpenStreetMap object's tags as a food place (without position), or None."""
    amenity = tags.get("amenity", "")
    highway = tags.get("highway", "")
    name = (tags.get("name") or tags.get("name:en") or "").strip()
    alltext = " ".join(v for k, v in tags.items() if k.startswith("name") or k in ("brand", "operator", "cuisine"))
    if amenity in ("restaurant", "fast_food", "food_court", "cafe"):
        kind = amenity
    elif highway == "services":
        kind = "services"
    elif name and _DHABA.search(alltext):
        kind = "dhaba"  # a dhaba mapped as something else (a shop, a building)
    else:
        return None
    if not name and kind != "services":
        return None  # an unnamed restaurant is not something a driver can be sent to
    if _DHABA.search(alltext):
        kind = "dhaba"
    elif kind == "cafe" and _TEA.search(alltext):
        kind = "tea"
    brand = (tags.get("brand") or "").strip()
    cuisine = (tags.get("cuisine") or "").lower()
    # Diet: what the tags say first, then the name.
    dv, dn = tags.get("diet:vegetarian", ""), tags.get("diet:non-vegetarian", "") or tags.get("diet:meat", "")
    if dv == "only" or (_PURE_VEG.search(alltext) and dn not in ("yes", "only")) or ("vegetarian" in cuisine and dn not in ("yes", "only")):
        diet = "veg_only"
    elif dn in ("yes", "only") or _MEAT.search(alltext):
        diet = "nonveg"
    elif dv == "yes":
        diet = "veg"
    else:
        diet = ""
    if _COSTLY.search(alltext) or (brand and kind in ("fast_food", "cafe")):
        price = "costly"
    elif kind in ("dhaba", "tea") or _CHEAP.search(alltext):
        price = "cheap"
    elif kind == "fast_food" and not brand:
        price = "cheap"
    else:
        price = "mid"
    parking = ""
    if tags.get("hgv") in ("yes", "designated") or tags.get("parking:hgv") in ("yes", "designated") or tags.get("truck") == "yes" or tags.get("capacity:hgv"):
        parking = "mapped"
    out = {"name": name or "Highway food plaza", "kind": kind, "diet": diet, "price": price, "parking": parking,
           "hours": (tags.get("opening_hours") or "").strip()[:120], "brand": brand[:40], "cuisine": cuisine[:60]}
    names = {k[5:]: v for k, v in tags.items() if k in ("name:hi", "name:ta", "name:kn") and v.strip()}
    if names:
        out["names"] = names
    return out


def is_truck_spot(tags: dict) -> str | None:
    """'near' for a truck park, rest area or service area; 'fuel' for a fuel pump; else None."""
    if tags.get("highway") in ("rest_area", "services"):
        return "near"
    if tags.get("amenity") == "parking" and (tags.get("hgv") in ("yes", "designated") or tags.get("parking") == "truck" or "hgv" in tags.get("access", "") or tags.get("capacity:hgv")):
        return "near"
    if tags.get("amenity") == "truck_stop" or tags.get("highway") == "truck_stop":
        return "near"
    if tags.get("amenity") == "fuel":
        return "fuel"
    return None


def element_center(el: dict) -> tuple[float, float] | None:
    """(lat, lng) of an Overpass element: a node's own position, or a way's centre."""
    if "lat" in el and "lon" in el:
        return (el["lat"], el["lon"])
    c = el.get("center")
    if c:
        return (c["lat"], c["lon"])
    g = el.get("geometry")
    if g:
        return (sum(p["lat"] for p in g) / len(g), sum(p["lon"] for p in g) / len(g))
    return None


def records_from_osm(elements: list[dict]) -> list[list]:
    """Overpass-style elements (nodes and ways with tags and a position) to the compact rows of
    food.json.gz: [id, name, lat, lng, kind, diet, price, parking, hours, brand, cuisine, names].
    Parking is upgraded when a truck park, rest area or fuel pump is within NEAR_KM, and a place
    mapped twice (a node and its building) is kept once."""
    places: list[tuple[str, float, float, dict]] = []
    spots: dict[tuple[int, int], list[tuple[float, float, str]]] = {}
    for el in elements:
        tags = el.get("tags") or {}
        pos = element_center(el)
        if pos is None:
            continue
        spot = is_truck_spot(tags)
        if spot:
            spots.setdefault(_cell(*pos), []).append((pos[0], pos[1], spot))
        rec = classify_osm(tags)
        if rec is not None:
            places.append((f"{el.get('type', 'node')[0]}{el['id']}", pos[0], pos[1], rec))
    rows: list[list] = []
    kept: dict[tuple[int, int], list[tuple[float, float, str]]] = {}
    rank = {lvl: i for i, lvl in enumerate(PARKING_LEVELS)}
    for pid, lat, lng, rec in sorted(places, key=lambda p: (p[0][0] != "n", p[0])):  # nodes first
        key = rec["name"].lower()
        twins = [k for c in _cells_around(lat, lng, 1) for k in kept.get(c, [])]
        if any(n == key and geo.haversine_km((lat, lng), (a, b)) < 0.12 for a, b, n in twins):
            continue
        kept.setdefault(_cell(lat, lng), []).append((lat, lng, key))
        best = rec["parking"]
        for c in _cells_around(lat, lng, 1):
            for a, b, spot in spots.get(c, []):
                if (a, b) != (lat, lng) and geo.haversine_km((lat, lng), (a, b)) <= NEAR_KM and rank[spot] < rank[best]:
                    best = spot
        if not best and rec["kind"] in ("dhaba", "services"):
            best = "likely"
        rows.append([pid, rec["name"], round(lat, 6), round(lng, 6), rec["kind"], rec["diet"], rec["price"], best,
                     rec["hours"], rec["brand"], rec["cuisine"], rec.get("names") or {}])
    return rows


# ─── opening hours ───────────────────────────────────────────────────────────

_DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]


def open_at(spec: str, when: datetime) -> bool | None:
    """Whether an OpenStreetMap ``opening_hours`` value says the place is open at ``when``.

    Handles what Indian food places actually carry: "24/7", "Mo-Su 06:00-23:00", several rules
    separated by ";" (a later rule wins for its days), day lists and ranges ("Mo-Fr,Su"),
    several time spans ("11:00-15:00,19:00-23:30"), spans past midnight ("18:00-02:00") and
    "off"/"closed". Anything else gives None (unknown), never a guess."""
    s = (spec or "").strip()
    if not s:
        return None
    if s in ("24/7", "Mo-Su 00:00-24:00", "00:00-24:00"):
        return True
    day = when.weekday()
    minute = when.hour * 60 + when.minute
    prev_day = (day - 1) % 7
    result: bool | None = None
    matched_any = False
    for rule in [r.strip() for r in s.split(";") if r.strip()]:
        rule = re.sub(r"\bPH\s*(off|closed)\b", "", rule).strip().strip(",").strip()
        if not rule:
            continue
        m = re.fullmatch(r"((?:(?:Mo|Tu|We|Th|Fr|Sa|Su|PH)(?:-(?:Mo|Tu|We|Th|Fr|Sa|Su))?,?\s*)+)?\s*(.*)", rule)
        if not m:
            return None
        days_part, times = (m.group(1) or "").strip(), m.group(2).strip()
        days = set(range(7))
        if days_part:
            days = set()
            for part in re.split(r"\s*,\s*", days_part.strip(", ")):
                if part == "PH" or not part:
                    continue
                if "-" in part:
                    a, b = part.split("-")
                    i, j = _DAYS.index(a), _DAYS.index(b)
                    k = i
                    while True:
                        days.add(k)
                        if k == j:
                            break
                        k = (k + 1) % 7
                else:
                    days.add(_DAYS.index(part))
        if times.lower() in ("off", "closed"):
            if day in days:
                result, matched_any = False, True
            continue
        if times in ("24/7", "00:00-24:00"):
            if day in days:
                result, matched_any = True, True
            continue
        spans = [t.strip() for t in times.split(",") if t.strip()]
        if not spans:
            return None
        here: bool | None = None
        for sp in spans:
            tm = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\+?", sp)
            if not tm:
                return None
            a = int(tm.group(1)) * 60 + int(tm.group(2))
            b = int(tm.group(3)) * 60 + int(tm.group(4))
            if b > a:
                if day in days and a <= minute < b:
                    here = True
                if b > 1440 and prev_day in days and minute < b - 1440:
                    here = True
            else:  # past midnight: 18:00-02:00
                if (day in days and minute >= a) or (prev_day in days and minute < b):
                    here = True
        if day in days or here:
            matched_any = True
            result = bool(here)
    return result if matched_any else False


# ─── records ─────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class Place:
    id: str
    name: str
    lat: float
    lng: float
    kind: str = "restaurant"
    diet: str = ""  # veg_only | veg | nonveg | "" (not known)
    price: str = "mid"  # cheap | mid | costly (a guess from what the place is)
    parking: str = ""  # see PARKING_LEVELS
    hours: str = ""
    brand: str = ""
    cuisine: str = ""
    names: dict = field(default_factory=dict)
    source: str = "osm"  # osm | driver
    added_by: str | None = None
    added_at: float = 0.0

    def name_in(self, lang: str) -> str:
        return self.names.get(lang) or self.name


@dataclass
class Ratings:
    """What drivers said about one place."""

    stars: list[int] = field(default_factory=list)
    prices: list[int] = field(default_factory=list)
    parking_yes: int = 0
    parking_no: int = 0
    veg_only: int = 0
    last: float = 0.0
    trucks: set = field(default_factory=set)

    PRIOR = 3.5  # a new place starts as "fine", and...
    PRIOR_WEIGHT = 2.0  # ...counts as two such ratings, so one 5 or one 1 cannot make or break it

    @property
    def n(self) -> int:
        return len(self.stars)

    @property
    def avg(self) -> float | None:
        return sum(self.stars) / len(self.stars) if self.stars else None

    @property
    def shrunk(self) -> float:
        return (sum(self.stars) + self.PRIOR * self.PRIOR_WEIGHT) / (len(self.stars) + self.PRIOR_WEIGHT)

    @property
    def price(self) -> int | None:
        if not self.prices:
            return None
        p = sorted(self.prices)
        mid = len(p) // 2
        return p[mid] if len(p) % 2 else round((p[mid - 1] + p[mid]) / 2)


@dataclass
class Stop:
    """A place along one route: where it is on the route and how to get in."""

    place: Place
    km: float  # along the route, from its start
    off_km: float  # from the road
    side: str  # left | right
    across: bool  # on the far side of a divided road (a U-turn for a truck)


MEALS = [
    ("breakfast", 7 * 60, 10 * 60),
    ("lunch", 12 * 60 + 30, 15 * 60),
    ("dinner", 19 * 60 + 30, 22 * 60 + 30),
]
MEAL_LABEL = {
    "breakfast": {"en": "Breakfast", "hi": "नाश्ता", "ta": "காலை உணவு", "kn": "ತಿಂಡಿ"},
    "lunch": {"en": "Lunch", "hi": "दोपहर का खाना", "ta": "மதிய உணவு", "kn": "ಮಧ್ಯಾಹ್ನದ ಊಟ"},
    "dinner": {"en": "Dinner", "hi": "रात का खाना", "ta": "இரவு உணவு", "kn": "ರಾತ್ರಿ ಊಟ"},
    "break": {"en": "Tea break", "hi": "चाय का ब्रेक", "ta": "டீ இடைவேளை", "kn": "ಚಹಾ ವಿರಾಮ"},
}
DIETS = ("any", "veg", "nonveg")


def _cell(lat: float, lng: float) -> tuple[int, int]:
    return (int(math.floor(lat / 0.01)), int(math.floor(lng / 0.01)))


def _cells_around(lat: float, lng: float, r: int) -> list[tuple[int, int]]:
    ci, cj = _cell(lat, lng)
    return [(ci + di, cj + dj) for di in range(-r, r + 1) for dj in range(-r, r + 1)]


# ─── the guide ───────────────────────────────────────────────────────────────


class FoodGuide:
    """Food places, drivers' ratings and stops, and the suggestions made from them."""

    CORRIDOR_KM = 0.3  # a place further than this from the road is not a roadside stop for a truck
    DEMO_CORRIDOR_KM = 1.0  # the hand-drawn demo roads are only roughly where the real ones are
    GOOD = 60  # a score at or above this is a "good" stop
    MIN_AHEAD_KM = 2.0  # don't suggest a place the truck is about to pass
    ALERT_KM = 30.0  # say the meal suggestion this far ahead (or ALERT_MIN minutes)...
    ALERT_MIN = 35.0
    NEAR_ALERT_KM = 2.0  # ...and again when it is this close
    EARLY_MIN = 20  # a stop reached this long before a meal window still counts for it
    BREAK_AFTER_H = 3.0  # on a long trip with no meal window, a tea break around here
    STOP_KM = 0.12  # a truck standing this close to a place is stopped at it
    LEAVE_KM = 0.3
    MIN_STOP_S = float(os.environ.get("FOOD_MIN_STOP_S", "600"))  # a stop this long is a meal or tea stop
    PRICE_RANGE = (10, 1500)  # a meal price in rupees outside this is a mishearing

    def __init__(self, store, places: list[Place] | None = None, path: str | None = None, clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self.db = store.db
        self.clock = clock
        self.lock = threading.RLock()
        self.places: dict[str, Place] = {}
        self.grid: dict[tuple[int, int], list[Place]] = {}
        self.meta: dict = {}
        self.ratings: dict[str, Ratings] = {}
        self.prefs: dict[str, str] = {}
        self.gen = 0  # bumped when places, ratings or preferences change (cached picks are redone)
        self.geo_gen = 0  # bumped when places are added or removed (cached route stops are redone)
        self._route_stops: dict[int, tuple[object, int, float, list[Stop]]] = {}
        self._here: dict[str, dict] = {}  # truck -> {"place", "since", "last"} while stopped at a place
        self._picks: dict[str, tuple] = {}  # truck -> (time, route, km, pick, gen)
        self.file_state = "none"
        if places is not None:
            for p in places:
                self._index(p)
            self.file_state = "given"
        else:
            self._load_file(path)
        self._load_db()

    # ─── loading ──────────────────────────────────────────────────────

    def _index(self, p: Place) -> None:
        old = self.places.get(p.id)
        if old is not None:
            cell = self.grid.get(_cell(old.lat, old.lng), [])
            if old in cell:
                cell.remove(old)
        self.places[p.id] = p
        self.grid.setdefault(_cell(p.lat, p.lng), []).append(p)
        self.geo_gen += 1

    def _load_file(self, path: str | None) -> None:
        path = path if path is not None else os.environ.get("FOOD_FILE", "")
        if path.strip().lower() in ("none", "off", "0"):
            self.file_state = "off"
            return
        f = Path(path) if path else DATA_FILE
        if not f.exists():
            self.file_state = "missing"
            logger.info("food: no {} (run tools/build_food.py); only driver-added places", f.name)
            return
        try:
            with gzip.open(f, "rt", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as exc:  # a broken file must not stop the server
            self.file_state = "broken"
            logger.warning("food: could not read {}: {}", f, exc)
            return
        self.meta = data.get("meta", {})
        for row in data.get("places", []):
            pid, name, lat, lng, kind, diet, price, parking, hours, brand, cuisine, names = (list(row) + [{}] * 12)[:12]
            if price != "costly" and _COSTLY.search(f"{name} {brand or ''}"):
                price = "costly"  # the chain list grew after the file was built
            self._index(Place(f"osm:{pid}", name, lat, lng, kind, diet or "", price or "mid", parking or "", hours or "", brand or "",
                              cuisine or "", names or {}))
        self.file_state = "loaded"
        logger.info("food: {} places from OpenStreetMap ({})", len(self.places), self.meta.get("fetched", "?"))

    def _load_db(self) -> None:
        for r in self.db.execute("SELECT * FROM food_places").fetchall():
            self._index(Place(r["id"], r["name"], r["lat"], r["lng"], r["kind"] or "dhaba", r["diet"] or "", "cheap", "", "", "", "", {},
                              "driver", r["added_by"], r["added_at"] or 0.0))
        for r in self.db.execute("SELECT * FROM food_ratings ORDER BY ts").fetchall():
            self._apply_rating(r["place_id"], r["truck_id"], r["stars"], r["price_inr"], r["parking"], r["veg_only"], r["ts"] or 0.0)
        for r in self.db.execute("SELECT * FROM food_prefs").fetchall():
            if r["diet"] in DIETS:
                self.prefs[r["truck_id"]] = r["diet"]

    def _apply_rating(self, pid, truck, stars, price, parking, veg_only, ts) -> None:
        rt = self.ratings.setdefault(pid, Ratings())
        if stars:
            rt.stars.append(int(stars))
        if price:
            rt.prices.append(int(price))
        if parking == 1:
            rt.parking_yes += 1
        elif parking == 0:
            rt.parking_no += 1
        if veg_only:
            rt.veg_only += 1
        rt.last = max(rt.last, ts or 0.0)
        if truck:
            rt.trucks.add(truck)

    # ─── clock ────────────────────────────────────────────────────────

    def now_ist(self, at: str | None = None) -> datetime:
        """The time in India. ``at`` ("13:05") or FOOD_CLOCK pins the time of day, for a demo
        recorded at a time when no meal is near."""
        t = datetime.fromtimestamp(self.clock(), geo.IST)
        pin = (at or os.environ.get("FOOD_CLOCK", "")).strip()
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", pin)
        if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
            t = t.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        return t

    # ─── places along a route ─────────────────────────────────────────

    def corridor_km(self) -> float:
        return self.DEMO_CORRIDOR_KM if geo.DATASET == "demo" else self.CORRIDOR_KM

    def stops_on_route(self, route) -> list[Stop]:
        """Every place within the corridor of the route, in driving order (cached per route)."""
        if route is None or len(route.points) < 2:
            return []
        with self.lock:
            corridor = self.corridor_km()
            hit = self._route_stops.get(id(route))
            if hit is not None and hit[0] is route and hit[1] == self.geo_gen and hit[2] == corridor:
                return hit[3]
            stops = self._find_stops(route, corridor) if self.places else []
            self._route_stops[id(route)] = (route, self.geo_gen, corridor, stops)
            if len(self._route_stops) > 64:
                for k in list(self._route_stops)[:16]:
                    del self._route_stops[k]
            return stops

    def _find_stops(self, route, corridor: float) -> list[Stop]:
        pts, cum = route.points, route.cum_km
        r = max(1, math.ceil(corridor / 1.0))  # cells are about a kilometre
        seen: dict[str, float] = {}  # place id -> km of the sample that found it
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            seg = max(cum[i + 1] - cum[i], 1e-9)
            n = max(1, int(seg / 0.5))
            for k in range(n + 1):
                f = k / n
                lat, lng = a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
                for c in _cells_around(lat, lng, r):
                    for p in self.grid.get(c, ()):
                        if p.id not in seen:
                            seen[p.id] = cum[i] + f * seg
        out: list[Stop] = []
        for pid, k_guess in seen.items():
            p = self.places[pid]
            lo = bisect.bisect_left(cum, k_guess - corridor - 1.5) - 1
            hi = bisect.bisect_right(cum, k_guess + corridor + 1.5) + 1
            best = None
            for i in range(max(0, lo), min(len(pts) - 1, hi)):
                d, f = geo._point_segment_km((p.lat, p.lng), pts[i], pts[i + 1])
                if best is None or d < best[0]:
                    best = (d, i, f)
            if best is None or best[0] > corridor:
                continue
            d, i, f = best
            km = cum[i] + f * (cum[i + 1] - cum[i])
            side = _side(pts[i], pts[i + 1], (p.lat, p.lng))
            span = route.edge_at(km)
            divided = bool(span and geo.EDGES.get(span[0]) is not None and geo.EDGES[span[0]].oneway)
            out.append(Stop(p, km, d, side, divided and side == "right" and d > 0.015))
        out.sort(key=lambda s: s.km)
        return out

    # ─── time along a route ───────────────────────────────────────────

    @staticmethod
    def hours_to(route, from_km: float, to_km: float) -> float:
        """Driving hours between two points of the route, from its pieces' planning speeds."""
        if to_km <= from_km:
            return 0.0
        h = 0.0
        for eid, k0, k1 in route.spans:
            lo, hi = max(k0, from_km), min(k1, to_km)
            if hi > lo:
                e = geo.EDGES.get(eid)
                h += (hi - lo) / (e.speed_kmh if e and e.speed_kmh else 40.0)
        if h == 0.0 and route.km:
            h = route.hours * (to_km - from_km) / route.km
        return h

    # ─── the score ────────────────────────────────────────────────────

    def parking_of(self, p: Place) -> str:
        """The parking level after what drivers said ('drivers_yes' / 'drivers_no' win)."""
        rt = self.ratings.get(p.id)
        if rt and (rt.parking_yes or rt.parking_no):
            return "drivers_yes" if rt.parking_yes >= rt.parking_no else "drivers_no"
        return p.parking

    def diet_of(self, p: Place) -> str:
        rt = self.ratings.get(p.id)
        if rt and rt.veg_only and p.diet != "nonveg":
            return "veg_only"
        return p.diet

    def score(self, st: Stop, diet_pref: str = "any", arrive: datetime | None = None) -> tuple[int, list[str], bool | None]:
        """(score 0-100, the reasons in plain English, open at arrival or None if not known)."""
        p = st.place
        s = 50.0
        why: list[str] = []
        park = self.parking_of(p)
        bonus = {"drivers_yes": 22, "mapped": 20, "near": 15, "fuel": 8, "likely": 6, "drivers_no": -30}.get(park, 0)
        if not park and p.kind not in ("dhaba", "services", "tea"):
            bonus = -10
        s += bonus
        why.append({
            "drivers_yes": "drivers say trucks can park",
            "mapped": "truck parking on the map",
            "near": "truck parking next door",
            "fuel": "next to a fuel pump",
            "likely": "highway dhaba, usually room for trucks",
            "drivers_no": "drivers say no truck parking",
        }.get(park, "truck parking not known"))
        rt = self.ratings.get(p.id)
        price = rt.price if rt else None
        if price is not None:
            s += 15 if price <= 120 else 6 if price <= 200 else -10
            why.append(f"meal about Rs {price} (drivers)")
        else:
            s += {"cheap": 10, "mid": 0, "costly": -15}.get(p.price, 0)
            why.append({"cheap": "cheap kind of place", "mid": "price not known", "costly": "chain, costs more"}.get(p.price, "price not known"))
        if rt and rt.n:
            s += (rt.shrunk - Ratings.PRIOR) * 16
            why.append(f"drivers give it {rt.avg:.1f} of 5 ({rt.n})")
        diet = self.diet_of(p)
        if diet_pref == "veg":
            s += {"veg_only": 12, "veg": 2, "nonveg": -25}.get(diet, -3)
            if diet == "veg_only":
                why.append("pure veg")
            elif diet == "nonveg":
                why.append("mostly non-veg")
        elif diet_pref == "nonveg":
            s += {"nonveg": 6, "veg_only": -20}.get(diet, 0)
            if diet == "nonveg":
                why.append("non-veg")
            elif diet == "veg_only":
                why.append("pure veg only")
        s += {"dhaba": 8, "services": 6, "tea": 0, "food_court": 0, "restaurant": 0, "fast_food": -2, "cafe": -6}.get(p.kind, 0)
        if st.off_km > 0.08:
            s -= 40 * (st.off_km - 0.08)
            why.append(f"{round(st.off_km * 1000, -1):.0f} m off the road")
        if st.across:
            s -= 8
            why.append("across the divided road (U-turn)")
        is_open = open_at(p.hours, arrive) if arrive is not None else None
        if is_open is True:
            s += 4
            if p.hours.strip() == "24/7" and (arrive.hour >= 22 or arrive.hour < 6):
                s += 4
                why.append("open all night")
        elif is_open is False:
            s -= 60
            why.append("closed then")
        return max(0, min(100, round(s))), why, is_open

    # ─── what the pages and the voice get ─────────────────────────────

    def pref(self, truck_id: str) -> str:
        return self.prefs.get(truck_id, "any")

    def stop_view(self, st: Stop, from_km: float, route, now: datetime, diet_pref: str) -> dict:
        ahead = st.km - from_km
        arrive = now + timedelta(hours=self.hours_to(route, from_km, st.km))
        sc, why, is_open = self.score(st, diet_pref, arrive)
        p = st.place
        rt = self.ratings.get(p.id)
        return {
            "id": p.id,
            "name": p.name,
            "names": p.names,
            "kind": p.kind,
            "lat": round(p.lat, 6),
            "lng": round(p.lng, 6),
            "km": round(ahead, 1),
            "minutes": round((arrive - now).total_seconds() / 60),
            "eta": arrive.strftime("%H:%M"),
            "score": sc,
            "good": sc >= self.GOOD,
            "why": why,
            "price": p.price,
            "price_inr": rt.price if rt else None,
            "stars": round(rt.avg, 1) if rt and rt.n else None,
            "ratings": rt.n if rt else 0,
            "parking": self.parking_of(p),
            "diet": self.diet_of(p),
            "open": is_open,
            "hours": p.hours,
            "side": st.side,
            "across": st.across,
            "off_m": round(st.off_km * 1000),
            "source": p.source,
        }

    def plan(self, route, from_km: float = 0.0, truck_id: str | None = None, at: str | None = None, limit: int = 12,
             diet: str | None = None, keep: dict | None = None) -> dict:
        """The food stops ahead on a route, best first within each stretch, and the pick for the
        next meal. ``at`` pins the time of day (see now_ist); ``diet`` overrides the truck's
        preference for one question."""
        now = self.now_ist(at)
        diet = diet if diet in DIETS else (self.pref(truck_id) if truck_id else "any")
        out = {"meal": None, "stops": [], "diet": diet, "now": now.strftime("%H:%M"), "state": self.file_state, "count": 0}
        if route is None:
            return out
        stops = [s for s in self.stops_on_route(route) if s.km > from_km + 0.1]
        views = [self.stop_view(s, from_km, route, now, diet) for s in stops]
        out["count"] = sum(1 for v in views if v["good"])
        held = next((v for v in views if keep and v["id"] == keep.get("id")), None)
        if held is not None:
            out["meal"] = {"meal": keep.get("meal", "break"), **held}  # announced already: keep it until it is passed
        else:
            out["meal"] = self._pick([v for v in views if v["km"] >= self.MIN_AHEAD_KM or from_km == 0], now, route, from_km)
        # The list: good places first, but never hundreds; nearest first among them.
        good = [v for v in views if v["good"]]
        rest = sorted((v for v in views if not v["good"]), key=lambda v: -v["score"])
        listed = good if len(good) >= limit else good + rest[: limit - len(good)]
        listed = sorted(sorted(listed, key=lambda v: -v["score"])[:limit], key=lambda v: v["km"])
        out["stops"] = listed
        return out

    def _pick(self, views: list[dict], now: datetime, route, from_km: float) -> dict | None:
        """The suggestion for the next meal the trip runs through (or a tea break)."""
        if not views:
            return None
        trip_h = self.hours_to(route, from_km, route.km)
        end = now + timedelta(hours=trip_h)
        for meal, w0, w1 in _windows(now, end):
            # A place reached inside the window first; one reached a little before it only if
            # there is none (lunch at 12:15 is fine, lunch ten minutes after setting off is not).
            for lo in (w0, w0 - timedelta(minutes=self.EARLY_MIN)):
                good = [v for v in views if lo <= now + timedelta(minutes=v["minutes"]) <= w1 and v["open"] is not False and v["score"] >= 45]
                if good:
                    return {"meal": meal, **max(good, key=lambda v: (v["score"], -v["km"]))}
        if trip_h >= self.BREAK_AFTER_H + 0.5:
            lo, hi = (self.BREAK_AFTER_H - 0.75) * 60, (self.BREAK_AFTER_H + 0.75) * 60
            cands = [v for v in views if lo <= v["minutes"] <= hi and v["score"] >= 45 and v["open"] is not False]
            if cands:
                return {"meal": "break", **max(cands, key=lambda v: (v["score"], -v["km"]))}
        return None

    def next_pick(self, lt) -> dict | None:
        """The meal pick for a truck on its trip, recomputed at most every 20 s (polls ask often)."""
        if lt.route is None:
            return None
        hit = self._picks.get(lt.truck.id)
        now = self.clock()
        if hit and hit[1] is lt.route and now - hit[0] < 20 and abs(hit[2] - lt.km) < 1.0 and hit[4] == self.gen:
            return hit[3]
        keep = hit[3] if hit and hit[1] is lt.route and hit[3] and f"food:{hit[3]['meal']}:{hit[3]['id']}" in lt.alerted else None
        pick = self.plan(lt.route, lt.km, lt.truck.id, limit=0, keep=keep)["meal"] if self.places else None
        self._picks[lt.truck.id] = (now, lt.route, lt.km, pick, self.gen)
        return pick

    def option_summary(self, route, truck_id: str) -> dict:
        """For a route choice: how many good stops, and the meal pick (from the start)."""
        if not self.places:
            return {"good": 0, "meal": None, "best": None}
        pl = self.plan(route, 0.0, truck_id, limit=3)
        best = max(pl["stops"], key=lambda v: v["score"]) if pl["stops"] else None
        slim = lambda v: v and {k: v[k] for k in ("id", "name", "km", "eta", "score", "price", "price_inr", "stars", "parking", "diet", "side", "meal") if k in v}  # noqa: E731
        return {"good": pl["count"], "meal": slim(pl["meal"]), "best": slim(best) if best and best["good"] else None}

    # ─── alerts while driving ─────────────────────────────────────────

    def alerts_for(self, lt) -> list[tuple[str, str, str]]:
        """(alert key, place id, text) the store should raise now: the meal suggestion when the
        place is ALERT_KM or ALERT_MIN ahead, and a reminder when it is close."""
        pick = self.next_pick(lt)
        if not pick:
            return []
        out = []
        key = f"food:{pick['meal']}:{pick['id']}"
        if (pick["km"] <= self.ALERT_KM or pick["minutes"] <= self.ALERT_MIN) and key not in lt.alerted:
            out.append((key, pick["id"], f"{pick['meal']} stop in {pick['km']:.0f} km: {pick['name']}"))
        near = f"foodnear:{pick['id']}"
        if pick["km"] <= self.NEAR_ALERT_KM and near not in lt.alerted:
            out.append((near, pick["id"], f"{pick['name']} in {pick['km']:.1f} km on the {pick['side']}"))
        return out

    # ─── stops the trucks actually made ───────────────────────────────

    def nearest(self, lat: float, lng: float, within_km: float) -> Place | None:
        best = None
        for c in _cells_around(lat, lng, max(1, math.ceil(within_km))):
            for p in self.grid.get(c, ()):
                d = geo.haversine_km((lat, lng), (p.lat, p.lng))
                if d <= within_km and (best is None or d < best[0]):
                    best = (d, p)
        return best[1] if best else None

    def observe(self, lt, stopped: bool, sim_factor: float = 1.0) -> Place | None:
        """Called on every tick and GPS fix. Returns the place when a stop there just ended
        (long enough to be a meal or tea), so the co-pilot can ask how it was."""
        tid = lt.truck.id
        now = self.clock()
        lat, lng = lt.position()
        here = self._here.get(tid)
        if stopped:
            p = self.nearest(lat, lng, self.STOP_KM * (3 if geo.DATASET == "demo" else 1))
            if here is not None and (p is None or p.id != here["place"]):
                return self._close(lt, here, now, sim_factor)
            if p is not None and here is None:
                self._here[tid] = {"place": p.id, "since": now, "last": now}
            elif here is not None:
                here["last"] = now
            return None
        if here is not None:
            return self._close(lt, here, now, sim_factor)
        return None

    def _close(self, lt, here: dict, now: float, sim_factor: float) -> Place | None:
        tid = lt.truck.id
        self._here.pop(tid, None)
        secs = now - here["since"]
        if secs < self.MIN_STOP_S / max(1.0, sim_factor):
            return None
        p = self.places.get(here["place"])
        if p is None:
            return None
        minutes = round(secs * max(1.0, sim_factor) / 60.0, 1)
        self.db.execute(
            "INSERT INTO food_visits (place_id, truck_id, trip_id, arrived, left_at, minutes, rated) VALUES (?,?,?,?,?,?,0)",
            (p.id, tid, lt.trip_id, here["since"], now, minutes),
        )
        self.db.commit()
        self.store.log(tid, "food_stop", {"place": p.id, "name": p.name, "minutes": minutes})
        return p

    def visits(self, truck_id: str | None = None, limit: int = 30) -> list[dict]:
        if truck_id:
            rows = self.db.execute("SELECT * FROM food_visits WHERE truck_id=? ORDER BY arrived DESC LIMIT ?", (truck_id, limit)).fetchall()
        else:
            rows = self.db.execute("SELECT * FROM food_visits ORDER BY arrived DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            p = self.places.get(r["place_id"])
            out.append({"place_id": r["place_id"], "name": p.name if p else r["place_id"], "truck_id": r["truck_id"], "trip_id": r["trip_id"],
                        "arrived": r["arrived"], "minutes": r["minutes"], "rated": bool(r["rated"]),
                        "lat": p.lat if p else None, "lng": p.lng if p else None})
        return out

    def last_visit(self, truck_id: str, within_s: float = 3 * 3600) -> Place | None:
        r = self.db.execute("SELECT place_id, left_at FROM food_visits WHERE truck_id=? ORDER BY left_at DESC LIMIT 1", (truck_id,)).fetchone()
        if r and self.clock() - (r["left_at"] or 0) <= within_s:
            return self.places.get(r["place_id"])
        return None

    # ─── what drivers tell us ─────────────────────────────────────────

    @classmethod
    def valid_price(cls, v) -> int | None:
        try:
            v = int(round(float(v)))
        except (TypeError, ValueError):
            return None
        return v if cls.PRICE_RANGE[0] <= v <= cls.PRICE_RANGE[1] else None

    def rate(self, place_id: str, truck_id: str | None, stars: int | None = None, price_inr: int | None = None,
             parking: bool | None = None, veg_only: bool | None = None, text: str = "", client_ref: str | None = None) -> dict:
        """One driver's word on a place. Idempotent on ``client_ref`` (a retried turn or tap)."""
        with self.store.lock, self.lock:
            p = self.places.get(place_id)
            if p is None:
                return {"ok": False, "reason": "unknown_place"}
            if stars is not None:
                try:
                    stars = int(round(float(stars)))
                except (TypeError, ValueError):
                    stars = None
                if stars is not None and not 1 <= stars <= 5:
                    return {"ok": False, "reason": "bad_stars"}
            price = self.valid_price(price_inr) if price_inr is not None else None
            if price_inr is not None and price is None:
                return {"ok": False, "reason": "bad_price", "range": self.PRICE_RANGE}
            if stars is None and price is None and parking is None and not veg_only:
                return {"ok": False, "reason": "empty"}
            if client_ref:
                dup = self.db.execute("SELECT id FROM food_ratings WHERE client_ref=?", (client_ref,)).fetchone()
                if dup:
                    return {"ok": True, "duplicate": True, "place": self.place_dict(p)}
            now = self.clock()
            park = None if parking is None else (1 if parking else 0)
            self.db.execute(
                "INSERT INTO food_ratings (place_id, truck_id, stars, price_inr, parking, veg_only, text, ts, client_ref) VALUES (?,?,?,?,?,?,?,?,?)",
                (place_id, truck_id, stars, price, park, 1 if veg_only else 0, (text or "")[:200], now, client_ref),
            )
            if truck_id:
                self.db.execute("UPDATE food_visits SET rated=1 WHERE truck_id=? AND place_id=?", (truck_id, place_id))
            self.db.commit()
            self._apply_rating(place_id, truck_id, stars, price, park, 1 if veg_only else 0, now)
            self.gen += 1
            self.store.log(truck_id, "food_rating", {"place": place_id, "name": p.name, "stars": stars, "price_inr": price, "parking": parking})
            return {"ok": True, "place": self.place_dict(p)}

    def add_place(self, truck_id: str | None, lat: float, lng: float, name: str = "", kind: str = "dhaba",
                  diet: str = "", client_ref: str | None = None) -> tuple[Place, bool]:
        """A place a driver found that the map does not have. Within 80 m of a known place with
        the same kind, that place is returned instead (no duplicate pins)."""
        with self.store.lock, self.lock:
            if client_ref:
                r = self.db.execute("SELECT id FROM food_places WHERE client_ref=?", (client_ref,)).fetchone()
                if r and r["id"] in self.places:
                    return self.places[r["id"]], False
            near = self.nearest(lat, lng, 0.08)
            if near is not None and (not name or near.name.lower() == name.strip().lower() or near.source == "driver"):
                return near, False
            kind = kind if kind in KINDS else "dhaba"
            name = (name or "").strip()[:80] or "Dhaba (added by a driver)"
            p = Place(f"drv:{uuid.uuid4().hex[:8]}", name, lat, lng, kind, diet if diet in ("veg_only", "veg", "nonveg") else "",
                      "cheap" if kind in ("dhaba", "tea") else "mid", "", "", "", "", {}, "driver", truck_id, self.clock())
            self.db.execute(
                "INSERT INTO food_places (id, name, lat, lng, kind, diet, note, added_by, added_at, client_ref) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (p.id, p.name, p.lat, p.lng, p.kind, p.diet, "", truck_id, p.added_at, client_ref),
            )
            self.db.commit()
            self._index(p)
            self.gen += 1
            self.store.log(truck_id, "food_place_added", {"place": p.id, "name": p.name})
            return p, True

    def set_pref(self, truck_id: str, diet: str) -> str:
        diet = diet if diet in DIETS else "any"
        with self.lock:
            self.prefs[truck_id] = diet
            self.db.execute(
                "INSERT INTO food_prefs (truck_id, diet, updated) VALUES (?,?,?) ON CONFLICT (truck_id) DO UPDATE SET diet=excluded.diet, updated=excluded.updated",
                (truck_id, diet, self.clock()),
            )
            self.db.commit()
            self.gen += 1
        return diet

    def reset(self) -> None:
        """Demo reset: drivers' ratings, stops and added places go, like their hazard reports."""
        with self.lock:
            for t in ("food_ratings", "food_visits", "food_places"):
                self.db.execute(f"DELETE FROM {t}")
            self.db.commit()
            for pid in [k for k, p in self.places.items() if p.source == "driver"]:
                p = self.places.pop(pid)
                cell = self.grid.get(_cell(p.lat, p.lng), [])
                if p in cell:
                    cell.remove(p)
            self.ratings.clear()
            self.geo_gen += 1
            self._here.clear()
            self._picks.clear()
            self.gen += 1

    # ─── views ────────────────────────────────────────────────────────

    def place_dict(self, p: Place) -> dict:
        rt = self.ratings.get(p.id)
        return {
            "id": p.id, "name": p.name, "names": p.names, "kind": p.kind, "lat": p.lat, "lng": p.lng, "price": p.price,
            "price_inr": rt.price if rt else None, "stars": round(rt.avg, 1) if rt and rt.n else None, "ratings": rt.n if rt else 0,
            "parking": self.parking_of(p), "diet": self.diet_of(p), "hours": p.hours, "source": p.source,
            "added_by": p.added_by, "trucks": sorted(rt.trucks) if rt else [],
        }

    def rated_places(self, limit: int = 20) -> list[dict]:
        ids = sorted(self.ratings, key=lambda k: -self.ratings[k].last)[:limit]
        return [self.place_dict(self.places[k]) for k in ids if k in self.places]

    def status(self) -> dict:
        kinds: dict[str, int] = {}
        for p in self.places.values():
            kinds[p.kind] = kinds.get(p.kind, 0) + 1
        return {
            "data": self.file_state,
            "places": len(self.places),
            "by_kind": kinds,
            "driver_added": sum(1 for p in self.places.values() if p.source == "driver"),
            "rated_places": len(self.ratings),
            "ratings": sum(r.n for r in self.ratings.values()),
            "fetched": self.meta.get("fetched"),
            "regions": self.meta.get("regions"),
            "attribution": ATTRIBUTION,
        }


def _windows(start: datetime, end: datetime) -> list[tuple[str, datetime, datetime]]:
    """Meal windows that overlap [start, end], in order (today's and the next days')."""
    out = []
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= end:
        for meal, a, b in MEALS:
            w0, w1 = day + timedelta(minutes=a), day + timedelta(minutes=b)
            if w1 >= start and w0 <= end:
                out.append((meal, w0, w1))
        day += timedelta(days=1)
    return out


def _side(a: tuple[float, float], b: tuple[float, float], p: tuple[float, float]) -> str:
    """Which side of the direction of travel a→b the point p is on."""
    kx = 111.32 * math.cos(math.radians(a[0]))
    ax, ay = (b[1] - a[1]) * kx, (b[0] - a[0]) * 110.57
    px, py = (p[1] - a[1]) * kx, (p[0] - a[0]) * 110.57
    return "left" if ax * py - ay * px > 0 else "right"
