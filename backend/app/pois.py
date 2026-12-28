"""Places near the road: bars, liquor shops, fuel stations, dhabas, rest areas, repair shops.

Used to say what a truck stopped next to (app/stops.py) and to suggest a safe place to rest.
All of it is OpenStreetMap data (free, ODbL), fetched from the public Overpass API a small
square at a time and kept in the database, so a place is asked for once and then works offline.

Categories
----------
``alcohol``  bars, pubs, liquor and wine shops (in India often called "MRP shops" or "theka"),
             and places whose name says so ("Wine shop", "Bar & Restaurant", "TASMAC", "MSIL").
``fuel``     fuel stations.
``food``     restaurants, dhabas, cafes, fast food.
``rest``     highway rest areas, service areas, truck parking, public toilets.
``repair``   tyre and vehicle repair shops.
``toll``     toll plazas.

Honest limits, said wherever a place is shown:

- OpenStreetMap is volunteer-mapped. In India many liquor shops, bars and dhabas are not on
  the map at all, and some that are have closed. A stop next to nothing we know is shown as
  "unknown place", not as "nothing there".
- A position is where the mapper put the pin, often the shop front; a truck parks on the road
  beside it. Distances are straight-line and only good to some tens of metres.
- Being near a place is not proof of going in. Every message says so.

Free-host manners: nothing here runs inside a page request. One background thread fetches
squares (about 2 km across), around a stop first and along trucks' routes second, at most one
request every ``MIN_GAP_S`` seconds and ``DAILY_BUDGET`` a day, backs off when the server is
busy, and remembers each square for ``TILE_TTL_DAYS``. ``POIS_ONLINE=0`` (or
``PLACES_ONLINE=0``) keeps it fully offline.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

from loguru import logger

from . import geo

TILE_DEG = 0.02  # about 2.2 km north-south
TILE_TTL_DAYS = 14
MIN_GAP_S = 6.0
DAILY_BUDGET = 400
USER_AGENT = "HighwaySaathi/0.8 (truck co-pilot prototype; places near stops)"
ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

CATEGORY_LABEL = {
    "alcohol": "bar or liquor shop",
    "fuel": "fuel station",
    "food": "dhaba or restaurant",
    "rest": "rest area or truck parking",
    "repair": "repair shop",
    "toll": "toll plaza",
}

# ─── what a mapped place is ──────────────────────────────────────────────────

_AMENITY = {
    "bar": ("alcohol", "bar"),
    "pub": ("alcohol", "pub"),
    "biergarten": ("alcohol", "beer garden"),
    "nightclub": ("alcohol", "nightclub"),
    "fuel": ("fuel", "fuel station"),
    "restaurant": ("food", "restaurant"),
    "fast_food": ("food", "fast food"),
    "cafe": ("food", "cafe"),
    "food_court": ("food", "food court"),
    "toilets": ("rest", "toilets"),
}
_SHOP = {
    "alcohol": ("alcohol", "liquor shop"),
    "wine": ("alcohol", "wine shop"),
    "car_repair": ("repair", "repair shop"),
    "tyres": ("repair", "tyre shop"),
    "truck_repair": ("repair", "truck repair"),
}
_HIGHWAY = {"rest_area": ("rest", "rest area"), "services": ("rest", "service area")}

# Names that mean alcohol is sold there, whatever the tags say. Indian usage: "wine shop" and
# "English wine" are liquor shops, "theka" / ठेका is a country-liquor shop, TASMAC (Tamil Nadu),
# MSIL (Karnataka), BEVCO (Kerala) are the state liquor retailers, "bar & restaurant" is a bar.
_ALCOHOL_NAME = re.compile(
    r"\b(wines?|liquors?|beer|bar|pub|brewery|theka|tasmac|msil|bevco|toddy|arrack|daru)\b"
    r"|ठेका|शराब|दारू|मदिरा|बार\b|ಬಾರ್|ಮದ್ಯ|மதுபான|டாஸ்மாக்|பார்\b",
    re.IGNORECASE,
)
# "Bar" also means a crowbar shop, a chocolate bar or a "Bar Council"; and "wine" a juice brand.
_NOT_ALCOHOL_NAME = re.compile(r"\b(council|association|crow ?bar|tmt|chocolate|juice|sweets?)\b", re.IGNORECASE)
_DHABA_NAME = re.compile(r"\b(dhaba|dhabha|hotel|bhojanalaya|mess|canteen)\b|ढाबा|भोजनालय|ಡಾಬಾ|தாபா", re.IGNORECASE)


@dataclass(frozen=True)
class Poi:
    id: str  # "n123" / "w45" / "r6" for OpenStreetMap, "S1" for sample places
    lat: float
    lng: float
    category: str
    kind: str  # human words: "liquor shop", "fuel station", ...
    name: str = ""
    source: str = "osm"  # osm | sample
    evidence: str = ""  # why it got its category: "shop=alcohol", "name says bar", ...

    def as_dict(self, dist_m: float | None = None) -> dict:
        d = {"id": self.id, "lat": self.lat, "lng": self.lng, "category": self.category, "kind": self.kind,
             "name": self.name, "source": self.source, "evidence": self.evidence}
        if dist_m is not None:
            d["dist_m"] = round(dist_m)
        return d


def categorize(tags: dict) -> tuple[str, str, str] | None:
    """(category, kind, evidence) for an OpenStreetMap object's tags, or None if a stop next to
    it says nothing (a house, a temple, a school)."""
    name = tags.get("name:en") or tags.get("name") or ""
    hit: tuple[str, str] | None = None
    ev = ""
    if tags.get("amenity") in _AMENITY:
        hit, ev = _AMENITY[tags["amenity"]], f"amenity={tags['amenity']}"
    elif tags.get("shop") in _SHOP:
        hit, ev = _SHOP[tags["shop"]], f"shop={tags['shop']}"
    elif tags.get("highway") in _HIGHWAY:
        hit, ev = _HIGHWAY[tags["highway"]], f"highway={tags['highway']}"
    elif tags.get("amenity") == "parking" and tags.get("hgv") in ("yes", "designated"):
        hit, ev = ("rest", "truck parking"), "amenity=parking + hgv"
    elif tags.get("barrier") == "toll_booth":
        hit, ev = ("toll", "toll plaza"), "barrier=toll_booth"
    elif tags.get("shop") or tags.get("amenity"):
        hit, ev = None, ""
    # A restaurant, shop or anything else whose name says it sells alcohol is counted as one.
    names = " ".join(v for k, v in tags.items() if k == "name" or k.startswith("name:"))
    if names and _ALCOHOL_NAME.search(names) and not _NOT_ALCOHOL_NAME.search(names):
        if hit is None or hit[0] in ("food", "alcohol"):
            kind = hit[1] if hit and hit[0] == "alcohol" else ("bar and restaurant" if hit else "liquor shop or bar")
            return "alcohol", kind, ev or "name"
    if hit is None:
        return None
    if hit[0] == "food" and _DHABA_NAME.search(name):
        return "food", "dhaba", ev
    if tags.get("drink:beer") == "yes" or tags.get("drink:liquor") == "yes" or tags.get("bar") == "yes":
        if hit[0] == "food":
            return "alcohol", "restaurant with bar", ev + " + bar"
    return hit[0], hit[1], ev


def from_overpass(body: dict) -> list[Poi]:
    """Places from an Overpass ``out center tags`` answer."""
    out: list[Poi] = []
    for el in body.get("elements", []):
        tags = el.get("tags") or {}
        cat = categorize(tags)
        if cat is None:
            continue
        lat = el.get("lat", (el.get("center") or {}).get("lat"))
        lng = el.get("lon", (el.get("center") or {}).get("lon"))
        if lat is None or lng is None:
            continue
        name = tags.get("name:en") or tags.get("name") or tags.get("brand") or tags.get("operator") or ""
        out.append(Poi(f"{el['type'][0]}{el['id']}", float(lat), float(lng), cat[0], cat[1], name[:80], "osm", cat[2]))
    return out


def overpass_query(tile: str) -> str:
    s, w, n, e = tile_bbox(tile)
    bb = f"({s:.4f},{w:.4f},{n:.4f},{e:.4f})"
    return (
        "[out:json][timeout:40];("
        f'nwr["amenity"~"^(bar|pub|biergarten|nightclub|fuel|restaurant|fast_food|cafe|food_court|toilets)$"]{bb};'
        f'nwr["shop"~"^(alcohol|wine|beverages|car_repair|tyres|truck_repair)$"]{bb};'
        f'nwr["highway"~"^(rest_area|services)$"]{bb};'
        f'nwr["amenity"="parking"]["hgv"~"^(yes|designated)$"]{bb};'
        f'node["barrier"="toll_booth"]{bb};'
        ");out center tags;"
    )


# ─── squares of the map ──────────────────────────────────────────────────────


def tile_of(lat: float, lng: float) -> str:
    return f"{math.floor(lat / TILE_DEG)}:{math.floor(lng / TILE_DEG)}"


def tile_bbox(tile: str) -> tuple[float, float, float, float]:
    """(south, west, north, east)."""
    y, x = (int(v) for v in tile.split(":"))
    return (y * TILE_DEG, x * TILE_DEG, (y + 1) * TILE_DEG, (x + 1) * TILE_DEG)


def tiles_around(lat: float, lng: float, radius_m: float) -> list[str]:
    """Squares that any point within ``radius_m`` of (lat, lng) can fall in."""
    dlat = radius_m / 110_570.0
    dlng = radius_m / (111_320.0 * max(0.2, math.cos(math.radians(lat))))
    out = []
    for la in (lat - dlat, lat, lat + dlat):
        for lo in (lng - dlng, lng, lng + dlng):
            t = tile_of(la, lo)
            if t not in out:
                out.append(t)
    return out


def dist_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    return geo.haversine_km(a, b) * 1000.0


# Sample places on the hand-drawn Delhi demo roads, so the demo shows a stop next to a liquor
# shop without any download. Made up, and labelled "(sample)" everywhere they appear.
SAMPLE = [
    Poi("S1", 28.79835, 77.13850, "alcohol", "liquor shop", "Alipur Wine Shop (sample)", "sample", "sample data"),
    Poi("S2", 28.79740, 77.13700, "food", "dhaba", "Sher-e-Punjab Dhaba (sample)", "sample", "sample data"),
    Poi("S3", 28.79830, 77.10020, "fuel", "fuel station", "Highway Fuels, UER-II (sample)", "sample", "sample data"),
    Poi("S4", 28.79760, 77.10090, "rest", "truck parking", "Truck lay-by, UER-II (sample)", "sample", "sample data"),
    Poi("S5", 28.68330, 77.03050, "alcohol", "bar", "Mundka Bar & Restaurant (sample)", "sample", "sample data"),
    Poi("S6", 28.84050, 77.12550, "food", "dhaba", "Murthal-style Dhaba (sample)", "sample", "sample data"),
    Poi("S7", 28.84120, 77.12480, "fuel", "fuel station", "Kundli Fuel Point (sample)", "sample", "sample data"),
]


class PoiIndex:
    """Places in memory, in a grid, with the squares we have already looked at."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cells: dict[str, dict[str, Poi]] = {}
        self.known_tiles: dict[str, float] = {}  # tile -> when fetched (0 = sample/bundled)

    def add(self, pois: list[Poi], tile: str | None = None, fetched_at: float | None = None) -> None:
        with self._lock:
            if tile is not None:
                self._cells.setdefault(tile, {})
                self.known_tiles[tile] = fetched_at if fetched_at is not None else time.time()
            for p in pois:
                self._cells.setdefault(tile_of(p.lat, p.lng), {})[p.id] = p

    def clear_source(self, source: str) -> None:
        with self._lock:
            for cell in self._cells.values():
                for k in [k for k, p in cell.items() if p.source == source]:
                    del cell[k]

    def near(self, lat: float, lng: float, radius_m: float) -> list[tuple[Poi, float]]:
        """Places within ``radius_m``, nearest first."""
        out = []
        with self._lock:
            for t in tiles_around(lat, lng, radius_m):
                for p in self._cells.get(t, {}).values():
                    d = dist_m((lat, lng), (p.lat, p.lng))
                    if d <= radius_m:
                        out.append((p, d))
        out.sort(key=lambda x: x[1])
        return out

    def covered(self, lat: float, lng: float, radius_m: float) -> bool:
        """Have we looked at every square this circle touches?"""
        with self._lock:
            return all(t in self.known_tiles for t in tiles_around(lat, lng, radius_m))

    def count(self) -> int:
        with self._lock:
            return sum(len(c) for c in self._cells.values())


