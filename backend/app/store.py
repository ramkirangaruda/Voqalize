"""The shared state behind every screen and every voice session.

One process owns it: the restriction database (persisted in SQLite), the fleet's
event log and trips, and the live simulation of each truck on its route. The
voice brain, the text-mode endpoint and the web pages all read and write here, so
a hazard one driver reports is on every other driver's map on their next poll.
"""

from __future__ import annotations

import json
import os
import random
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field

from . import geo
from .geo import EDGES, NODES, TRUCKS, Restriction, Route, Truck

# One real second of simulation covers this many seconds of driving.
DEFAULT_SIM_FACTOR = 20.0
# Assumed diesel price for the estimate, ₹ per litre. Shown on screen as an assumption.
DIESEL_INR_PER_L = 90.0
APPROACH_KM = 3.0

KIND_LABEL_EN = {
    "low_clearance": "low clearance",
    "weight_limit": "weight limit",
    "road_closed": "road closed",
    "no_entry": "no entry for trucks",
    "police_check": "police checkpoint",
    "accident": "accident",
    "pothole": "potholes",
    "construction": "construction",
    "waterlogging": "waterlogging",
}


def _point_on_edge(edge_id: str, frac: float) -> tuple[float, float]:
    e = EDGES[edge_id]
    pts = e.points(NODES)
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

    def position(self) -> tuple[float, float]:
        if self.route is None:
            return NODES[geo.START].pos
        return self.route.position_at(self.km)


