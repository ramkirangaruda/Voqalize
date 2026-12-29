"""The shared state behind every screen and every voice session.

One process owns it: the restriction database (persisted in SQLite), the fleet's
event log and trips, and the live simulation of each truck on its route. The
voice brain, the text-mode endpoint and the web pages all read and write here, so
a hazard one driver reports is on every other driver's map on their next poll.
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import random
import re
import threading
import time
import uuid
from dataclasses import dataclass, field

from loguru import logger

from . import db as dbmod
from . import geo, livegps, roadnet
from .chalans import ChalanLog
from .fuel import FuelBook
from .music import MusicDesk
from .food import FoodGuide
from .signs import SignCheck
from .watch import Watch
from .geo import EDGES, NODES, TRUCKS, Restriction, Route, Truck
from .places import Place

# One real second of simulation covers this many seconds of driving.
DEFAULT_SIM_FACTOR = 20.0
# Assumed diesel price for the estimate, ₹ per litre. Shown on screen as an assumption.
DIESEL_INR_PER_L = 90.0
APPROACH_KM = 3.0
# Unverified street-photo signs are announced closer in: near enough to look for the sign.
SIGN_ALERT_KM = 1.5

KIND_LABEL_EN = {
    "low_clearance": "low clearance",
    "weight_limit": "weight limit",
    "road_closed": "road closed",
    "no_entry": "no entry for trucks",
    "timed_ban": "truck ban at this hour",
    "axle_limit": "axle load limit",
    "police_check": "police checkpoint",
    "accident": "accident",
    "pothole": "potholes",
    "construction": "construction",
    "waterlogging": "waterlogging",
}


def _point_on_edge(edge_id: str, frac: float) -> tuple[float, float]:
    """A point on one of the hand-drawn demo roads (used to place the sample reports)."""
    e = geo.DEMO_EDGES[edge_id]
    pts = e.points(geo.DEMO_NODES)
    total = geo.polyline_km(pts)
    target = total * frac
    acc = 0.0
    for i in range(len(pts) - 1):
        seg = geo.haversine_km(pts[i], pts[i + 1])
        if acc + seg >= target:
            f = (target - acc) / seg if seg else 0
            a, b = pts[i], pts[i + 1]
            return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        acc += seg
    return pts[-1]


# Hand-entered sample restrictions. Illustrative only: not verified on the ground.
SEED = [
    ("R1", "low_clearance", 4.0, "E16", 0.45, "Railway underpass, 4.0 m clearance (sample data)"),
    ("R2", "weight_limit", 25.0, "E4", 0.5, "Old flyover, 25 t load limit (sample data)"),
    ("R3", "police_check", None, "E1", 0.6, "Border checkpost, papers checked (sample data)"),
    ("R4", "construction", None, "E17", 0.4, "Single lane due to construction (sample data)"),
]


# Sample reports for Bengaluru, as (id, kind, value, lat, lng, note). Illustrative only: they
# show how driver reports sit beside OpenStreetMap data and are not from any real driver.
SEED_BLR = [
    ("R5", "police_check", None, 12.7790, 77.7690, "Border checkpost near Attibele, papers checked (sample data)"),
    ("R6", "construction", None, 12.8650, 77.6600, "Flyover work on Hosur Road, one lane (sample data)"),
    ("R7", "low_clearance", 4.0, 13.0285, 77.5330, "Railway underpass, 4.0 m clearance (sample data)"),
]


@dataclass
class Alert:
    seq: int
    type: str  # approach | blocked | arrived | held
    restriction_id: str | None
    text: str
    ts: float


@dataclass
class LiveTruck:
    truck: Truck
    route: Route | None = None
    km: float = 0.0
    status: str = "idle"  # idle | driving | paused | held | arrived
    trip_id: str | None = None
    trip_km: float = 0.0
    warnings: int = 0
    alerts: list[Alert] = field(default_factory=list)
    alerted: set[str] = field(default_factory=set)
    last_reroute: dict | None = None
    # Where this truck starts and where it is going. Set by Store._default_trip, changed by
    # Store.set_destination at any time, including part-way through a trip.
    origin: Place | None = None
    dest: Place | None = None
    origin_anchor: roadnet.Anchor | None = None
    dest_anchor: roadnet.Anchor | None = None
    # Real GPS. ``source`` becomes "gps" at the first fix from a phone and stays: after that the
    # simulator never moves this truck. ``live`` is the last accepted fix.
    source: str = "sim"
    gps: livegps.GpsState = field(default_factory=livegps.GpsState)
    live: dict | None = None
    planned_from: tuple[float, float] | None = None  # where the idle preview route was planned from
    # Route choices offered before a trip (Store.route_options): the routes, and whether the
    # driver picked one of them, in which case starting the trip keeps it instead of replanning.
    options: list[Route] = field(default_factory=list)
    chosen: bool = False

    def position(self) -> tuple[float, float]:
        if self.live is not None:
            return (self.live["lat"], self.live["lng"])
        if self.route is None:
            a = self.origin_anchor
            return (a.lat, a.lng) if a else (0.0, 0.0)
        return self.route.position_at(self.km)


class Store:
    def __init__(self, db_path: str | None = None, sim_factor: float = DEFAULT_SIM_FACTOR) -> None:
        self.lock = threading.RLock()
        self.sim_factor = sim_factor
        self.db_path = db_path or os.environ.get("COPILOT_DB") or None
        self.db = dbmod.connect(self.db_path)  # DATABASE_URL (PostgreSQL) wins over a path
        self.restrictions: dict[str, Restriction] = {}
        # Which OSM items show near which route: {id(route): (route, box, {restriction id: bool})}
        self._vis_cache: dict[int, tuple[Route, tuple[float, float, float, float], dict[str, bool]]] = {}
        self._load_restrictions()
        # Bumped whenever a restriction is added or voted on, so caches keyed on it stay right.
        self.rev = 0
        # Traffic signs from Mapillary street photos along the routes (does nothing without a token).
        self.signs = SignCheck(self)
        self.music = MusicDesk(self.db)
        self._votes: dict[tuple[str, str], tuple[bool, float]] = {}  # (report, truck) -> (still there?, when)
        # Food stops along the routes: OpenStreetMap places plus drivers' ratings (app/food.py).
        self.food = FoodGuide(self)
        self.trucks: dict[str, LiveTruck] = {tid: LiveTruck(t) for tid, t in TRUCKS.items()}
        self._alert_seq = 0
        # Called with (truck_id, alert dict) whenever an alert is raised. The web layer
        # uses it to push the alert to the page at once instead of waiting for a poll.
        self.alert_hook = None
        self.live = None  # app.live.Live, attached by attach_live()
        self._crumbs: list[tuple] = []
        self._crumb_ts: dict[str, float] = {}
        self._last_flush = time.time()
        for lt in self.trucks.values():
            self._default_trip(lt)
            lt.route = self.plan(lt.truck.id)
        self._seed_history()
        # Traffic chalans: who was driving and why (app/chalans.py).
        self.chalans = ChalanLog(self)
        self.chalans.seed_samples()
        # Stops, advice followed or ignored, and the owner's alerts (app/watch.py).
        self.watch = Watch(self)
        # Fuel photos, refuels, trip fuel estimates and the checks on them (app/fuel.py).
        self.fuel = FuelBook(self)

    # ─── schema and seed ──────────────────────────────────────────────

    def _load_restrictions(self) -> None:
        rows = self.db.execute("SELECT * FROM restrictions").fetchall()
        if not rows:
            now = time.time()
            for rid, kind, value, edge, frac, note in SEED:
                lat, lng = _point_on_edge(edge, frac)
                self._insert(Restriction(rid, kind, value, lat, lng, geo.nearest_edge(lat, lng, 3.0), note, "seed", None, now - 86400 * 30))
            rows = self.db.execute("SELECT * FROM restrictions").fetchall()
        if geo.DATASET != "demo" and geo.covers("BLR") and not any(r["id"] == "R5" for r in rows):
            now = time.time()
            for rid, kind, value, lat, lng, note in SEED_BLR:
                self._insert(Restriction(rid, kind, value, lat, lng, geo.nearest_edge(lat, lng, 3.0), note, "seed", None, now - 86400 * 30))
            rows = self.db.execute("SELECT * FROM restrictions").fetchall()
        saved_osm: dict[str, dict] = {}
        for r in rows:
            if r["source"] == "osm":
                saved_osm[r["id"]] = r
                continue
            edge = r["edge_id"]
            if geo.DATASET == "demo" and edge not in EDGES:
                continue  # a report saved on a different road network: not meaningful here
            if edge not in EDGES:
                edge = geo.nearest_edge(r["lat"], r["lng"], 3.0)  # re-attach to the active network
            self.restrictions[r["id"]] = Restriction(
                r["id"], r["kind"], r["value"], r["lat"], r["lng"], edge, r["note"],
                r["source"], r["reported_by"], r["created_at"], r["client_ref"],
                r["text"] or "", r["confirms"] or 1, r["disputes"] or 0, r["last_confirmed"] or r["created_at"],
            )
        # What OpenStreetMap itself says about the roads, with any driver votes saved on it.
        self.osm_ids: set[str] = set()
        if geo.DATASET == "osm":
            for r in (dataclasses.replace(x) for x in geo.OSM_RESTRICTIONS):
                saved = saved_osm.get(r.id)
                if saved is not None:
                    r.confirms, r.disputes = saved["confirms"] or 1, saved["disputes"] or 0
                    r.last_confirmed = saved["last_confirmed"] or 0.0
                self.restrictions[r.id] = r
                self.osm_ids.add(r.id)

    def _insert(self, r: Restriction) -> None:
        self.db.execute(
            "INSERT INTO restrictions (id, kind, value, lat, lng, edge_id, note, source, reported_by, created_at, client_ref,"
            " text, confirms, disputes, last_confirmed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r.id, r.kind, r.value, r.lat, r.lng, r.edge_id, r.note, r.source, r.reported_by, r.created_at, r.client_ref,
             r.text, r.confirms, r.disputes, r.last_confirmed or r.created_at),
        )
        self.db.commit()

    def _save_counts(self, r: Restriction) -> None:
        if r.source == "osm" and not self.db.execute("SELECT 1 FROM restrictions WHERE id=?", (r.id,)).fetchone():
            self._insert(r)  # a first driver vote on an OpenStreetMap item makes it a saved row
        self.db.execute(
            "UPDATE restrictions SET confirms=?, disputes=?, last_confirmed=?, value=? WHERE id=?",
            (r.confirms, r.disputes, r.last_confirmed, r.value, r.id),
        )
        self.db.commit()

    def _seed_history(self) -> None:
        """A week of past trips so the fleet dashboard has something to show.

        Generated with a fixed seed and labelled as sample history in the UI.
        """
        if self.db.execute("SELECT COUNT(*) FROM trips").fetchone()[0]:
            return
        rnd = random.Random(42)
        now = time.time()
        day = 86400
        for d in range(7, 0, -1):
            for tid in TRUCKS:
                if rnd.random() < 0.25:
                    continue
                km = round(rnd.uniform(64, 92), 1)
                warns = rnd.choice([0, 0, 0, 1, 1, 2, 3])
                start = now - d * day + rnd.uniform(0, day * 0.6)
                roads = rnd.choice([["NH44", "UER-II", "NH48"], ["KMP Expressway"], ["NH44", "Ring Road", "NH48"]])
                self.db.execute(
                    "INSERT INTO trips VALUES (?,?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:8], tid, start, start + km / 45 * 3600, km, warns, json.dumps(roads), "done"),
                )
                for _ in range(warns):
                    kind = rnd.choice(["lane_drift", "lane_drift", "restriction_alert", "harsh_brake"])
                    self.db.execute(
                        "INSERT INTO events (ts, truck_id, kind, detail) VALUES (?,?,?,?)",
                        (start + rnd.uniform(600, 3000), tid, kind, json.dumps({"sample": True})),
                    )
        self.db.commit()

    # ─── restrictions ─────────────────────────────────────────────────

    def list_restrictions(self) -> list[Restriction]:
        with self.lock:
            return list(self.restrictions.values())

    MERGE_KM = 1.0

    def add_restriction(
        self,
        kind: str,
        value: float | None,
        lat: float,
        lng: float,
        note: str,
        reported_by: str | None,
        client_ref: str | None = None,
        text: str = "",
    ) -> tuple[Restriction, bool]:
        """Save a driver-reported restriction. Returns (record, created).

        Safe to repeat: the same ``client_ref`` returns the first record. A new report of
        the same kind (and the same limit, if it has one) within a kilometre of an active
        one is not a second pin: it confirms the existing one, so the knowledge base
        carries "confirmed by N drivers" instead of duplicates.
        """
        with self.lock:
            if client_ref:
                for r in self.restrictions.values():
                    if r.client_ref == client_ref:
                        return r, False
            for r in self.restrictions.values():
                if (
                    r.kind == kind
                    and r.active
                    and (r.value is None or value is None or abs(r.value - value) < 0.05)
                    and geo.haversine_km((lat, lng), (r.lat, r.lng)) <= self.MERGE_KM
                ):
                    r.confirms += 1
                    r.last_confirmed = time.time()
                    if r.value is None and value is not None:
                        r.value = value
                    if text and text not in r.text:
                        r.text = (r.text + " | " + text)[-400:] if r.text else text
                    self._save_counts(r)
                    self.rev += 1
                    self.log(reported_by, "hazard_confirm", {"restriction": r.id, "kind": kind, "confirms": r.confirms})
                    return r, False
            rid = f"D{len([r for r in self.restrictions.values() if r.source == 'driver']) + 1}-{uuid.uuid4().hex[:4]}"
            now = time.time()
            r = Restriction(
                rid, kind, value, lat, lng, geo.nearest_edge(lat, lng, 3.0), note, "driver", reported_by, now, client_ref,
                text=text, confirms=1, disputes=0, last_confirmed=now,
            )
            self._insert(r)
            self.restrictions[rid] = r
            self.rev += 1
            self.log(reported_by, "hazard_report", {"restriction": rid, "kind": kind, "value": value})
            return r, True

    def vote(self, rid: str, truck_id: str | None, still_there: bool) -> Restriction | None:
        """A driver says a reported hazard is still there (confirm) or gone (dispute)."""
        with self.lock:
            r = self.restrictions.get(rid)
            if r is None or r.source == "seed" and False:
                return None
            # One say per truck per report in 12 hours: one phone tapping "gone" again and again
            # must not take a low bridge off everyone's map.
            if truck_id:
                before = self._votes.get((rid, truck_id))
                if before and time.time() - before[1] < 12 * 3600:
                    if before[0] == still_there:
                        return r
                    if before[0]:  # changed their mind: the earlier answer no longer counts
                        r.confirms = max(1, r.confirms - 1)
                    else:
                        r.disputes = max(0, r.disputes - 1)
                if len(self._votes) > 5000:
                    self._votes.clear()
                self._votes[(rid, truck_id)] = (still_there, time.time())
            if still_there:
                r.confirms += 1
                r.last_confirmed = time.time()
            else:
                r.disputes += 1
            self._save_counts(r)
            self.rev += 1
            self.log(truck_id, "hazard_confirm" if still_there else "hazard_dispute", {"restriction": rid, "kind": r.kind, "confirms": r.confirms, "disputes": r.disputes})
            return r

    def reset_reports(self) -> None:
        """Remove driver reports and reset every truck to the start (for re-running the demo)."""
        with self.lock:
            self.db.execute("DELETE FROM restrictions WHERE source = 'driver'")
            self.db.execute("DELETE FROM events WHERE detail NOT LIKE '%sample%'")
            self.db.execute("DELETE FROM trips WHERE status != 'done' OR id LIKE 'live-%'")
            self.db.commit()
            self.restrictions = {k: v for k, v in self.restrictions.items() if v.source != "driver"}
            self._votes.clear()
            self.rev += 1
            self.signs.reset_decisions()
            self.fuel.reset()
            self.food.reset()
            for tid in self.trucks:
                self.trucks[tid] = LiveTruck(TRUCKS[tid])
                self._default_trip(self.trucks[tid])
                self.trucks[tid].route = self.plan(tid)
            self.watch.reset()

    # ─── routing ──────────────────────────────────────────────────────

    # Trips: where each truck starts and where it is going.

    def _place_anchor(self, place: Place, max_km: float = 25.0) -> roadnet.Anchor | None:
        """The road nearest to a place. None when the place is too far from any road we know."""
        return roadnet.nearest(place.lat, place.lng, max_km)

    def _default_trip(self, lt: LiveTruck) -> None:
        o, d = geo.DEFAULT_TRIPS.get(lt.truck.id, geo.DEFAULT_TRIPS["T1"])
        if geo.DATASET == "demo":
            o, d = ("Kundli border", NODES["KUN"].lat, NODES["KUN"].lng), ("Manesar", NODES["MAN"].lat, NODES["MAN"].lng)
        lt.origin, lt.dest = Place(o[0], o[1], o[2]), Place(d[0], d[1], d[2])
        lt.origin_anchor = self._place_anchor(lt.origin)
        lt.dest_anchor = self._place_anchor(lt.dest)

    def plan(self, truck_id: str) -> Route | None:
        """The route from the truck's start to its destination, for the trip about to begin."""
        lt = self.trucks[truck_id]
        if lt.origin_anchor is None or lt.dest_anchor is None:
            return None
        return geo.plan_route(lt.origin_anchor, lt.dest_anchor, lt.truck, self.list_restrictions())

    def _current_anchor(self, lt: LiveTruck) -> tuple[roadnet.Anchor, str | None]:
        """The road position of a truck that is part-way along its route, and which end of
        that road it is heading towards ('a' or 'b')."""
        route = lt.route
        eid, k0, k1 = route.edge_at(lt.km)
        lat, lng = route.position_at(lt.km)
        pts, cum = roadnet.edge_profile(eid)

        def frac(p: tuple[float, float]) -> float:
            best = (1e9, 0.0)
            for i in range(len(pts) - 1):
                d, f = geo._point_segment_km(p, pts[i], pts[i + 1])
                if d < best[0]:
                    best = (d, (cum[i] + f * (cum[i + 1] - cum[i])) / (cum[-1] or 1.0))
            return best[1]

        f_now, f_start, f_end = frac((lat, lng)), frac(route.position_at(k0)), frac(route.position_at(k1))
        heading = None if abs(f_end - f_start) < 1e-9 else ("b" if f_end > f_start else "a")
        return roadnet.Anchor(eid, f_now, lat, lng), heading

    def set_destination(self, truck_id: str, place: Place) -> dict:
        """Send a truck somewhere new. Works before a trip, during one (the truck is rerouted
        from where it is) and after arrival (the next trip starts from where it stopped)."""
        with self.lock:
            lt = self.trucks[truck_id]
            anchor = self._place_anchor(place)
            if anchor is None:
                return {"ok": False, "reason": "off_network", "place": place.name}
            if lt.status in ("driving", "paused", "held") and lt.route is not None:
                previous = lt.dest
                lt.dest, lt.dest_anchor = place, anchor
                summary = self.reroute(truck_id, reason="destination")
                if not summary.get("ok"):
                    lt.dest, lt.dest_anchor = previous, self._place_anchor(previous) if previous else None
                    summary = {**summary, "reason": "no_route", "place": place.name}
                    return summary
                summary.update({"destination": place.name, "place": place.name})
                self.log(truck_id, "destination_change", {"to": place.name, "km": summary.get("km")})
                self._persist(lt, force=True)
                return summary
            if lt.status == "arrived":
                lt.origin, lt.origin_anchor = lt.dest, lt.dest_anchor
                lt.status, lt.km = "idle", 0.0
            lt.dest, lt.dest_anchor = place, anchor
            lt.route = self.plan(truck_id)
            lt.km = 0.0
            lt.alerted = set()
            if lt.route is None:
                return {"ok": False, "reason": "no_route", "place": place.name}
            self.log(truck_id, "destination_set", {"to": place.name, "km": round(lt.route.km, 1)})
            return {
                "ok": True,
                "place": place.name,
                "destination": place.name,
                "km": round(lt.route.km, 1),
                "minutes": round(lt.route.hours * 60),
                "new_roads": lt.route.roads,
                "main_roads": lt.route.main_roads(),
                "toll_km": round(lt.route.toll_km, 1),
            }

    # Two reports of the same kind and limit this close together along the route are one thing
    # on the road: OpenStreetMap often maps a bridge's clearance on both carriageways, or on two
    # ways split under it, and two drivers can report the same pothole a few metres apart.
    TWIN_KM = 0.3

    @classmethod
    def distinct(cls, items: list[tuple[Restriction, float]]) -> list[tuple[Restriction, float]]:
        """Drop the later of any two same-kind, same-limit items within TWIN_KM of each other
        (the list is nearest first). A driver report wins over a map item it duplicates."""
        out: list[tuple[Restriction, float]] = []
        for r, d in items:
            twin = next((i for i, (x, dx) in enumerate(out) if x.kind == r.kind and x.value == r.value and abs(dx - d) <= cls.TWIN_KM), None)
            if twin is None:
                out.append((r, d))
            elif out[twin][0].source == "osm" and r.source != "osm":
                out[twin] = (r, d)
        return out

    def restrictions_on_route(self, truck_id: str, ahead_only: bool = True, distinct: bool = False) -> list[tuple[Restriction, float]]:
        """Restrictions on the truck's current route, with km from the truck, nearest first.
        ``distinct`` folds duplicates into one (see ``distinct``): use it for anything a driver
        hears or reads, and the full list for routing and lookups by id."""
        with self.lock:
            lt = self.trucks[truck_id]
            if lt.route is None:
                return []
            out = []
            for r in self.restrictions.values():
                if not r.active:
                    continue
                if not r.edge_id or not lt.route.uses_edge(r.edge_id, lt.km if ahead_only else 0.0):
                    continue
                k = geo.km_along(lt.route, r.lat, r.lng)
                if k is None:
                    continue
                if ahead_only and k <= lt.km + 0.05:
                    continue
                out.append((r, k - lt.km))
            out.sort(key=lambda x: x[1])
            return self.distinct(out) if distinct else out

    def blocking_ahead(self, truck_id: str) -> list[tuple[Restriction, float]]:
        t = TRUCKS[truck_id]
        return [(r, d) for r, d in self.restrictions_on_route(truck_id) if r.blocks(t)]

    def reroute(self, truck_id: str, reason: str = "blockers", origin_override: tuple | None = None) -> dict:
        """Replan from where the truck is now, around everything it cannot pass and towards
        its current destination.

        Returns a summary: the old and new route, and which restrictions forced it.
        """
        with self.lock:
            lt = self.trucks[truck_id]
            t = lt.truck
            blockers = [r for r, _ in self.blocking_ahead(truck_id)]
            old = lt.route
            restrictions = self.list_restrictions()
            if lt.dest_anchor is None:
                return {"ok": False, "blockers": [r.id for r in blockers]}
            if origin_override is not None:
                # Real GPS: the truck is somewhere we matched to a road, not where the route says.
                origin, heading = origin_override
                blocked_here = any(r.edge_id == origin.edge_id for r in blockers)
                head_used = True
            elif old is None or lt.status in ("idle", "arrived") or lt.km <= 0.01:
                origin, heading, blocked_here, head_used = lt.origin_anchor, None, False, False
            else:
                origin, heading = self._current_anchor(lt)
                blocked_here = any(r.edge_id == origin.edge_id for r in blockers)
                head_used = True
            new = geo.plan_route(origin, lt.dest_anchor, t, restrictions, heading=heading if not blocked_here else (
                "a" if heading == "b" else "b" if heading == "a" else None))
            if new is None:
                if reason == "blockers":
                    lt.status = "held"
                summary = {"ok": False, "blockers": [r.id for r in blockers]}
            else:
                lt.trip_km += lt.km if head_used else 0.0
                lt.route = new
                lt.km = 0.0
                summary = {
                    "ok": True,
                    "blockers": [r.id for r in blockers],
                    "old_roads": old.roads if old else [],
                    "new_roads": new.roads,
                    "main_roads": new.main_roads(),
                    "toll_km": round(new.toll_km, 1),
                    "km": round(new.km, 1),
                    "minutes": round(new.hours * 60),
                    "added_minutes": round((new.hours - (old.hours if old else new.hours)) * 60) if old else 0,
                    "reason": reason,
                }
                if lt.status == "held":
                    lt.status = "driving"
                self.watch.route_changed(lt)
                # Clear "blocked" and "approach" alerts so a new route can announce its own.
                lt.alerted = {a for a in lt.alerted if not a.startswith(("blocked:", "approach:"))}
            lt.last_reroute = summary
            if summary.get("ok"):
                self._persist(lt, force=True)
            if blockers:
                self.log(truck_id, "reroute", summary)
            return summary

    # ─── trips and simulation ─────────────────────────────────────────

    def start_trip(self, truck_id: str) -> LiveTruck:
        with self.lock:
            lt = self.trucks[truck_id]
            if lt.status in ("idle", "arrived"):
                if lt.status == "arrived":  # "Again": drive the same trip from its start
                    d0 = geo.DEFAULT_TRIPS.get(truck_id, geo.DEFAULT_TRIPS["T1"])[0]
                    if geo.DATASET == "demo":
                        d0 = ("Kundli border", NODES["KUN"].lat, NODES["KUN"].lng)
                    lt.origin = Place(*d0)
                    lt.origin_anchor = self._place_anchor(lt.origin)
                if not (lt.status == "idle" and lt.chosen and lt.route is not None):
                    lt.route = self.plan(truck_id)
                lt.chosen = False
                lt.km = 0.0
                lt.trip_km = 0.0
                lt.warnings = 0
                lt.alerted = set()
                lt.trip_id = f"live-{uuid.uuid4().hex[:6]}"
                self.db.execute(
                    "INSERT INTO trips VALUES (?,?,?,?,?,?,?,?)",
                    (lt.trip_id, truck_id, time.time(), None, 0.0, 0, json.dumps(lt.route.roads if lt.route else []), "live"),
                )
                self.db.commit()
                self.log(truck_id, "trip_start", {"roads": lt.route.main_roads() if lt.route else []})
                self.watch.trip_started(lt)
                self.fuel.trip_started(lt)
            if lt.status != "held":
                lt.status = "driving"
            self._persist(lt, force=True)
            return lt

    def pause(self, truck_id: str, paused: bool) -> None:
        with self.lock:
            lt = self.trucks[truck_id]
            if paused and lt.status == "driving":
                lt.status = "paused"
            elif not paused and lt.status == "paused":
                lt.status = "driving"
            self._persist(lt, force=True)

    def _alert(self, lt: LiveTruck, type_: str, rid: str | None, text: str) -> None:
        self._alert_seq += 1
        alert = Alert(self._alert_seq, type_, rid, text, time.time())
        lt.alerts.append(alert)
        del lt.alerts[:-30]
        if self.alert_hook is not None:
            try:
                self.alert_hook(lt.truck.id, alert.__dict__.copy())
            except Exception:  # a broken listener must never stop the simulation
                pass

    # ─── live state shared with Redis (or memory) ─────────────────────

    def attach_live(self, live) -> None:
        """Use ``live`` for current positions, alerts and the trip each truck is on, and pick up
        any gps trips that were running when the server last stopped."""
        self.live = live
        self.alert_hook = live.publish_alert
        self.watch.owner.live = live
        self._restore_trips()

    def _persist(self, lt: LiveTruck, force: bool = False) -> None:
        if self.live is None or lt.source != "gps":
            return
        if lt.status in ("idle", "arrived") or lt.dest is None:
            self.live.clear_trip(lt.truck.id)
            return
        lat, lng = lt.position()
        self.live.save_trip(
            lt.truck.id,
            {"status": lt.status, "trip_id": lt.trip_id, "trip_km": lt.trip_km, "warnings": lt.warnings,
             "dest": {"name": lt.dest.name, "lat": lt.dest.lat, "lng": lt.dest.lng}, "lat": lat, "lng": lng,
             "gps_ts": (lt.live or {}).get("ts", 0.0), "saved": time.time()},
            force=force,
        )

    def _restore_trips(self) -> None:
        for tid, lt in self.trucks.items():
            saved = self.live.load_trip(tid) if self.live else None
            if not saved or saved.get("status") not in ("driving", "paused", "held"):
                continue
            # Whichever of the last position and the saved trip is newer says where the truck is.
            pos = self.live.position(tid)
            if pos is None or pos.get("ts", 0.0) < saved.get("gps_ts", 0.0):
                pos = {"lat": saved["lat"], "lng": saved["lng"]}
            here = roadnet.nearest(pos["lat"], pos["lng"], 1.0)
            dest = Place(saved["dest"]["name"], saved["dest"]["lat"], saved["dest"]["lng"], source="restored")
            dest_anchor = self._place_anchor(dest)
            if here is None or dest_anchor is None:
                continue
            with self.lock:
                lt.source = "gps"
                lt.origin, lt.origin_anchor = Place("Current location", pos["lat"], pos["lng"], source="gps"), here
                lt.dest, lt.dest_anchor = dest, dest_anchor
                lt.route = self.plan(tid)
                if lt.route is None:
                    continue
                lt.km, lt.status, lt.trip_id = 0.0, saved["status"], saved.get("trip_id")
                lt.trip_km, lt.warnings = saved.get("trip_km", 0.0), saved.get("warnings", 0)
                lt.planned_from = (pos["lat"], pos["lng"])
            logger.info("restored the trip of {} to {}", tid, dest.name)

    @classmethod
    def _twins(cls, items: list[tuple[Restriction, float]], r: Restriction, d: float) -> list[str]:
        """Ids of the items that are the same thing on the road as ``r`` (see ``distinct``)."""
        return [x.id for x, dx in items if x.id != r.id and x.kind == r.kind and x.value == r.value and abs(dx - d) <= cls.TWIN_KM]

    def _alert_blocked(self, lt: LiveTruck, r: Restriction, d: float, twins: list[str] = ()) -> None:
        key = f"blocked:{r.id}"
        if key not in lt.alerted:
            # One warning for one bridge, however many times the map records it.
            lt.alerted.update([key, *(f"blocked:{t}" for t in twins)])
            self._alert(lt, "blocked", r.id, f"{KIND_LABEL_EN.get(r.kind, r.kind)} ahead blocks this truck")
            self.watch.restriction_ahead(lt, r)
            lt.warnings += 1
            self.log(lt.truck.id, "restriction_alert", {"restriction": r.id, "km_ahead": round(d, 1)})

    def _alert_approach(self, lt: LiveTruck) -> None:
        items = self.restrictions_on_route(lt.truck.id)
        for r, d in items:
            key = f"approach:{r.id}"
            if r.reported_by == lt.truck.id:
                continue
            if not r.blocks(lt.truck) and d <= APPROACH_KM and key not in lt.alerted:
                lt.alerted.update([key, *(f"approach:{t}" for t in self._twins(items, r, d))])
                self._alert(lt, "approach", r.id, f"{KIND_LABEL_EN.get(r.kind, r.kind)} in {d:.1f} km")
        for s, d in self.signs.unverified_on_route(lt.route, lt.km):
            if d > SIGN_ALERT_KM:
                break
            key = f"sign:{s.id}"
            if key not in lt.alerted:
                lt.alerted.add(key)
                self._alert(lt, "sign", s.id, f"unverified {KIND_LABEL_EN.get(s.kind, s.kind)} sign in {d:.1f} km (street photo)")
        for key, pid, text in self.food.alerts_for(lt):
            lt.alerted.add(key)
            self._alert(lt, "food_near" if key.startswith("foodnear:") else "food", pid, text)

    def _food_stop(self, lt: LiveTruck, stopped: bool) -> None:
        """Notice a truck standing at a place to eat; when it drives off after a real stop, ask
        the driver how it was (the co-pilot speaks the "food_rate" alert)."""
        ended = self.food.observe(lt, stopped, self.sim_factor if lt.source != "gps" else 1.0)
        if ended is not None:
            self._alert(lt, "food_rate", ended.id, f"stopped at {ended.name}: how was it?")

    # ─── real GPS ─────────────────────────────────────────────────────

    def ingest_fix(self, truck_id: str, raw: dict, now: float | None = None) -> dict:
        """One GPS fix from a phone. Moves the truck, raises alerts, reroutes if it left the route.

        ``now`` is the server's clock; tests and trace replay pass the fix's own time.
        """
        now = time.time() if now is None else now
        with self.lock:
            lt = self.trucks[truck_id]
            fix = livegps.Fix.from_dict(raw)
            lt.source = "gps"
            active = lt.status in ("driving", "paused", "held") and lt.route is not None
            d = livegps.step(lt.gps, lt.route if active else None, lt.km, fix, now)
            out = {"accepted": d.accepted, "reason": d.reason, "gps": d.status, "rerouted": False}
            if not d.accepted:
                return out
            lt.live = {"lat": d.lat if d.lat is not None else fix.lat, "lng": d.lng if d.lng is not None else fix.lng,
                       "raw_lat": fix.lat, "raw_lng": fix.lng, "ts": fix.ts, "recv": now, "acc": fix.acc,
                       "speed": fix.speed if fix.speed is not None else lt.gps.speed_ms, "bearing": fix.bearing}
            if self.live is not None:
                self.live.set_position(truck_id, lt.live)
                self._persist(lt)
            if lt.status == "idle":
                self._follow_position(lt, fix)
            if active:
                speed = fix.speed if fix.speed is not None else lt.gps.speed_ms
                self.watch.observe(lt, fix.lat, fix.lng, fix.ts, fix.ts, speed, fix.acc)
                if d.reroute_from is not None:
                    self.watch.left_route(lt, fix.lat, fix.lng)
                    summary = self.reroute(truck_id, reason="off_route", origin_override=(d.reroute_from, d.heading))
                    out["rerouted"] = bool(summary.get("ok"))
                    out["reroute"] = summary
                    if summary.get("ok"):
                        lt.gps.status = "on_route"
                elif d.km is not None:
                    lt.km = d.km
                    blocking = self.blocking_ahead(truck_id)
                    for r, dist in blocking:
                        self._alert_blocked(lt, r, dist, self._twins(blocking, r, dist))
                    self._alert_approach(lt)
                    if d.arrived and lt.status != "arrived":
                        self._finish(lt)
                speed = lt.live["speed"]
                self._food_stop(lt, speed is not None and speed < 1.0)
                if lt.trip_id:
                    self._breadcrumb(lt, fix)
            out.update({"km": round(lt.km, 2), "remaining_km": round((lt.route.km - lt.km) if lt.route else 0.0, 1), "lateral_m": d.lateral_m})
            return out

    # A free serverless database sleeps when it is not touched and is billed by awake time, so
    # the GPS history is a sample (one point per 3 s) written in one batch every 30 s.
    CRUMB_EVERY_S = 3.0
    FLUSH_EVERY_S = 30.0
    _CRUMB_COLS = ["truck_id", "trip_id", "ts", "lat", "lng", "acc", "speed", "bearing", "km", "status"]

    def _breadcrumb(self, lt: LiveTruck, fix: livegps.Fix) -> None:
        if fix.ts - self._crumb_ts.get(lt.truck.id, 0.0) < self.CRUMB_EVERY_S:
            return
        self._crumb_ts[lt.truck.id] = fix.ts
        self._crumbs.append((lt.truck.id, lt.trip_id, fix.ts, fix.lat, fix.lng, fix.acc, lt.live["speed"], fix.bearing, round(lt.km, 3), lt.gps.status))
        if time.time() - self._last_flush >= self.FLUSH_EVERY_S or len(self._crumbs) >= 200:
            self.flush()

    def _sim_breadcrumb(self, lt: LiveTruck, speed_kmh: float) -> None:
        """Simulated trucks leave the same history as phones (status "sim"), so a chalan for a demo
        trip can still say where the truck was. The speed is the road's planning speed."""
        if not lt.trip_id or lt.route is None:
            return
        now = time.time()
        if now - self._crumb_ts.get(lt.truck.id, 0.0) < self.CRUMB_EVERY_S:
            return
        self._crumb_ts[lt.truck.id] = now
        lat, lng = lt.route.position_at(lt.km)
        self._crumbs.append((lt.truck.id, lt.trip_id, now, lat, lng, None, speed_kmh / 3.6, None, round(lt.km, 3), "sim"))
        if now - self._last_flush >= self.FLUSH_EVERY_S or len(self._crumbs) >= 200:
            self.flush()

    def flush(self) -> None:
        """Write the buffered GPS history. Safe to call at any time (and on shutdown)."""
        with self.lock:
            rows, self._crumbs = self._crumbs, []
            self._last_flush = time.time()
            if rows:
                try:
                    self.db.insert_many("gps_points", self._CRUMB_COLS, rows)
                except Exception as exc:
                    logger.warning("could not save {} GPS points: {}", len(rows), exc)

    def prune(self, keep_days: int = 30) -> None:
        """Forget raw GPS points older than ``keep_days`` (trip summaries stay)."""
        self.db.execute("DELETE FROM gps_points WHERE ts < ?", (time.time() - keep_days * 86400,))
        self.db.commit()
        self.fuel.prune()

    def _follow_position(self, lt: LiveTruck, fix: livegps.Fix) -> None:
        """Before a trip starts the route should begin where the truck actually is."""
        here = (fix.lat, fix.lng)
        if lt.planned_from is not None and geo.haversine_km(lt.planned_from, here) < 0.15:
            return
        anchor = roadnet.nearest(fix.lat, fix.lng, 1.0)
        if anchor is None:
            return
        lt.origin = Place("Current location", fix.lat, fix.lng, source="gps")
        lt.origin_anchor = anchor
        lt.planned_from = here
        if lt.dest_anchor is not None:
            lt.route = self.plan(lt.truck.id)
            lt.km = 0.0
            lt.chosen = False

    # ─── route choices before a trip ──────────────────────────────────

    OPTION_SLOWER = 1.5  # an alternative may take at most this many times as long as the fastest
    OPTION_OVERLAP = 0.8  # and must share less than this much of its length with every other choice

    def route_options(self, truck_id: str, limit: int = 3) -> dict:
        """Up to ``limit`` legal routes to the destination for a truck that has not started: the
        fastest, then routes that leave out one of its main roads. Worked out once per trip
        plan (a few seconds on the free host), then remembered."""
        with self.lock:
            lt = self.trucks[truck_id]
            if lt.route is None or lt.status != "idle" or lt.origin_anchor is None or lt.dest_anchor is None:
                return {"options": [self._option_dict(lt, lt.route, 0)] if lt.route else [], "selected": 0}
            if lt.route in lt.options:
                return self._options_view(lt)
            base, origin, dest, truck = lt.route, lt.origin_anchor, lt.dest_anchor, lt.truck
            restrictions = list(self.restrictions.values())
        found = [base]
        for road in base.main_roads(limit + 1):
            if len(found) >= limit:
                break
            key = geo.road_key(road)
            avoid = {eid for eid, _, _ in base.spans if geo.road_key(EDGES[eid].road) == key or (EDGES[eid].ref and geo.road_key(road, EDGES[eid].ref) == key)}
            if not avoid:
                continue
            r = geo.plan_route(origin, dest, truck, restrictions, avoid=avoid)
            if r is None or r.hours > base.hours * self.OPTION_SLOWER + 0.05:
                continue
            if any(_shared(r, o) > self.OPTION_OVERLAP for o in found):
                continue
            found.append(r)
        found[1:] = sorted(found[1:], key=lambda r: r.hours)
        with self.lock:
            if lt.route is not base:  # the plan changed while we were working: answer for the new one
                return {"options": [self._option_dict(lt, lt.route, 0)] if lt.route else [], "selected": 0}
            lt.options = found
            return self._options_view(lt)

    def choose_route(self, truck_id: str, index: int) -> dict:
        """Take one of the offered routes for the trip about to start."""
        with self.lock:
            lt = self.trucks[truck_id]
            if lt.status != "idle" or not lt.options or lt.route not in lt.options:
                return {"ok": False, "reason": "no_options"}
            if not 0 <= index < len(lt.options):
                return {"ok": False, "reason": "bad_index"}
            lt.route = lt.options[index]
            lt.km = 0.0
            lt.chosen = index != 0
            self.log(truck_id, "route_chosen", {"index": index, "km": round(lt.route.km, 1)})
            return {"ok": True, **self._options_view(lt)}

    def _options_view(self, lt: LiveTruck) -> dict:
        fastest = min(o.hours for o in lt.options)
        return {
            "options": [self._option_dict(lt, o, i, fastest) for i, o in enumerate(lt.options)],
            "selected": lt.options.index(lt.route),
        }

    def _option_dict(self, lt: LiveTruck, r: Route, i: int, fastest: float | None = None) -> dict:
        """What the page shows for one route choice: time, distance, the roads it uses, and the
        reports on it (none of which stop this truck, or the route would not exist)."""
        at: dict[str, float] = {}
        for eid, k0, _ in r.spans:
            at.setdefault(eid, k0)
        on = sorted(((x, at[x.edge_id]) for x in self.restrictions.values() if x.active and x.edge_id in at), key=lambda p: p[1])
        kinds: dict[str, int] = {}
        for rest, _ in self.distinct(on):
            kinds[rest.kind] = kinds.get(rest.kind, 0) + 1
        return {
            "index": i,
            "points": [[round(p[0], 5), round(p[1], 5)] for p in r.points],
            "km": round(r.km, 1),
            "minutes": round(r.hours * 60),
            "extra_min": round((r.hours - fastest) * 60) if fastest is not None else 0,
            "main_roads": r.main_roads(),
            "toll_km": round(r.toll_km, 1),
            "zones": r.zones,
            "reports": kinds,
            # Signs seen in street photos that nothing we know explains (never blocks the route).
            "unverified": len(self.signs.unverified_on_route(r)),
            "signs_state": self.signs.route_state(r),
            # Food stops along it (cheap, good, truck parking) and the next meal's pick.
            "food": self.food.option_summary(r, lt.truck.id),
        }

    def tick(self, dt: float) -> None:
        with self.lock:
            for lt in self.trucks.values():
                if lt.source != "gps" and lt.status in ("driving", "paused", "held") and lt.route is not None:
                    self.watch.observe_sim(lt, dt * self.sim_factor)
                if lt.source != "gps" and lt.trip_id:
                    self._food_stop(lt, lt.status == "paused")
                if lt.source == "gps" or lt.status != "driving" or lt.route is None:
                    continue
                speed = self._speed_at(lt)
                step = speed * dt * self.sim_factor / 3600.0
                # Hold short of anything this truck cannot pass.
                blocking = self.blocking_ahead(lt.truck.id)
                for r, d in blocking:
                    self._alert_blocked(lt, r, d, self._twins(blocking, r, d))
                    if d - step < 0.4:
                        step = max(0.0, d - 0.4)
                        if lt.status != "held":
                            lt.status = "held"
                            self._alert(lt, "held", r.id, "stopped before a restriction this truck cannot pass")
                self._alert_approach(lt)
                lt.km = min(lt.route.km, lt.km + step)
                self._sim_breadcrumb(lt, speed if step > 0 else 0.0)
                if lt.km >= lt.route.km - 1e-6:
                    self._finish(lt)

    def _speed_at(self, lt: LiveTruck) -> float:
        span = lt.route.edge_at(lt.km) if lt.route else None
        return EDGES[span[0]].speed_kmh if span else 40.0

    def stop_trip(self, truck_id: str) -> dict:
        """The driver ends navigation before arriving (the X on the driver screen). The trip is
        closed with the km driven so far, and the truck waits where it is, with a fresh route
        to the same destination ready to start again."""
        with self.lock:
            lt = self.trucks[truck_id]
            if lt.status not in ("driving", "paused", "held") or lt.route is None:
                return {"ok": False, "reason": "not_driving"}
            self.flush()
            here = lt.position()
            anchor = self._current_anchor(lt)[0] if lt.live is None else roadnet.nearest(here[0], here[1], 1.0)
            lt.trip_km += lt.km
            if lt.trip_id:
                self.db.execute(
                    "UPDATE trips SET ended=?, km=?, warnings=?, roads=?, status='done' WHERE id=?",
                    (time.time(), round(lt.trip_km, 1), lt.warnings, json.dumps(lt.route.roads), lt.trip_id),
                )
                self.db.commit()
            self.log(truck_id, "trip_end", {"km": round(lt.trip_km, 1), "stopped": True})
            self.watch.trip_ended(lt)
            self.fuel.trip_ended(lt)
            lt.status = "idle"
            lt.trip_id = None
            if self.live is not None:
                self.live.clear_trip(truck_id)
            if anchor is not None:
                lt.origin = Place("Current location", here[0], here[1], source="gps" if lt.live else "stop")
                lt.origin_anchor = anchor
                lt.planned_from = here
            lt.route = self.plan(truck_id)
            lt.km = 0.0
            lt.chosen = False
            lt.options = []
            lt.alerted = set()
            return {"ok": True}

    def _finish(self, lt: LiveTruck) -> None:
        self.flush()
        lt.status = "arrived"
        if self.live is not None:
            self.live.clear_trip(lt.truck.id)
        lt.trip_km += lt.km
        self._alert(lt, "arrived", None, f"arrived at {lt.dest.name if lt.dest else 'the destination'}")
        if lt.trip_id:
            self.db.execute(
                "UPDATE trips SET ended=?, km=?, warnings=?, roads=?, status='done' WHERE id=?",
                (time.time(), round(lt.trip_km, 1), lt.warnings, json.dumps(lt.route.roads if lt.route else []), lt.trip_id),
            )
            self.db.commit()
        self.log(lt.truck.id, "trip_end", {"km": round(lt.trip_km, 1)})
        self.watch.trip_ended(lt)
        self.fuel.trip_ended(lt)

    # ─── events and fleet stats ───────────────────────────────────────

    def log(self, truck_id: str | None, kind: str, detail: dict) -> None:
        with self.lock:
            self.db.execute(
                "INSERT INTO events (ts, truck_id, kind, detail) VALUES (?,?,?,?)",
                (time.time(), truck_id, kind, json.dumps(detail)),
            )
            self.db.commit()

    def lane_warning(self, truck_id: str, side: str) -> None:
        with self.lock:
            lt = self.trucks[truck_id]
            lt.warnings += 1
            self.log(truck_id, "lane_drift", {"side": side, "simulated": True})

    def fleet_stats(self, days: int = 7) -> dict:
        with self.lock:
            since = time.time() - days * 86400
            per: dict[str, dict] = {}
            for tid, t in TRUCKS.items():
                rows = self.db.execute(
                    "SELECT km, warnings, status FROM trips WHERE truck_id=? AND started>=?", (tid, since)
                ).fetchall()
                lt = self.trucks[tid]
                live_km = lt.trip_km + lt.km if lt.status not in ("idle", "arrived") else 0.0
                km = sum(r["km"] or 0 for r in rows if r["status"] == "done") + live_km
                ev = self.db.execute(
                    "SELECT kind, COUNT(*) c FROM events WHERE truck_id=? AND ts>=? AND kind IN "
                    "('lane_drift','restriction_alert','harsh_brake') GROUP BY kind",
                    (tid, since),
                ).fetchall()
                warnings = {r["kind"]: r["c"] for r in ev}
                reports = self.db.execute(
                    "SELECT COUNT(*) FROM events WHERE truck_id=? AND ts>=? AND kind='hazard_report'", (tid, since)
                ).fetchone()[0]
                fuel_l = km / t.mileage_kmpl
                per[tid] = {
                    "id": tid,
                    "plate": t.plate,
                    "driver": t.driver,
                    "trips": len(rows),
                    "km": round(km, 1),
                    "fuel_l": round(fuel_l, 1),
                    "fuel_inr": round(fuel_l * DIESEL_INR_PER_L),
                    "warnings": sum(warnings.values()),
                    "warnings_by_kind": warnings,
                    "reports": reports,
                    "status": lt.status,
                    "height_m": t.height_m,
                    "gvw_t": t.gvw_t,
                }
            tot = {
                "trips": sum(p["trips"] for p in per.values()),
                "km": round(sum(p["km"] for p in per.values()), 1),
                "fuel_l": round(sum(p["fuel_l"] for p in per.values()), 1),
                "fuel_inr": sum(p["fuel_inr"] for p in per.values()),
                "warnings": sum(p["warnings"] for p in per.values()),
                "reports": sum(p["reports"] for p in per.values()),
            }
            daily = []
            for d in range(days - 1, -1, -1):
                d0 = time.time() - (d + 1) * 86400
                d1 = d0 + 86400
                km = self.db.execute(
                    "SELECT COALESCE(SUM(km),0) FROM trips WHERE started>=? AND started<?", (d0, d1)
                ).fetchone()[0]
                w = self.db.execute(
                    "SELECT COUNT(*) FROM events WHERE ts>=? AND ts<? AND kind IN ('lane_drift','restriction_alert','harsh_brake')",
                    (d0, d1),
                ).fetchone()[0]
                daily.append({"day_start": d0, "km": round(km, 1), "warnings": w})
            return {"days": days, "trucks": per, "total": tot, "daily": daily, "diesel_inr_per_l": DIESEL_INR_PER_L}

    def recent_events(self, limit: int = 20) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT ts, truck_id, kind, detail FROM events WHERE detail NOT LIKE '%\"sample\"%' ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [{"ts": r["ts"], "truck_id": r["truck_id"], "kind": r["kind"], "detail": json.loads(r["detail"])} for r in rows]

    # ─── snapshots for the pages ──────────────────────────────────────

    def truck_view(self, truck_id: str, after_alert: int = 0) -> dict:
        with self.lock:
            lt = self.trucks[truck_id]
            lat, lng = lt.position()
            t = lt.truck
            remaining = (lt.route.km - lt.km) if lt.route else 0.0
            nav = self._nav(lt)
            return {
                **nav,
                "id": t.id,
                "plate": t.plate,
                "driver": t.driver,
                "height_m": t.height_m,
                "gvw_t": t.gvw_t,
                "axle_t": t.axle_t,
                "lang": t.lang,
                "status": lt.status,
                "lat": lat,
                "lng": lng,
                "km": round(lt.km, 2),
                "remaining_km": round(remaining, 1),
                "route": lt.route.as_dict() if lt.route else None,
                "origin": lt.origin.as_dict() if lt.origin else None,
                "destination": lt.dest.as_dict() if lt.dest else None,
                "gps": self._gps_view(lt),
                "alerts": [{**a.__dict__, "age_ms": int((time.time() - a.ts) * 1000)} for a in lt.alerts if a.seq > after_alert],
                "last_reroute": lt.last_reroute,
            }

    def _gps_view(self, lt: LiveTruck) -> dict:
        """What the pages need to say about the phone's signal. Honest: 'simulated' when no phone is connected."""
        if lt.source == "gps" and lt.live is None:
            return {"source": "gps", "status": "waiting", "age_s": None, "acc_m": None, "speed_kmh": 0, "fixes": 0, "rejected": 0}
        if lt.source != "gps" or lt.live is None:
            return {"source": "sim", "status": "simulated"}
        age = max(0.0, time.time() - lt.live["recv"])
        status = lt.gps.status
        if age > 10.0:
            status = "stale"
        return {
            "source": "gps",
            "status": status,
            "age_s": round(age, 1),
            "acc_m": None if lt.live["acc"] is None else round(lt.live["acc"]),
            "speed_kmh": round((lt.live["speed"] or 0.0) * 3.6),
            "heading": None if lt.live.get("bearing") is None else round(lt.live["bearing"]),
            "fixes": lt.gps.fixes,
            "rejected": lt.gps.rejected,
        }

    def _nav(self, lt: LiveTruck) -> dict:
        """What a driver needs at a glance: the road they are on, the next change of road,
        the next few reports ahead, and an ETA."""
        out: dict = {"road": None, "then": None, "ahead": [], "eta_min": None, "signs_ahead": [], "signs_state": self.signs.route_state(lt.route)}
        r = lt.route
        if r is None:
            return out
        out["signs_ahead"] = [s.as_dict(km=d) for s, d in self.signs.unverified_on_route(r, lt.km)[:3]]
        out["food_next"] = self.food.next_pick(lt)
        span = r.edge_at(lt.km)
        if span:
            out["road"] = EDGES[span[0]].road
            out["then"] = self._next_road(r, span, lt.km)
        remaining = max(0.0, r.km - lt.km)
        out["eta_min"] = round(r.hours * 60 * (remaining / r.km)) if r.km else 0
        for rest, d in self.restrictions_on_route(lt.truck.id, distinct=True)[:3]:
            out["ahead"].append(
                {
                    "id": rest.id,
                    "kind": rest.kind,
                    "value": rest.value,
                    "km": round(d, 1),
                    "blocks": rest.blocks(lt.truck),
                    "confirms": rest.confirms,
                    "source": rest.source,
                    "note": rest.note,
                    "from_sign": rest.as_dict()["from_sign"],
                }
            )
        return out

    # Flyovers, underpasses and bridges carry their own OpenStreetMap name for a few hundred
    # metres, but the driver stays on the same road: they are not a change of road.
    _STRUCTURE = re.compile(r"\b(flyover|underpass|overpass|bridge|elevated|subway)\b", re.I)

    @classmethod
    def _next_road(cls, r: Route, span: tuple[str, float, float], km: float) -> dict | None:
        """The next road worth announcing: a different road (by name or highway number) that the
        route stays on for at least 300 m. Slip roads, unnamed links and flyovers on the same
        road are skipped, so the card does not say "Then Local road in 0.1 km"."""
        def plain(label: str, length: float) -> bool:
            return label not in Route.GENERIC and not (cls._STRUCTURE.search(label) and length < 3.0)

        here = None  # the road the truck is on, ignoring a flyover or link it is crossing now
        runs: list[list] = []  # [key, label, start km, length km] from the truck onwards
        for eid, k0, k1 in r.spans:
            e = EDGES[eid]
            key = geo.road_key(e.road, e.ref)
            if k0 < span[2] - 1e-6:
                if plain(e.road, 0.0):
                    here = key
                continue
            if runs and runs[-1][0] == key:
                runs[-1][3] += k1 - k0
            else:
                runs.append([key, e.road, k0, k1 - k0])
        for key, label, k0, length in runs:
            if key == here or length < 0.3 or not plain(label, length):
                continue
            return {"road": label, "km": round(max(0.0, k0 - km), 1)}
        return None

    OSM_PIN_KM = 2.0
    OSM_PIN_CAP = 250

    def _visible(self, r: Restriction, routes: list[Route]) -> bool:
        """Driver and sample reports always show. A real road network carries thousands of
        OpenStreetMap items, so those show only near a truck's route (or when there are few).

        This runs for every OSM item on every page poll, so the answer is remembered per
        route (a new route is a new object) and items outside the route's box are skipped
        without measuring: on a 0.1 CPU free host the plain version took over 10 s a poll."""
        if r.source != "osm":
            return True
        for rt in routes:
            entry = self._vis_cache.get(id(rt))
            if entry is None or entry[0] is not rt:  # first time, or the id was reused
                entry = (rt, self._route_box(rt), {})
                self._vis_cache[id(rt)] = entry
            _, (s, w, n, e), seen = entry
            hit = seen.get(r.id)
            if hit is None:
                hit = s <= r.lat <= n and w <= r.lng <= e and geo.km_along(rt, r.lat, r.lng, self.OSM_PIN_KM) is not None
                seen[r.id] = hit
            if hit:
                return True
        return False

    def _route_box(self, rt: Route) -> tuple[float, float, float, float]:
        """The route's bounding box widened by OSM_PIN_KM (south, west, north, east)."""
        if not rt.points:
            return (1.0, 1.0, -1.0, -1.0)  # empty: nothing is inside
        lats = [p[0] for p in rt.points]
        lngs = [p[1] for p in rt.points]
        dlat = self.OSM_PIN_KM / 110.57
        dlng = self.OSM_PIN_KM / (111.32 * max(0.2, math.cos(math.radians(max(abs(min(lats)), abs(max(lats)))))))
        return (min(lats) - dlat, min(lngs) - dlng, max(lats) + dlat, max(lngs) + dlng)

    def snapshot(self) -> dict:
        with self.lock:
            routes = [lt.route for lt in self.trucks.values() if lt.route]
            live = {id(rt) for rt in routes}
            for k in [k for k in self._vis_cache if k not in live]:
                del self._vis_cache[k]  # routes that were replaced or finished
            active = [r for r in self.restrictions.values() if r.active]
            osm_total = sum(1 for r in active if r.source == "osm")
            shown = [r for r in active if self._visible(r, routes)] if osm_total > 60 else active
            osm_shown = [r for r in shown if r.source == "osm"][: self.OSM_PIN_CAP]
            shown = [r for r in shown if r.source != "osm"] + osm_shown
            return {
                "trucks": {tid: self.truck_view(tid, after_alert=10**9) for tid in self.trucks},
                "restrictions": [r.as_dict() for r in shown],
                "signs": self.signs.pins(routes),
                "sim_factor": self.sim_factor,
                "dataset": geo.DATASET,
                "osm_pins": {"shown": len(osm_shown), "total": osm_total},
            }


def _shared(a: Route, b: Route) -> float:
    """The share of route a's length that runs on road pieces route b also uses."""
    if a.km <= 0:
        return 1.0
    mine = {eid for eid, _, _ in b.spans}
    return sum(k1 - k0 for eid, k0, k1 in a.spans if eid in mine) / a.km
