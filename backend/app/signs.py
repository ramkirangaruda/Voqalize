"""Street-level sign check: traffic signs seen in Mapillary's street photos along a route.

Mapillary (free, CC BY-SA) runs image recognition over millions of street photos and
publishes where it found each traffic sign and of what type. For every route a truck may
drive, this module fetches the truck-relevant signs along it (height limits, weight and
axle limits, no-trucks signs), compares them with what we already know (OpenStreetMap and
driver reports), and keeps the ones nothing explains as **unverified** warnings.

An unverified sign never changes a route and never stops a truck. It is shown and spoken
as unverified, with a link to the photo, and a driver or the fleet desk can confirm it
(it then becomes a normal restriction, so routing respects it) or dismiss it.

Honest limits, which the pages and the co-pilot say out loud:

- Mapillary's sign types do not include the number on the sign. "Height limit" is known,
  "4.2 m" is not; whoever confirms the sign supplies the value.
- Coverage depends on volunteers having driven the road with a camera; many Indian roads
  have no photos, or photos years old.
- Image recognition can be wrong, and a sign on the other carriageway can sit within a few
  metres of the route. Hence "unverified".

Free-host manners: nothing here runs inside a page request except reading the cache. A
background thread fetches map tiles (zoom 14, about 2 km across) along routes, at most
``MIN_GAP_S`` apart, within a daily budget, backs off on errors, and remembers every tile
for ``TILE_TTL_DAYS`` in the database. With no token (``MAPILLARY_TOKEN``) it does nothing
and the app behaves exactly as before.
"""

from __future__ import annotations

import math
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from loguru import logger

from . import geo, mvt

TILE_Z = 14
TILE_URL = "https://tiles.mapillary.com/maps/vtp/mly_map_feature_traffic_sign/2/{z}/{x}/{y}"
GRAPH_URL = "https://graph.mapillary.com"
VIEWER_URL = "https://www.mapillary.com/app/?pKey={image}&focus=photo"
ATTRIBUTION = "Street photo: Mapillary contributors, CC BY-SA 4.0"

# ─── which signs matter to a truck ───────────────────────────────────────────

# Mapillary's sign classes, e.g. "regulatory--height-limit--g1" (type--name--variant). Order
# matters: the first pattern that matches decides.
_CLASSES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^(?!.*end-of).*(axle-limit|weight-limit-per-(tandem-)?axle)"), "axle_limit"),
    (re.compile(r"^(?!.*end-of)(regulatory|complementary|information)--height-limit--"), "low_clearance"),
    (re.compile(r"^warning--height-restriction--"), "low_clearance"),
    (re.compile(r"^information--weight-and-height-limit--"), "low_clearance"),
    (re.compile(r"^(?!.*end-of)(regulatory|complementary|information|warning)--weight-limit(-with-trucks)?--"), "weight_limit"),
    (re.compile(r"^regulatory--(no-heavy-goods-vehicles|no-through-trucks|no-goods-vehicle-trailers)"), "no_entry"),
]

# The restriction kinds that explain a sign of each kind (a weight sign next to a mapped axle
# limit is the same thing on the road, as far as a driver is concerned).
FAMILY = {
    "low_clearance": {"low_clearance"},
    "weight_limit": {"weight_limit", "axle_limit"},
    "axle_limit": {"axle_limit", "weight_limit"},
    "no_entry": {"no_entry", "timed_ban", "road_closed"},
}

# What a sign's value would be in, and what range a heard or typed value must fall in.
VALUE_RANGE = {"low_clearance": (1.5, 10.0), "weight_limit": (1.0, 80.0), "axle_limit": (1.0, 30.0)}


def classify(value: str) -> str | None:
    """The restriction kind a Mapillary sign class stands for, or None if a truck need not care."""
    for pat, kind in _CLASSES:
        if pat.search(value or ""):
            return kind
    return None


def is_warning(value: str) -> bool:
    """Warning signs stand well before the thing they warn of; regulatory ones at it."""
    return (value or "").startswith("warning--")