class Store:
    def __init__(self, db_path: str | None = None, sim_factor: float = DEFAULT_SIM_FACTOR) -> None:
        self.lock = threading.RLock()
        self.sim_factor = sim_factor
        self.db_path = db_path or os.environ.get("COPILOT_DB", ":memory:")
        self.db = sqlite3.connect(self.db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._schema()
        self.restrictions: dict[str, Restriction] = {}
        self._load_restrictions()
        self.trucks: dict[str, LiveTruck] = {tid: LiveTruck(t) for tid, t in TRUCKS.items()}
        self._alert_seq = 0
        for lt in self.trucks.values():
            lt.route = self.plan(lt.truck.id)
        self._seed_history()

    # ─── schema and seed ──────────────────────────────────────────────

    def _schema(self) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS restrictions (
              id TEXT PRIMARY KEY, kind TEXT, value REAL, lat REAL, lng REAL, edge_id TEXT,
              note TEXT, source TEXT, reported_by TEXT, created_at REAL, client_ref TEXT UNIQUE,
              text TEXT DEFAULT '', confirms INTEGER DEFAULT 1, disputes INTEGER DEFAULT 0, last_confirmed REAL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS events (
              id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, truck_id TEXT, kind TEXT, detail TEXT
            );
            CREATE TABLE IF NOT EXISTS trips (
              id TEXT PRIMARY KEY, truck_id TEXT, started REAL, ended REAL, km REAL,
              warnings INTEGER, roads TEXT, status TEXT
            );
            """
        )

    def _load_restrictions(self) -> None:
        rows = self.db.execute("SELECT * FROM restrictions").fetchall()
        if not rows:
            now = time.time()
            for rid, kind, value, edge, frac, note in SEED:
                lat, lng = _point_on_edge(edge, frac)
                self._insert(Restriction(rid, kind, value, lat, lng, edge, note, "seed", None, now - 86400 * 30))
            rows = self.db.execute("SELECT * FROM restrictions").fetchall()
        for r in rows:
            self.restrictions[r["id"]] = Restriction(
                r["id"], r["kind"], r["value"], r["lat"], r["lng"], r["edge_id"], r["note"],
                r["source"], r["reported_by"], r["created_at"], r["client_ref"],
                r["text"] or "", r["confirms"] or 1, r["disputes"] or 0, r["last_confirmed"] or r["created_at"],
            )

    def _insert(self, r: Restriction) -> None:
        self.db.execute(
            "INSERT INTO restrictions (id, kind, value, lat, lng, edge_id, note, source, reported_by, created_at, client_ref,"
            " text, confirms, disputes, last_confirmed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r.id, r.kind, r.value, r.lat, r.lng, r.edge_id, r.note, r.source, r.reported_by, r.created_at, r.client_ref,
             r.text, r.confirms, r.disputes, r.last_confirmed or r.created_at),
        )
        self.db.commit()

    def _save_counts(self, r: Restriction) -> None:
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
                    self.log(reported_by, "hazard_confirm", {"restriction": r.id, "kind": kind, "confirms": r.confirms})
                    return r, False
            rid = f"D{len([r for r in self.restrictions.values() if r.source == 'driver']) + 1}-{uuid.uuid4().hex[:4]}"
            now = time.time()
            r = Restriction(
                rid, kind, value, lat, lng, geo.nearest_edge(lat, lng), note, "driver", reported_by, now, client_ref,
                text=text, confirms=1, disputes=0, last_confirmed=now,
            )
            self._insert(r)
            self.restrictions[rid] = r
            self.log(reported_by, "hazard_report", {"restriction": rid, "kind": kind, "value": value})
            return r, True

    def vote(self, rid: str, truck_id: str | None, still_there: bool) -> Restriction | None:
        """A driver says a reported hazard is still there (confirm) or gone (dispute)."""
        with self.lock:
            r = self.restrictions.get(rid)
            if r is None or r.source == "seed" and False:
                return None
            if still_there:
                r.confirms += 1
                r.last_confirmed = time.time()
            else:
                r.disputes += 1
            self._save_counts(r)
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
            for tid in self.trucks:
                self.trucks[tid] = LiveTruck(TRUCKS[tid])
                self.trucks[tid].route = self.plan(tid)

    # ─── routing ──────────────────────────────────────────────────────

    def plan(self, truck_id: str) -> Route | None:
        t = TRUCKS[truck_id]
        return geo.shortest_route(geo.START, geo.END, t, self.list_restrictions())

    def restrictions_on_route(self, truck_id: str, ahead_only: bool = True) -> list[tuple[Restriction, float]]:
        """Restrictions on the truck's current route, with km from the truck, nearest first."""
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
            return sorted(out, key=lambda x: x[1])

    def blocking_ahead(self, truck_id: str) -> list[tuple[Restriction, float]]:
        t = TRUCKS[truck_id]
        return [(r, d) for r, d in self.restrictions_on_route(truck_id) if r.blocks(t)]

    def reroute(self, truck_id: str) -> dict:
        """Replan from where the truck is now, around everything it cannot pass.

        Returns a summary: the old and new route, and which restrictions forced it.
        """
        with self.lock:
            lt = self.trucks[truck_id]
            t = lt.truck
            blockers = [r for r, _ in self.blocking_ahead(truck_id)]
            old = lt.route
            restrictions = self.list_restrictions()
            if old is None or lt.status in ("idle", "arrived") or lt.km <= 0.01:
                new = geo.shortest_route(geo.START, geo.END, t, restrictions)
                head_used = False
            else:
                eid, k0, k1 = old.edge_at(lt.km)
                e = EDGES[eid]
                # Which end of the current edge are we heading to?
                end_pos = old.position_at(k1)
                fwd_end = e.b if geo.haversine_km(end_pos, NODES[e.b].pos) < geo.haversine_km(end_pos, NODES[e.a].pos) else e.a
                back_end = e.a if fwd_end == e.b else e.b
                cur = old.position_at(lt.km)
                edge_blocked = any(r.edge_id == eid for r in blockers)
                candidates = []
                # Carry on to the end of this edge, then replan.
                if not edge_blocked:
                    idx = [i for i, k in enumerate(old.cum_km) if lt.km < k <= k1 + 1e-9]
                    head = [cur] + [old.points[i] for i in idx]
                    steps = geo.shortest_steps(fwd_end, geo.END, t, restrictions)
                    if steps is not None:
                        candidates.append(geo.build_route(steps, head, eid))
                # Turn back to the start of this edge, then replan (only if we must).
                if not candidates:
                    idx = [i for i, k in enumerate(old.cum_km) if k0 - 1e-9 <= k < lt.km]
                    head = [cur] + [old.points[i] for i in reversed(idx)]
                    steps = geo.shortest_steps(back_end, geo.END, t, restrictions)
                    if steps is not None:
                        candidates.append(geo.build_route(steps, head, eid))
                new = min(candidates, key=lambda r: r.hours) if candidates else None
                head_used = True
            if new is None:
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
                    "km": round(new.km, 1),
                    "minutes": round(new.hours * 60),
                    "added_minutes": round((new.hours - (old.hours if old else new.hours)) * 60) if old else 0,
                }
                if lt.status == "held":
                    lt.status = "driving"
                # Clear "blocked" alerts so a new blocker can be announced.
                lt.alerted = {a for a in lt.alerted if not a.startswith("blocked:")}
            lt.last_reroute = summary
            if blockers:
                self.log(truck_id, "reroute", summary)
            return summary

    # ─── trips and simulation ─────────────────────────────────────────

    def start_trip(self, truck_id: str) -> LiveTruck:
        with self.lock:
            lt = self.trucks[truck_id]
            if lt.status in ("idle", "arrived"):
                lt.route = self.plan(truck_id)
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
                self.log(truck_id, "trip_start", {"roads": lt.route.roads if lt.route else []})
            if lt.status != "held":
                lt.status = "driving"
            return lt

    def pause(self, truck_id: str, paused: bool) -> None:
        with self.lock:
            lt = self.trucks[truck_id]
            if paused and lt.status == "driving":
                lt.status = "paused"
            elif not paused and lt.status == "paused":
                lt.status = "driving"

    def _alert(self, lt: LiveTruck, type_: str, rid: str | None, text: str) -> None:
        self._alert_seq += 1
        lt.alerts.append(Alert(self._alert_seq, type_, rid, text, time.time()))
        del lt.alerts[:-30]

    def tick(self, dt: float) -> None:
        with self.lock:
            for lt in self.trucks.values():
                if lt.status != "driving" or lt.route is None:
                    continue
                speed = self._speed_at(lt)
                step = speed * dt * self.sim_factor / 3600.0
                # Hold short of anything this truck cannot pass.
                for r, d in self.blocking_ahead(lt.truck.id):
                    key = f"blocked:{r.id}"
                    if key not in lt.alerted:
                        lt.alerted.add(key)
                        self._alert(lt, "blocked", r.id, f"{KIND_LABEL_EN.get(r.kind, r.kind)} ahead blocks this truck")
                        lt.warnings += 1
                        self.log(lt.truck.id, "restriction_alert", {"restriction": r.id, "km_ahead": round(d, 1)})
                    if d - step < 0.4:
                        step = max(0.0, d - 0.4)
                        if lt.status != "held":
                            lt.status = "held"
                            self._alert(lt, "held", r.id, "stopped before a restriction this truck cannot pass")
                for r, d in self.restrictions_on_route(lt.truck.id):
                    key = f"approach:{r.id}"
                    if r.reported_by == lt.truck.id:
                        continue
                    if not r.blocks(lt.truck) and d <= APPROACH_KM and key not in lt.alerted:
                        lt.alerted.add(key)
                        self._alert(lt, "approach", r.id, f"{KIND_LABEL_EN.get(r.kind, r.kind)} in {d:.1f} km")
                lt.km = min(lt.route.km, lt.km + step)
                if lt.km >= lt.route.km - 1e-6:
                    self._finish(lt)

    def _speed_at(self, lt: LiveTruck) -> float:
        span = lt.route.edge_at(lt.km) if lt.route else None
        return EDGES[span[0]].speed_kmh if span else 40.0

    def _finish(self, lt: LiveTruck) -> None:
        lt.status = "arrived"
        lt.trip_km += lt.km
        self._alert(lt, "arrived", None, "arrived at Manesar")
        if lt.trip_id:
            self.db.execute(
                "UPDATE trips SET ended=?, km=?, warnings=?, roads=?, status='done' WHERE id=?",
                (time.time(), round(lt.trip_km, 1), lt.warnings, json.dumps(lt.route.roads if lt.route else []), lt.trip_id),
            )
            self.db.commit()
        self.log(lt.truck.id, "trip_end", {"km": round(lt.trip_km, 1)})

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
                "lang": t.lang,
                "status": lt.status,
                "lat": lat,
                "lng": lng,
                "km": round(lt.km, 2),
                "remaining_km": round(remaining, 1),
                "route": lt.route.as_dict() if lt.route else None,
                "alerts": [a.__dict__ for a in lt.alerts if a.seq > after_alert],
                "last_reroute": lt.last_reroute,
            }

    def _nav(self, lt: LiveTruck) -> dict:
        """What a driver needs at a glance: the road they are on, the next change of road,
        the next few reports ahead, and an ETA."""
        out: dict = {"road": None, "then": None, "ahead": [], "eta_min": None}
        r = lt.route
        if r is None:
            return out
        span = r.edge_at(lt.km)
        if span:
            out["road"] = EDGES[span[0]].road
            for eid, k0, k1 in r.spans:
                if k0 >= span[2] - 1e-6 and EDGES[eid].road != out["road"]:
                    out["then"] = {"road": EDGES[eid].road, "km": round(max(0.0, k0 - lt.km), 1)}
                    break
        remaining = max(0.0, r.km - lt.km)
        out["eta_min"] = round(r.hours * 60 * (remaining / r.km)) if r.km else 0
        for rest, d in self.restrictions_on_route(lt.truck.id)[:3]:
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
                }
            )
        return out

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "trucks": {tid: self.truck_view(tid, after_alert=10**9) for tid in self.trucks},
                "restrictions": [r.as_dict() for r in self.restrictions.values() if r.active],
                "sim_factor": self.sim_factor,
            }