class PoiFetcher:
    """Background thread that fills the index from Overpass and the database cache.

    ``urgent(lat, lng)`` asks for the squares around a stop now; ``along(points)`` queues the
    squares along a route for later. ``on_tile`` is called (from the thread) after a square
    arrives, so open stops can be looked at again.
    """

    def __init__(self, db, index: PoiIndex, on_tile: Callable[[str], None] | None = None,
                 fetch: Callable[[str], dict] | None = None) -> None:
        self.db = db
        self.index = index
        self.on_tile = on_tile
        self._fetch = fetch or self._overpass
        online = os.environ.get("POIS_ONLINE", os.environ.get("PLACES_ONLINE", "1"))
        self.enabled = online not in ("0", "false", "no", "off")
        self._urgent: list[str] = []
        self._later: list[str] = []
        self._cv = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stop = False
        self._last_req = 0.0
        self._day = ""
        self._used_today = 0
        self._backoff_until = 0.0
        self._fails = 0
        self.stats = {"fetched": 0, "failed": 0, "from_db": 0}
        self._load_db()

    # ─── cache ────────────────────────────────────────────────────────

    def _load_db(self) -> None:
        try:
            fresh = time.time() - TILE_TTL_DAYS * 86400
            tiles = {r["tile"]: r["fetched_at"] for r in self.db.execute(
                "SELECT tile, fetched_at FROM poi_tiles WHERE status='ok' AND fetched_at >= ?", (fresh,)).fetchall()}
            rows = self.db.execute("SELECT id, lat, lng, category, kind, name, tile, evidence FROM pois").fetchall()
        except Exception as exc:  # table missing on a database that has not migrated yet
            logger.warning("places cache not readable: {}", exc)
            return
        by_tile: dict[str, list[Poi]] = {}
        for r in rows:
            if r["tile"] in tiles:
                by_tile.setdefault(r["tile"], []).append(Poi(r["id"], r["lat"], r["lng"], r["category"], r["kind"], r["name"] or "", "osm", r["evidence"] or ""))
        for t, at in tiles.items():
            self.index.add(by_tile.get(t, []), tile=t, fetched_at=at)
        self.stats["from_db"] = len(tiles)

    def _save(self, tile: str, pois: list[Poi]) -> None:
        self.db.execute("DELETE FROM pois WHERE tile = ?", (tile,))
        self.db.execute("DELETE FROM poi_tiles WHERE tile = ?", (tile,))
        self.db.insert_many("pois", ["id", "lat", "lng", "category", "kind", "name", "tile", "evidence"],
                            [(f"{tile}/{p.id}", p.lat, p.lng, p.category, p.kind, p.name, tile, p.evidence) for p in pois])
        self.db.execute("INSERT INTO poi_tiles (tile, fetched_at, count, status) VALUES (?,?,?,?)", (tile, time.time(), len(pois), "ok"))
        self.db.commit()

    # ─── queue ────────────────────────────────────────────────────────

    def urgent(self, lat: float, lng: float, radius_m: float = 150.0) -> None:
        if not self.enabled:
            return
        with self._cv:
            for t in tiles_around(lat, lng, radius_m):
                if t not in self.index.known_tiles and t not in self._urgent:
                    self._urgent.append(t)
            self._cv.notify()

    def along(self, points: list[tuple[float, float]], max_tiles: int = 120) -> None:
        """Queue the squares a route passes through (sampled every ~500 m)."""
        if not self.enabled:
            return
        seen: list[str] = []
        last = None
        for p in points:
            if last is not None and dist_m(last, p) < 500:
                continue
            last = p
            t = tile_of(*p)
            if t not in seen:
                seen.append(t)
            if len(seen) >= max_tiles:
                break
        with self._cv:
            for t in seen:
                if t not in self.index.known_tiles and t not in self._later and t not in self._urgent:
                    self._later.append(t)
            self._cv.notify()

    def pending(self) -> int:
        with self._cv:
            return len(self._urgent) + len(self._later)

    # ─── thread ───────────────────────────────────────────────────────

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="pois", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify()

    def _next(self) -> str | None:
        with self._cv:
            while not self._stop and not (self._urgent or self._later):
                self._cv.wait(30)
            if self._stop:
                return None
            return (self._urgent or self._later).pop(0)

    def _run(self) -> None:
        while True:
            tile = self._next()
            if tile is None:
                return
            if tile in self.index.known_tiles:
                continue
            self.fetch_now(tile)

    def fetch_now(self, tile: str) -> bool:
        """Fetch one square (waiting politely first). Returns True if it arrived."""
        day = time.strftime("%Y-%m-%d")
        if day != self._day:
            self._day, self._used_today = day, 0
        if self._used_today >= DAILY_BUDGET:
            logger.info("places: daily budget used; {} waits until tomorrow", tile)
            return False
        wait = max(self._last_req + MIN_GAP_S, self._backoff_until) - time.time()
        if wait > 0:
            time.sleep(min(wait, 600))
        self._last_req = time.time()
        self._used_today += 1
        try:
            body = self._fetch(tile)
            pois = from_overpass(body)
        except Exception as exc:
            self._fails += 1
            self.stats["failed"] += 1
            self._backoff_until = time.time() + min(900, 15 * 2 ** min(self._fails, 6))
            logger.warning("places: square {} failed ({}); backing off", tile, exc)
            with self._cv:
                if tile not in self._urgent:
                    self._urgent.append(tile)  # try again after the back-off
            return False
        self._fails = 0
        self.stats["fetched"] += 1
        self.index.add(pois, tile=tile)
        try:
            self._save(tile, pois)
        except Exception as exc:
            logger.warning("places: could not save square {}: {}", tile, exc)
        if self.on_tile is not None:
            try:
                self.on_tile(tile)
            except Exception:
                logger.exception("places: listener failed")
        return True

    def _overpass(self, tile: str) -> dict:
        data = urllib.parse.urlencode({"data": overpass_query(tile)}).encode()
        endpoint = ENDPOINTS[(self._fails) % len(ENDPOINTS)]
        req = urllib.request.Request(endpoint, data=data, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.load(resp)
        if body.get("remark") and "error" in str(body["remark"]).lower():
            raise ValueError(str(body["remark"])[:120])
        return body

    def status(self) -> dict:
        return {"online": self.enabled, "squares": len(self.index.known_tiles), "places": self.index.count(),
                "waiting": self.pending(), "used_today": self._used_today, "budget": DAILY_BUDGET, **self.stats}