# ─── records ─────────────────────────────────────────────────────────────────


@dataclass
class Sign:
    id: str  # Mapillary map feature id
    value: str  # Mapillary sign class
    kind: str  # restriction kind (see classify)
    lat: float
    lng: float
    first_seen: float = 0.0  # unix seconds, first and last photo it was found in
    last_seen: float = 0.0
    status: str = "unverified"  # unverified | confirmed | dismissed
    facing: float | None = None  # compass direction the sign faces (from the feature detail)
    image_id: str | None = None  # one photo that shows it
    detail_at: float = 0.0  # when the detail was fetched; 0 = not yet
    decided_by: str | None = None
    decided_at: float = 0.0
    restriction_id: str | None = None  # the restriction a confirmation created or joined
    note: str = ""
    tile: str = ""

    COLUMNS = ("id", "value", "kind", "lat", "lng", "first_seen", "last_seen", "status", "facing", "image_id",
               "detail_at", "decided_by", "decided_at", "restriction_id", "note", "tile")

    def row(self) -> tuple:
        return tuple(getattr(self, c) for c in self.COLUMNS)

    def as_dict(self, km: float | None = None) -> dict:
        d = {
            "id": self.id,
            "kind": self.kind,
            "sign": self.value,
            "lat": round(self.lat, 6),
            "lng": round(self.lng, 6),
            "status": self.status,
            "warning_sign": is_warning(self.value),
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "photo": VIEWER_URL.format(image=self.image_id) if self.image_id else None,
            "has_photo": bool(self.image_id),
            "decided_by": self.decided_by,
            "decided_at": self.decided_at,
            "restriction_id": self.restriction_id,
            "note": self.note,
            "source": "mapillary",
        }
        if km is not None:
            d["km"] = round(km, 2)
        return d


@dataclass
class _RouteWant:
    route: geo.Route
    tiles: list[str]
    box: tuple[float, float, float, float]
    since: float = field(default_factory=time.time)


# ─── network ─────────────────────────────────────────────────────────────────


class HttpFetcher:
    """The real network. Swapped for a fake in tests and for the offline sample."""

    def __init__(self, token: str, timeout: float = 15.0) -> None:
        import httpx

        self.token = token
        self.client = httpx.Client(timeout=timeout, headers={"User-Agent": "HighwaySaathi/0.6 (+sign check)"})

    def tile(self, z: int, x: int, y: int) -> tuple[int, bytes]:
        r = self.client.get(TILE_URL.format(z=z, x=x, y=y), params={"access_token": self.token})
        return r.status_code, r.content

    def entity(self, eid: str, fields: str) -> tuple[int, dict]:
        r = self.client.get(f"{GRAPH_URL}/{eid}", params={"fields": fields}, headers={"Authorization": f"OAuth {self.token}"})
        try:
            body = r.json()
        except ValueError:
            body = {}
        return r.status_code, body


def _token() -> str:
    return (os.environ.get("MAPILLARY_TOKEN") or os.environ.get("MAPILLARY_ACCESS_TOKEN") or "").strip()


# ─── the check ───────────────────────────────────────────────────────────────


class SignCheck:
    ON_ROUTE_KM = 0.035  # a sign this close to the route line counts as on it
    FACING_TOL = 75.0  # degrees: a sign facing further away than this from oncoming traffic is for the other way
    MATCH_KM = 0.3  # a known restriction this close explains a regulatory sign
    MATCH_WARNING_KM = 0.8  # warning signs stand up to a few hundred metres before the thing
    TWIN_KM = 0.08  # two same-kind signs this close along a route are one place (sign + plate)
    CORRIDOR_KM = 0.06  # how far either side of the route to look for tiles
    TILE_TTL_DAYS = 30
    MIN_GAP_S = 0.5  # at most two requests a second to Mapillary
    TILES_PER_DAY = 3000  # Mapillary allows 50,000 tile requests a day per app
    DETAILS_PER_DAY = 2000
    BACKOFF_S = 600  # after a 429 or a server error, wait ten minutes
    SCAN_S = 5.0  # how often the worker looks for new routes

    def __init__(self, store, token: str | None = None, fetcher=None, clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self.db = store.db
        self.token = _token() if token is None else token
        self.disabled_by_env = os.environ.get("SIGN_CHECK", "1") == "0"
        self.fetcher = fetcher if fetcher is not None else (HttpFetcher(self.token) if self.token else None)
        self.clock = clock
        self.lock = threading.RLock()
        self.signs: dict[str, Sign] = {}
        self.tiles: dict[str, float] = {}  # "x/y" -> fetched_at
        self.tile_stats: dict[str, tuple[int, int]] = {}  # "x/y" -> (all sign features, relevant)
        self.gen = 0  # bumped whenever a sign is added or decided
        self._wants: dict[int, _RouteWant] = {}
        self._queue: list[str] = []  # tiles to fetch, in the order routes asked for them
        self._on_route: dict[int, tuple[geo.Route, int, list[tuple[Sign, float]]]] = {}
        self._unverified: dict[int, tuple[geo.Route, tuple, list[tuple[Sign, float]]]] = {}
        self._last_call = 0.0
        self._gap_lock = threading.Lock()
        self._paused_until = 0.0
        self._day = ""
        self._used = {"tiles": 0, "details": 0}
        self._last_scan = 0.0
        self.last_error: str | None = None
        self._photo_cache: dict[str, tuple[str, float]] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._load()

    # ─── state ────────────────────────────────────────────────────────

    @property
    def enabled(self) -> bool:
        return bool(self.fetcher) and not self.disabled_by_env

    def _load(self) -> None:
        for r in self.db.execute("SELECT * FROM sign_candidates").fetchall():
            s = Sign(**{c: r[c] for c in Sign.COLUMNS})
            self.signs[s.id] = s
        for r in self.db.execute("SELECT * FROM sign_tiles").fetchall():
            if r["status"] == "ok":
                self.tiles[r["tile"]] = r["fetched_at"]
                self.tile_stats[r["tile"]] = (r["features"] or 0, r["relevant"] or 0)

    def _save(self, s: Sign) -> None:
        cols = Sign.COLUMNS
        sets = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "id")
        self.db.execute(
            f"INSERT INTO sign_candidates ({', '.join(cols)}) VALUES ({','.join('?' * len(cols))}) ON CONFLICT (id) DO UPDATE SET {sets}",
            s.row(),
        )
        self.db.commit()

    # ─── which tiles a route needs ────────────────────────────────────

    @classmethod
    def route_tiles(cls, route: geo.Route) -> list[str]:
        """Zoom-14 tiles that the route's corridor touches, in driving order."""
        out: list[str] = []
        seen: set[str] = set()
        pts = route.points
        if not pts:
            return out
        dlat = cls.CORRIDOR_KM / 110.57
        step = 0.2  # km between samples; a tile is about 2 km across
        samples: list[tuple[float, float]] = [pts[0]]
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            seg = geo.haversine_km(a, b)
            n = int(seg // step)
            for k in range(1, n + 1):
                f = k * step / seg
                samples.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
            samples.append(b)
        for lat, lng in samples:
            dlng = cls.CORRIDOR_KM / (111.32 * max(0.2, math.cos(math.radians(lat))))
            for la in (lat - dlat, lat + dlat):
                for ln in (lng - dlng, lng + dlng):
                    x, y = mvt.lnglat_to_tile(ln, la, TILE_Z)
                    key = f"{x}/{y}"
                    if key not in seen:
                        seen.add(key)
                        out.append(key)
        return out

    @staticmethod
    def _box(route: geo.Route, pad_km: float) -> tuple[float, float, float, float]:
        lats = [p[0] for p in route.points] or [0.0]
        lngs = [p[1] for p in route.points] or [0.0]
        dlat = pad_km / 110.57
        dlng = pad_km / (111.32 * max(0.2, math.cos(math.radians(max(abs(min(lats)), abs(max(lats)))))))
        return (min(lats) - dlat, min(lngs) - dlng, max(lats) + dlat, max(lngs) + dlng)

    def _fresh(self, tile: str) -> bool:
        t = self.tiles.get(tile)
        return t is not None and self.clock() - t < self.TILE_TTL_DAYS * 86400

    def want(self, route: geo.Route | None) -> None:
        """Ask for the signs along this route (cheap if already asked for)."""
        if route is None or not route.points:
            return
        with self.lock:
            w = self._wants.get(id(route))
            if w is not None and w.route is route:
                return
            tiles = self.route_tiles(route)
            self._wants[id(route)] = _RouteWant(route, tiles, self._box(route, 0.5))
            if self.enabled:
                for t in tiles:
                    if not self._fresh(t) and t not in self._queue:
                        self._queue.append(t)

    def scan_routes(self) -> None:
        """Pick up every route a truck is on or is offered, and forget the ones nobody has."""
        with self.store.lock:
            routes = []
            for lt in self.store.trucks.values():
                if lt.route is not None:
                    routes.append(lt.route)
                routes.extend(lt.options)
        live = {id(r) for r in routes}
        with self.lock:
            for k in [k for k in self._wants if k not in live]:
                del self._wants[k]
            for cache in (self._on_route, self._unverified):
                for k in [k for k in cache if k not in live]:
                    del cache[k]
        for r in routes:
            self.want(r)

    def route_state(self, route: geo.Route | None) -> str:
        """off | checking | paused | done, for the pages ("checking street photos…")."""
        if not self.enabled:
            return "off"
        if route is None:
            return "done"
        with self.lock:
            w = self._wants.get(id(route))
            if w is None or w.route is not route:
                return "checking"
            if all(self._fresh(t) for t in w.tiles):
                pending = [s for s, _ in self._on_route_raw(route) if s.detail_at == 0]
                return "checking" if pending and not self._blocked() else "done"
            return "paused" if self._blocked() else "checking"

    # ─── the worker ───────────────────────────────────────────────────

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            if not self.enabled:
                logger.info("sign check: off ({})", "SIGN_CHECK=0" if self.disabled_by_env else "no MAPILLARY_TOKEN")
            return
        self._thread = threading.Thread(target=self._loop, name="sign-check", daemon=True)
        self._thread.start()
        logger.info("sign check: on (Mapillary), {} tiles and {} signs cached", len(self.tiles), len(self.signs))

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                busy = self.step()
            except Exception as exc:  # never let the worker die
                logger.exception("sign check: step failed")
                self.last_error = f"{type(exc).__name__}: {exc}"
                busy = False
            self._stop.wait(0.05 if busy else 1.0)

    def _blocked(self) -> bool:
        self._roll_day()
        return self.clock() < self._paused_until

    def _roll_day(self) -> None:
        day = time.strftime("%Y-%m-%d", time.gmtime(self.clock()))
        if day != self._day:
            self._day = day
            self._used = {"tiles": 0, "details": 0}

    def _gap(self) -> None:
        """Space requests out (the worker and photo lookups from pages share one pace)."""
        with self._gap_lock:
            wait = self._last_call + self.MIN_GAP_S - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()

    def _trouble(self, what: str, status: int) -> None:
        self.last_error = f"{what}: HTTP {status}"
        if status in (401, 403):
            self._paused_until = self.clock() + 3600  # a bad token will not fix itself in a minute
            logger.warning("sign check: Mapillary refused the token (HTTP {}); is MAPILLARY_TOKEN right?", status)
        else:
            self._paused_until = self.clock() + self.BACKOFF_S
            logger.warning("sign check: {} failed with HTTP {}, pausing {} s", what, status, self.BACKOFF_S)

    def step(self) -> bool:
        """Do at most one request to Mapillary. True if one was made."""
        if not self.enabled:
            return False
        now = self.clock()
        if now - self._last_scan >= self.SCAN_S:
            self._last_scan = now
            self.scan_routes()
        if self._blocked():
            return False
        with self.lock:
            tile = None
            while self._queue:
                t = self._queue.pop(0)
                if not self._fresh(t):
                    tile = t
                    break
        if tile is not None:
            if self._used["tiles"] >= self.TILES_PER_DAY:
                with self.lock:
                    self._queue.insert(0, tile)
                self._paused_until = now + 3600
                self.last_error = "daily tile budget used"
                return False
            self._fetch_tile(tile)
            return True
        s = self._next_detail()
        if s is not None:
            if self._used["details"] >= self.DETAILS_PER_DAY:
                self._paused_until = now + 3600
                self.last_error = "daily detail budget used"
                return False
            self._fetch_detail(s)
            return True
        return False

    def _fetch_tile(self, tile: str) -> None:
        x, y = (int(v) for v in tile.split("/"))
        self._gap()
        self._used["tiles"] += 1
        try:
            status, data = self.fetcher.tile(TILE_Z, x, y)
        except Exception as exc:
            self.last_error = f"tile {tile}: {type(exc).__name__}"
            self._paused_until = self.clock() + 60
            with self.lock:
                self._queue.insert(0, tile)
            return
        if status == 404 or (status == 200 and not data) or status == 204:
            self.ingest_tile(tile, b"")
            return
        if status != 200:
            with self.lock:
                self._queue.insert(0, tile)
            self._trouble(f"tile {tile}", status)
            return
        try:
            self.ingest_tile(tile, data)
        except Exception as exc:
            self.last_error = f"tile {tile} unreadable: {exc}"
            logger.warning("sign check: could not read tile {}: {}", tile, exc)
            self._mark_tile(tile, 0, 0, "bad")

    def ingest_tile(self, tile: str, data: bytes) -> list[Sign]:
        """Read one traffic-sign tile and keep the signs a truck cares about."""
        x, y = (int(v) for v in tile.split("/"))
        feats = mvt.decode(data, TILE_Z, x, y).get("traffic_sign", []) if data else []
        found: list[Sign] = []
        with self.lock:
            for f in feats:
                p = f["props"]
                value = str(p.get("value") or "")
                kind = classify(value)
                if kind is None or not f["parts"]:
                    continue
                lat, lng = f["parts"][0][0]
                sid = str(p.get("id") or f["id"])
                first = float(p.get("first_seen_at") or 0) / 1000.0
                last = float(p.get("last_seen_at") or 0) / 1000.0
                s = self.signs.get(sid)
                if s is None:
                    s = Sign(sid, value, kind, lat, lng, first, last, tile=tile)
                    self.signs[sid] = s
                else:
                    s.value, s.kind, s.lat, s.lng, s.first_seen, s.last_seen = value, kind, lat, lng, first, last
                self._save(s)
                found.append(s)
            self._mark_tile(tile, len(feats), len(found), "ok")
            self.gen += 1
        return found

    def _mark_tile(self, tile: str, features: int, relevant: int, status: str) -> None:
        now = self.clock()
        if status == "ok":
            self.tiles[tile] = now
            self.tile_stats[tile] = (features, relevant)
        self.db.execute(
            "INSERT INTO sign_tiles (tile, fetched_at, features, relevant, status) VALUES (?,?,?,?,?)"
            " ON CONFLICT (tile) DO UPDATE SET fetched_at=excluded.fetched_at, features=excluded.features,"
            " relevant=excluded.relevant, status=excluded.status",
            (tile, now, features, relevant, status),
        )
        self.db.commit()

    def _next_detail(self) -> Sign | None:
        """A sign on a wanted route whose photo and facing we do not know yet."""
        with self.lock:
            for w in list(self._wants.values()):
                for s, _ in self._on_route_raw(w.route):
                    if s.detail_at == 0 and s.status == "unverified":
                        return s
        return None

    def _fetch_detail(self, s: Sign) -> None:
        self._gap()
        self._used["details"] += 1
        try:
            status, body = self.fetcher.entity(s.id, "id,aligned_direction,images")
        except Exception as exc:
            self.last_error = f"detail {s.id}: {type(exc).__name__}"
            self._paused_until = self.clock() + 60
            return
        if status == 200:
            self.apply_detail(s.id, body)
        elif status in (400, 404):
            self.apply_detail(s.id, {})  # gone from Mapillary: remember we asked
        else:
            self._trouble(f"detail {s.id}", status)

    def apply_detail(self, sid: str, body: dict) -> None:
        with self.lock:
            s = self.signs.get(sid)
            if s is None:
                return
            facing = body.get("aligned_direction")
            s.facing = float(facing) if isinstance(facing, (int, float)) else None
            imgs = (body.get("images") or {}).get("data") or []
            s.image_id = str(imgs[0]["id"]) if imgs and imgs[0].get("id") else s.image_id
            s.detail_at = self.clock()
            self._save(s)
            self.gen += 1

    # ─── signs on a route ─────────────────────────────────────────────

    @staticmethod
    def _bearing_at(route: geo.Route, km: float) -> float | None:
        a = route.position_at(max(0.0, km - 0.03))
        b = route.position_at(min(route.km, km + 0.03))
        if a == b:
            return None
        y = math.sin(math.radians(b[1] - a[1])) * math.cos(math.radians(b[0]))
        x = math.cos(math.radians(a[0])) * math.sin(math.radians(b[0])) - math.sin(math.radians(a[0])) * math.cos(math.radians(b[0])) * math.cos(math.radians(b[1] - a[1]))
        return (math.degrees(math.atan2(y, x)) + 360) % 360

    def _faces_route(self, s: Sign, route: geo.Route, km: float) -> bool:
        """A sign is read by traffic driving towards it, so it faces opposite the travel direction."""
        if s.facing is None:
            return True
        b = self._bearing_at(route, km)
        if b is None:
            return True
        diff = abs(((s.facing - (b + 180.0)) + 180.0) % 360.0 - 180.0)
        return diff <= self.FACING_TOL

    def _on_route_raw(self, route: geo.Route) -> list[tuple[Sign, float]]:
        """Every sign we hold that sits on the route line, with its km along it (cached per route)."""
        with self.lock:
            hit = self._on_route.get(id(route))
            if hit is not None and hit[0] is route and hit[1] == self.gen:
                return hit[2]
            s0, w0, n0, e0 = self._box(route, 0.1)
            out = []
            for s in self.signs.values():
                if not (s0 <= s.lat <= n0 and w0 <= s.lng <= e0):
                    continue
                k = geo.km_along(route, s.lat, s.lng, self.ON_ROUTE_KM)
                if k is not None and self._faces_route(s, route, k):
                    out.append((s, k))
            out.sort(key=lambda x: x[1])
            self._on_route[id(route)] = (route, self.gen, out)
            return out

    def explained_by(self, s: Sign, restrictions) -> object | None:
        """The known restriction that accounts for this sign, if any."""
        radius = self.MATCH_WARNING_KM if is_warning(s.value) else self.MATCH_KM
        fam = FAMILY.get(s.kind, {s.kind})
        dlat = radius / 110.57
        for r in restrictions:
            if r.kind not in fam or not r.active or abs(r.lat - s.lat) > dlat:
                continue
            if geo.haversine_km((s.lat, s.lng), (r.lat, r.lng)) <= radius:
                return r
        return None

    def _unverified_full(self, route: geo.Route) -> list[tuple[Sign, float]]:
        """Unverified, unexplained signs along the whole route, one per place, with km from its
        start. Cached until a sign or a restriction changes (polls ask for this every second)."""
        key = (self.gen, getattr(self.store, "rev", 0))
        hit = self._unverified.get(id(route))
        if hit is not None and hit[0] is route and hit[1] == key:
            return hit[2]
        raw = self._on_route_raw(route)
        restrictions = [r for r in self.store.restrictions.values() if r.active] if raw else []
        out: list[tuple[Sign, float]] = []
        for s, k in raw:
            if s.status != "unverified":
                continue
            if any(x.kind == s.kind and abs(kx - k) <= self.TWIN_KM for x, kx in out):
                continue  # the plate under a sign, or two detections of one sign
            if self.explained_by(s, restrictions) is not None:
                continue
            out.append((s, k))
        self._unverified[id(route)] = (route, key, out)
        return out

    def unverified_on_route(self, route: geo.Route | None, from_km: float = 0.0) -> list[tuple[Sign, float]]:
        """Unverified signs on the route ahead of ``from_km`` that nothing we know explains, one per
        place, nearest first, with km from ``from_km``. Call with the store's lock held."""
        if route is None or not self.signs:
            return []
        with self.lock:
            full = self._unverified_full(route)
        return [(s, k - from_km) for s, k in full if k > from_km + 0.02]

    def explained_count(self, route: geo.Route | None) -> int:
        """How many signs on the route agree with something we already know (for the fleet's view)."""
        if route is None:
            return 0
        restrictions = [r for r in self.store.restrictions.values() if r.active]
        return sum(1 for s, _ in self._on_route_raw(route) if s.status == "unverified" and self.explained_by(s, restrictions))

    # ─── decisions ────────────────────────────────────────────────────

    def _cluster(self, s: Sign) -> list[Sign]:
        """The sign and any undecided same-kind sign within TWIN_KM of it (one place on the road)."""
        return [x for x in self.signs.values() if x.id == s.id or (
            x.status == "unverified" and x.kind == s.kind and geo.haversine_km((x.lat, x.lng), (s.lat, s.lng)) <= self.TWIN_KM)]

    @staticmethod
    def valid_value(kind: str, value: float | None) -> float | None:
        if value is None:
            return None
        lo, hi = VALUE_RANGE.get(kind, (None, None))
        if lo is None:
            return None
        return value if lo <= value <= hi else None

    def confirm(self, sid: str, by: str | None, value: float | None = None) -> dict:
        """Someone says the sign is really there. It becomes a normal restriction (a driver report
        whose note says where it came from), so routing respects it from now on. Confirming a
        confirmed sign again with a value fills in the value."""
        with self.store.lock, self.lock:
            s = self.signs.get(sid)
            if s is None:
                return {"ok": False, "reason": "unknown_sign"}
            if s.status == "dismissed":
                s.status = "unverified"  # changed their mind
            val = self.valid_value(s.kind, value)
            if value is not None and val is None and s.kind in VALUE_RANGE:
                return {"ok": False, "reason": "bad_value", "range": VALUE_RANGE[s.kind]}
            if s.status == "confirmed" and s.restriction_id in self.store.restrictions:
                r = self.store.restrictions[s.restriction_id]
                if val is not None and r.value != val:
                    r.value = val
                    self.store._save_counts(r)
                    self.store.rev += 1
                    self.store.log(by, "sign_value", {"sign": sid, "restriction": r.id, "value": val})
                return {"ok": True, "sign": s.as_dict(), "restriction": r.as_dict(), "created": False}
            who = "the fleet desk" if by in (None, "fleet") else f"truck {by}"
            note = f"Sign seen in a Mapillary street photo, confirmed by {who}"
            r, created = self.store.add_restriction(
                s.kind, val, s.lat, s.lng, note, by, client_ref=f"mly:{s.id}", text=f"street-photo sign {s.value}",
            )
            now = self.clock()
            for x in self._cluster(s):
                x.status, x.decided_by, x.decided_at, x.restriction_id = "confirmed", by, now, r.id
                x.note = note
                self._save(x)
            self.gen += 1
            self.store.rev += 1
            self.store.log(by, "sign_confirm", {"sign": sid, "restriction": r.id, "kind": s.kind, "value": val})
            return {"ok": True, "sign": s.as_dict(), "restriction": r.as_dict(), "created": created}

    def dismiss(self, sid: str, by: str | None, reason: str = "") -> dict:
        """Someone says there is no such sign (or it does not apply to this road)."""
        with self.store.lock, self.lock:
            s = self.signs.get(sid)
            if s is None:
                return {"ok": False, "reason": "unknown_sign"}
            if s.status == "confirmed":
                return {"ok": False, "reason": "already_confirmed", "restriction_id": s.restriction_id}
            now = self.clock()
            for x in self._cluster(s):
                x.status, x.decided_by, x.decided_at, x.note = "dismissed", by, now, (reason or "")[:200]
                self._save(x)
            self.gen += 1
            self.store.rev += 1
            self.store.log(by, "sign_dismiss", {"sign": sid, "kind": s.kind, "reason": (reason or "")[:80]})
            return {"ok": True, "sign": s.as_dict()}

    def reopen(self, sid: str, by: str | None) -> dict:
        """Undo a dismissal (the fleet desk changed its mind)."""
        with self.store.lock, self.lock:
            s = self.signs.get(sid)
            if s is None or s.status != "dismissed":
                return {"ok": False, "reason": "not_dismissed"}
            s.status, s.decided_by, s.decided_at, s.note = "unverified", None, 0.0, ""
            self._save(s)
            self.gen += 1
            self.store.rev += 1
            return {"ok": True, "sign": s.as_dict()}

    def reset_decisions(self) -> None:
        """Demo reset: driver reports are wiped, so confirmations made from signs go with them."""
        with self.lock:
            for s in self.signs.values():
                if s.status != "unverified":
                    s.status, s.decided_by, s.decided_at, s.restriction_id, s.note = "unverified", None, 0.0, None, ""
            self.db.execute("UPDATE sign_candidates SET status='unverified', decided_by=NULL, decided_at=0, restriction_id=NULL, note=''")
            self.db.commit()
            self.gen += 1

    # ─── photos ───────────────────────────────────────────────────────

    def photo_url(self, sid: str) -> str | None:
        """A fresh thumbnail link for the sign's photo (Mapillary's links expire, so they are looked
        up when asked for and kept twenty minutes)."""
        s = self.signs.get(sid)
        if s is None or not self.enabled:
            return None
        if s.detail_at == 0 and not self._blocked():
            self._gap()
            st, body = self.fetcher.entity(s.id, "id,aligned_direction,images")
            if st == 200:
                self.apply_detail(s.id, body)
        if not s.image_id:
            return None
        hit = self._photo_cache.get(s.image_id)
        if hit and self.clock() - hit[1] < 1200:
            return hit[0]
        if self._blocked():
            return None
        self._gap()
        st, body = self.fetcher.entity(s.image_id, "thumb_1024_url")
        url = body.get("thumb_1024_url") if st == 200 else None
        if url:
            if len(self._photo_cache) > 500:
                self._photo_cache.clear()
            self._photo_cache[s.image_id] = (url, self.clock())
        return url

    # ─── what the pages get ───────────────────────────────────────────

    def pins(self, routes: list[geo.Route]) -> list[dict]:
        """Unverified signs on any of these routes, for the map. Call with the store's lock held."""
        seen: dict[str, dict] = {}
        for rt in routes:
            for s, k in self.unverified_on_route(rt):
                seen.setdefault(s.id, s.as_dict())
        return list(seen.values())

    def status(self) -> dict:
        with self.lock:
            self._roll_day()
            kinds: dict[str, dict[str, int]] = {}
            for s in self.signs.values():
                k = kinds.setdefault(s.kind, {"unverified": 0, "confirmed": 0, "dismissed": 0})
                k[s.status] = k.get(s.status, 0) + 1
            feats = sum(v[0] for v in self.tile_stats.values())
            return {
                "enabled": self.enabled,
                "why_off": None if self.enabled else ("SIGN_CHECK=0" if self.disabled_by_env else "no MAPILLARY_TOKEN set"),
                "tiles_cached": len(self.tiles),
                "tiles_queued": len(self._queue),
                "tiles_with_any_sign": sum(1 for v in self.tile_stats.values() if v[0]),
                "sign_features_seen": feats,
                "truck_signs": len(self.signs),
                "by_kind": kinds,
                "used_today": dict(self._used),
                "budget": {"tiles": self.TILES_PER_DAY, "details": self.DETAILS_PER_DAY},
                "paused_for_s": max(0, round(self._paused_until - self.clock())),
                "last_error": self.last_error,
                "attribution": ATTRIBUTION,
            }
