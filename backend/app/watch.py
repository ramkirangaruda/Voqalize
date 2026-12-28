"""Stops and advice: what the fleet owner wants to know while a truck is on a trip.

1. **Stops.** From the stream of positions (real phone GPS, or the simulator's clock), notice
   when a truck stands still for a while (``min_stop_min``, within ``stop_radius_m``), say what
   it stopped next to (app/pois.py: bar or liquor shop, fuel, dhaba, rest area, repair, toll,
   or unknown), and whether the stop was planned (the trip's start or end, a rest stop the
   co-pilot suggested, held before a restriction). Every stop is saved.
2. **Advice.** Track each piece of advice the co-pilot gives (app/advice.py: take a break,
   slow down, keep off a restricted road, follow the route) and decide from the GPS whether
   the driver followed it.
3. **Owner alerts.** By the owner's rules (app/owner.py): a stop near a bar or liquor shop, a
   long unplanned stop, and advice the driver did not follow.

Fairness, built in rather than added on:

- A stop is "near" a place, never "at" it, and every message says nearby is not proof.
  The closest place is always named too (a liquor shop 70 m away from the fuel station the
  truck is parked at reads very differently).
- Crawling traffic is not a stop: if the truck kept creeping forward during the "stop", it is
  recorded as slow traffic and no bar or long-stop alert is sent.
- A place lookup that has not happened yet says "unknown place", not "nothing there".
- Driving past a restriction when no other route existed is not "ignoring" the advice.
- Only stops during a trip are watched. The owner can mark any stop as explained.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field

from loguru import logger

from . import advice as adv
from . import geo
from .owner import OwnerDesk, fmt_min
from .pois import CATEGORY_LABEL, SAMPLE, PoiFetcher, PoiIndex, dist_m, tiles_around

SLOW_MS = 1.4  # 5 km/h: slower than this is standing (GPS speed jitters around 0-1 m/s)
MOVING_MS = 4.0  # 14 km/h: clearly driving off
GAP_KEEP_S = 1800.0  # a silent phone that reappears in the same place was parked all along
PLANNED_M = 300.0  # this close to the trip's start or end, a stop is planned
NEAR_PLACE_M = 150.0  # places listed as "nearby"
AT_PLACE_M = 100.0  # the closest place within this is "where it stopped"
SUGGEST_AHEAD_KM = 20.0
ROUTE_LEFT_COOLDOWN_S = 600.0
SPEED_COOLDOWN_S = 600.0
NOTICE_REPEAT_S = 1800.0  # the same kind of "advice not followed" reaches the owner at most this often per truck
NOT_PROOF = "Being near a place is not proof of going in."


@dataclass
class Candidate:
    t0: float  # the truck's clock when it first stood still
    wall0: float
    lat: float
    lng: float
    first: tuple[float, float]
    last_in: float
    n: int = 1
    out: int = 0
    max_disp_m: float = 0.0
    confirmed: bool = False
    stop_id: str | None = None

    def duration(self) -> float:
        return max(0.0, self.last_in - self.t0)


@dataclass
class TruckWatch:
    last_t: float | None = None
    last_pos: tuple[float, float] | None = None
    cand: Candidate | None = None
    drive_s: float = 0.0  # driving since the last real rest
    over_since: float | None = None
    max_kmh: float = 0.0
    last_speed_advice: float = -1e12
    last_rest_advice: float = -1e12
    last_route_left: float = -1e12
    advice: list[adv.Advice] = field(default_factory=list)  # this trip's advice
    last_notice: dict = field(default_factory=dict)  # advice kind -> truck clock of the last owner alert
    sim_clock: float = 0.0


def step_stop(tw: TruckWatch, lat: float, lng: float, t: float, wall: float, speed: float | None,
              acc: float | None, radius_m: float, min_dwell_s: float) -> list[tuple[str, Candidate]]:
    """Feed one position. Returns ("confirm", c) once a stop has lasted ``min_dwell_s``, and
    ("end", c) when a confirmed stop ends. Pure apart from ``tw``."""
    events: list[tuple[str, Candidate]] = []
    here = (lat, lng)
    dt = (t - tw.last_t) if tw.last_t is not None else 0.0
    moved = dist_m(tw.last_pos, here) if tw.last_pos else 0.0
    if speed is None:
        slow = dt > 0 and moved / dt < SLOW_MS
    else:
        slow = speed < SLOW_MS
    tol = radius_m + min(acc or 10.0, 40.0)
    c = tw.cand
    if c is not None:
        d = dist_m((c.lat, c.lng), here)
        gap_parked = dt > 60 and d <= tol and dt <= GAP_KEEP_S
        if d <= tol and (slow or d <= radius_m * 0.5 or gap_parked):
            c.out = 0
            if slow or gap_parked:
                w = min(c.n, 30)  # running mean that still follows a slow creep
                c.lat = (c.lat * w + lat) / (w + 1)
                c.lng = (c.lng * w + lng) / (w + 1)
                c.n += 1
            c.max_disp_m = max(c.max_disp_m, dist_m(c.first, here))
            c.last_in = t
            if not c.confirmed and c.duration() >= min_dwell_s:
                c.confirmed = True
                events.append(("confirm", c))
        else:
            c.out += 1
            if c.out >= 2 or (speed or 0.0) >= MOVING_MS or d > tol * 3 or dt > GAP_KEEP_S:
                if c.confirmed:
                    events.append(("end", c))
                tw.cand = c = None
    if tw.cand is None and slow:
        tw.cand = Candidate(t, wall, lat, lng, here, t)
    tw.last_t, tw.last_pos = t, here
    return events


def is_crawl(c: Candidate, radius_m: float) -> bool:
    """Did the truck keep inching forward (a jam or a queue), rather than park?"""
    return c.max_disp_m > radius_m * 1.5


class Watch:
    def __init__(self, store) -> None:
        self.store = store
        self.db = store.db
        self.owner = OwnerDesk(self.db)
        self.index = PoiIndex()
        if geo.DATASET == "demo":
            self.index.add(SAMPLE)
        self.fetcher = PoiFetcher(self.db, self.index, on_tile=self._tile_arrived)
        self.state: dict[str, TruckWatch] = {}
        self.stops: dict[str, dict] = {}  # recent stops by id (open ones, and the last few closed)
        try:  # stops left open by a server that stopped: we do not know when they ended
            self.db.execute("UPDATE stops SET status='closed', planned_reason=planned_reason || ' (end not seen: server restarted)' WHERE status='open'")
            self.db.commit()
        except Exception as exc:
            logger.warning("stops table not readable: {}", exc)

    @property
    def rules(self) -> dict:
        return self.owner.rules

    def tw(self, truck_id: str) -> TruckWatch:
        return self.state.setdefault(truck_id, TruckWatch())

    def start(self) -> None:
        self.fetcher.start()

    def stop(self) -> None:
        self.fetcher.stop()

    # ─── trips ────────────────────────────────────────────────────────

    def trip_started(self, lt) -> None:
        self.state[lt.truck.id] = TruckWatch()
        if lt.route is not None:
            self.fetcher.along(lt.route.points)

    def route_changed(self, lt) -> None:
        if lt.route is not None:
            self.fetcher.along(lt.route.points)

    def trip_ended(self, lt) -> None:
        tw = self.state.get(lt.truck.id)
        if tw is None:
            return
        if tw.cand is not None and tw.cand.confirmed:
            self._stop_ended(lt, tw.cand)
        now = time.time()
        for a in tw.advice:
            if a.status != "open":
                continue
            if a.kind == "avoid":
                self._resolve(a, "followed", "did not drive past it before the trip ended", now)
            else:
                self._resolve(a, "expired", "trip ended before it could be checked", now)
        self.state[lt.truck.id] = TruckWatch()

    # ─── positions ────────────────────────────────────────────────────

    def observe_sim(self, lt, sim_dt: float) -> None:
        """A simulated truck moved (or stood) for ``sim_dt`` seconds of simulated time."""
        tw = self.tw(lt.truck.id)
        tw.sim_clock += sim_dt
        lat, lng = lt.position()
        speed = 0.0 if lt.status != "driving" else self.store._speed_at(lt) / 3.6
        self.observe(lt, lat, lng, tw.sim_clock, time.time(), speed, 5.0)

    def observe(self, lt, lat: float, lng: float, t: float, wall: float, speed: float | None, acc: float | None) -> None:
        """One position of a truck on a trip. ``t`` is the truck's own clock (GPS time)."""
        r = self.rules
        tw = self.tw(lt.truck.id)
        dt = (t - tw.last_t) if tw.last_t is not None else 0.0
        if dt < 0:
            return
        was_stopped = tw.cand is not None and tw.cand.confirmed
        for kind, c in step_stop(tw, lat, lng, t, wall, speed, acc, r["stop_radius_m"], r["min_stop_min"] * 60):
            if kind == "confirm":
                self._stop_confirmed(lt, c)
            else:
                self._stop_ended(lt, c)
        c = tw.cand
        stopped = c is not None and c.confirmed
        if not (was_stopped and stopped):
            tw.drive_s += min(max(dt, 0.0), 300.0)
        if stopped:
            self._stop_tick(lt, tw, c)
        self._check_rest(lt, tw, t, lat, lng, stopped)
        self._check_speed(lt, tw, t, lat, lng, speed)
        self._check_avoid(lt, tw, t, lat, lng, speed, acc)

    # ─── stops ────────────────────────────────────────────────────────

    def classify(self, lat: float, lng: float) -> dict:
        r = self.rules
        near = self.index.near(lat, lng, max(NEAR_PLACE_M, r["alcohol_radius_m"]))
        at = next(((p, d) for p, d in near if d <= AT_PLACE_M), None)
        alcohol = next(((p, d) for p, d in near if p.category == "alcohol" and d <= r["alcohol_radius_m"]), None)
        known = self.index.covered(lat, lng, NEAR_PLACE_M) or any(p.source == "sample" for p, _ in near)
        return {
            "category": at[0].category if at else "unknown",
            "place_name": at[0].name if at else "",
            "place_kind": at[0].kind if at else "",
            "place_dist_m": round(at[1]) if at else None,
            "alcohol": alcohol[0].as_dict(alcohol[1]) if alcohol else None,
            "nearby": [p.as_dict(d) for p, d in near if d <= NEAR_PLACE_M][:6],
            "places_known": bool(known),
        }

    def _planned(self, lt, lat: float, lng: float) -> str:
        here = (lat, lng)
        if lt.origin is not None and dist_m(here, (lt.origin.lat, lt.origin.lng)) <= PLANNED_M:
            return "trip start"
        if lt.dest is not None and dist_m(here, (lt.dest.lat, lt.dest.lng)) <= PLANNED_M:
            return "destination"
        if lt.status == "held":
            return "held before a restriction"
        for a in self.tw(lt.truck.id).advice:
            sug = a.detail.get("suggest") if a.kind == "rest" else None
            if sug and dist_m(here, (sug["lat"], sug["lng"])) <= NEAR_PLACE_M:
                return "rest stop Saathi suggested"
        return ""

    def _stop_confirmed(self, lt, c: Candidate) -> None:
        r = self.rules
        c.stop_id = "P" + uuid.uuid4().hex[:8]
        cls = self.classify(c.lat, c.lng)
        planned = self._planned(lt, c.lat, c.lng)
        crawl = is_crawl(c, r["stop_radius_m"])
        rec = {
            "id": c.stop_id, "truck_id": lt.truck.id, "trip_id": lt.trip_id, "driver": lt.truck.driver,
            "plate": lt.truck.plate, "lat": c.lat, "lng": c.lng, "started_at": c.wall0, "ended_at": None,
            "duration_s": c.duration(), "planned": bool(planned), "planned_reason": planned or ("slow traffic" if crawl else ""),
            "status": "open", "notified": [], "review": "", "review_note": "", "source": lt.source,
            "crawl": crawl, **cls,
        }
        self.stops[c.stop_id] = rec
        self._trim_stops()
        self.db.execute(
            "INSERT INTO stops (id, truck_id, trip_id, driver, lat, lng, started_at, duration_s, category, place_name, place_kind,"
            " place_dist_m, alcohol_dist_m, nearby, places_known, planned, planned_reason, status, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rec["id"], rec["truck_id"], rec["trip_id"], rec["driver"], rec["lat"], rec["lng"], rec["started_at"], rec["duration_s"],
             rec["category"], rec["place_name"], rec["place_kind"], rec["place_dist_m"], (rec["alcohol"] or {}).get("dist_m"),
             json.dumps({"nearby": rec["nearby"], "alcohol": rec["alcohol"], "crawl": crawl}), int(rec["places_known"]),
             int(bool(planned)), rec["planned_reason"], "open", rec["source"]),
        )
        self.db.commit()
        if not rec["places_known"]:
            self.fetcher.urgent(c.lat, c.lng, NEAR_PLACE_M)
        self._maybe_alcohol_notice(lt, rec)

    def _stop_tick(self, lt, tw: TruckWatch, c: Candidate) -> None:
        r = self.rules
        rec = self.stops.get(c.stop_id or "")
        if rec is None:
            return
        rec["duration_s"] = c.duration()
        if c.duration() >= r["rest_counts_min"] * 60:
            tw.drive_s = 0.0
            for a in tw.advice:
                if a.kind == "rest" and a.status == "open":
                    sug = a.detail.get("suggest")
                    at_sug = sug is not None and dist_m((c.lat, c.lng), (sug["lat"], sug["lng"])) <= NEAR_PLACE_M
                    where = "at the suggested place" if at_sug else (
                        f"near {rec['place_name'] or CATEGORY_LABEL.get(rec['category'], 'an unknown place')}" if rec["category"] != "unknown" else "at a place not on the map")
                    a.detail["stop_id"] = rec["id"]
                    self._resolve(a, "followed", f"stopped {fmt_min(c.duration())} {where}", time.time())
        crawl = is_crawl(c, r["stop_radius_m"])
        if crawl and not rec["crawl"]:
            rec["crawl"] = True
            if not rec["planned"]:
                rec["planned_reason"] = "slow traffic"
        if (r["notify_long_stop"] and not rec["planned"] and not rec["crawl"] and "long" not in rec["notified"]
                and "alcohol" not in rec["notified"] and c.duration() >= r["long_stop_min"] * 60
                and rec["category"] not in ("rest", "toll")):
            rec["notified"].append("long")
            self._save_notified(rec)
            where = self._where(rec)
            self.owner.notify(
                lt.truck.id, "stop_long", "medium",
                f"{lt.truck.id} has stopped {fmt_min(c.duration())}, unplanned",
                f"{lt.truck.driver} ({lt.truck.plate}) has been standing {fmt_min(c.duration())} {where}. "
                f"Not the trip's start or end, and not a stop Saathi suggested.{self._trip_line(lt)}",
                rec["id"], self._stop_detail(rec),
            )

    def _stop_ended(self, lt, c: Candidate) -> None:
        rec = self.stops.get(c.stop_id or "")
        if rec is None:
            return
        rec.update(status="closed", ended_at=rec["started_at"] + c.duration(), duration_s=c.duration())
        self.db.execute("UPDATE stops SET status='closed', ended_at=?, duration_s=?, planned_reason=? WHERE id=?",
                        (rec["ended_at"], rec["duration_s"], rec["planned_reason"], rec["id"]))
        self.db.commit()
        if "alcohol" in rec["notified"] and self.rules["notify_alcohol_end"]:
            a = rec["alcohol"] or {}
            rec["notified"].append("alcohol_end")
            self._save_notified(rec)
            self.owner.notify(
                lt.truck.id, "stop_alcohol_end", "info",
                f"{lt.truck.id} moved on after {fmt_min(c.duration())}",
                f"{lt.truck.driver} ({lt.truck.plate}) left the stop near {a.get('name') or a.get('kind', 'the bar or liquor shop')} "
                f"after {fmt_min(c.duration())} in all.",
                rec["id"], self._stop_detail(rec),
            )

    def _maybe_alcohol_notice(self, lt, rec: dict, late: bool = False) -> None:
        r = self.rules
        a = rec.get("alcohol")
        if not a or not r["notify_alcohol"] or "alcohol" in rec["notified"] or rec["crawl"]:
            return
        if rec["planned_reason"] in ("trip start", "destination"):
            return  # the depot or the customer happens to be next to a bar: not news
        rec["notified"].append("alcohol")
        self._save_notified(rec)
        closest = rec["nearby"][0] if rec["nearby"] else None
        closest_line = ""
        if closest and closest["id"] != a["id"]:
            closest_line = f" The closest place is {closest['name'] or closest['kind']} ({closest['kind']}, {closest['dist_m']} m)."
        sug = next((x.detail.get("suggest") for x in reversed(self.tw(lt.truck.id).advice) if x.kind == "rest" and x.detail.get("suggest")), None)
        sug_line = f" Saathi had suggested a break at {sug.get('name') or sug.get('kind')}." if sug else ""
        src = "sample data" if a.get("source") == "sample" else "OpenStreetMap"
        status = "stopped" if rec["status"] == "closed" else "has been stopped"
        self.owner.notify(
            lt.truck.id, "stop_alcohol", "high",
            f"{lt.truck.id} stopped near a {a['kind']}",
            f"{lt.truck.driver} ({lt.truck.plate}) {status} {fmt_min(rec['duration_s'])}, {a['dist_m']} m from "
            f"{a['name'] or 'a ' + a['kind']} ({a['kind']}, {src}).{closest_line}{sug_line}{self._trip_line(lt)}"
            f"{' Found after the map lookup finished.' if late else ''} {NOT_PROOF}",
            rec["id"], self._stop_detail(rec),
        )

    def _tile_arrived(self, tile: str) -> None:
        """A map square arrived: look again at the stops that were waiting for it."""
        with self.store.lock:
            for rec in list(self.stops.values()):
                if rec["places_known"] or tile not in tiles_around(rec["lat"], rec["lng"], NEAR_PLACE_M):
                    continue
                rec.update(self.classify(rec["lat"], rec["lng"]))
                self.db.execute(
                    "UPDATE stops SET category=?, place_name=?, place_kind=?, place_dist_m=?, alcohol_dist_m=?, nearby=?, places_known=? WHERE id=?",
                    (rec["category"], rec["place_name"], rec["place_kind"], rec["place_dist_m"], (rec["alcohol"] or {}).get("dist_m"),
                     json.dumps({"nearby": rec["nearby"], "alcohol": rec["alcohol"], "crawl": rec["crawl"]}), int(rec["places_known"]), rec["id"]),
                )
                self.db.commit()
                lt = self.store.trucks.get(rec["truck_id"])
                if lt is not None and time.time() - (rec["ended_at"] or time.time()) < 3600:
                    self._maybe_alcohol_notice(lt, rec, late=True)

    def _save_notified(self, rec: dict) -> None:
        self.db.execute("UPDATE stops SET notified=? WHERE id=?", (",".join(rec["notified"]), rec["id"]))
        self.db.commit()

    def _trim_stops(self) -> None:
        closed = [k for k, v in self.stops.items() if v["status"] == "closed"]
        for k in closed[:-50]:
            del self.stops[k]

    def _where(self, rec: dict) -> str:
        if rec["category"] != "unknown":
            return f"at {rec['place_name'] or 'a ' + rec['place_kind']} ({rec['place_kind']}, {rec['place_dist_m']} m)"
        from .copilot import nearest_place

        near = nearest_place(rec["lat"], rec["lng"])
        near = near.split(":", 1)[-1] if near else ""
        what = "at a place not on the map" if rec["places_known"] else "at a place we have not looked up yet"
        return f"{what}{', near ' + near if near else ''}"

    def _trip_line(self, lt) -> str:
        return f" Trip to {lt.dest.name}." if lt.dest is not None else ""

    def _stop_detail(self, rec: dict) -> dict:
        return {k: rec.get(k) for k in ("lat", "lng", "category", "place_name", "place_kind", "place_dist_m", "alcohol",
                                        "nearby", "planned_reason", "duration_s", "started_at", "places_known")}

    # ─── advice ───────────────────────────────────────────────────────

    def _give(self, lt, kind: str, reason: str, t: float, lat: float, lng: float, detail: dict, speak: bool) -> adv.Advice:
        a = adv.Advice(adv.Advice.new_id(), lt.truck.id, lt.trip_id, kind, reason, t, time.time(), lat, lng, detail)
        self.tw(lt.truck.id).advice.append(a)
        self.db.execute(
            "INSERT INTO advice (id, truck_id, trip_id, driver, kind, reason, text, detail, lat, lng, issued_at, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (a.id, a.truck_id, a.trip_id, lt.truck.driver, kind, reason, adv.owner_text(a), json.dumps(detail), lat, lng, a.issued_at, "open"),
        )
        self.db.commit()
        if speak:
            self.store._alert(lt, "advice", a.id, adv.driver_text(a, "en"))
        return a

    def _resolve(self, a: adv.Advice, status: str, outcome: str, now: float) -> None:
        a.status, a.outcome = status, outcome
        self.db.execute("UPDATE advice SET status=?, outcome=?, resolved_at=?, detail=? WHERE id=?",
                        (status, outcome, now, json.dumps(a.detail), a.id))
        self.db.commit()
        if status != "ignored":
            return
        if not self.rules.get(f"notify_ignored_{a.kind}", False):
            return
        lt = self.store.trucks.get(a.truck_id)
        if lt is None:
            return
        tw = self.tw(a.truck_id)
        # Repeats (a driver who keeps speeding) are saved and shown on the fleet page, but
        # pushed only once per half hour, so one bad stretch is one alert, not ten.
        if a.clock - tw.last_notice.get(a.kind, -1e12) < NOTICE_REPEAT_S:
            return
        tw.last_notice[a.kind] = a.clock
        title = {
            "rest": f"{a.truck_id} did not take the break Saathi asked for",
            "speed": f"{a.truck_id} kept over the speed limit",
            "avoid": f"{a.truck_id} drove past a restriction Saathi routed around",
            "route": f"{a.truck_id} left the suggested route",
        }.get(a.kind, f"{a.truck_id} ignored advice")
        caveat = {
            "avoid": " GPS can put a truck on a flyover or a parallel road; check the place before acting.",
            "route": " Drivers leave a route for good reasons too (a closed road, a known shortcut).",
        }.get(a.kind, "")
        self.owner.notify(
            a.truck_id, "advice_ignored", "high" if a.kind in ("rest", "avoid") else "medium", title,
            f"{lt.truck.driver} ({lt.truck.plate}): {adv.owner_text(a)}. What happened: {outcome}.{caveat}",
            a.id, {"kind": a.kind, "reason": a.reason, "lat": a.lat, "lng": a.lng, **a.detail},
        )

    def open_advice(self, truck_id: str, kind: str) -> adv.Advice | None:
        return next((a for a in self.tw(truck_id).advice if a.kind == kind and a.status == "open"), None)

    def suggest_stop(self, lt) -> dict | None:
        """A safe place to rest ahead on the route: a rest area, a fuel station or a dhaba
        (never a bar), preferring the first two, within ``SUGGEST_AHEAD_KM``."""
        rt = lt.route
        if rt is None or lt.status not in ("driving", "paused", "held"):
            return None
        best: tuple[float, dict] | None = None
        k = lt.km + 0.5
        penalty = {"rest": 0.0, "fuel": 1.0, "food": 2.0}
        while k <= min(rt.km, lt.km + SUGGEST_AHEAD_KM):
            lat, lng = rt.position_at(k)
            for p, d in self.index.near(lat, lng, 300.0):
                if p.category in penalty:
                    score = (k - lt.km) + penalty[p.category]
                    if best is None or score < best[0]:
                        best = (score, {**p.as_dict(d), "km": round(k - lt.km, 1)})
            if best is not None and best[0] < (k - lt.km):
                break  # nothing further on can beat it
            k += 0.5
        return best[1] if best else None

    def driver_tired(self, truck_id: str) -> adv.Advice | None:
        """The driver said they are sleepy. Recorded as rest advice; the co-pilot speaks it."""
        lt = self.store.trucks.get(truck_id)
        if lt is None or lt.status not in ("driving", "paused", "held"):
            return None
        tw = self.tw(truck_id)
        existing = self.open_advice(truck_id, "rest")
        if existing is not None:
            return existing
        lat, lng = lt.position()
        t = tw.last_t if tw.last_t is not None else 0.0
        a = self._give(lt, "rest", "driver_tired", t, lat, lng,
                       {"driving_h": round(tw.drive_s / 3600, 1), "suggest": self.suggest_stop(lt),
                        "grace_min": self.rules["rest_grace_min"] / 2}, speak=False)
        tw.last_rest_advice = t
        return a

    def _check_rest(self, lt, tw: TruckWatch, t: float, lat: float, lng: float, stopped: bool) -> None:
        r = self.rules
        open_a = self.open_advice(lt.truck.id, "rest")
        if open_a is not None:
            grace = open_a.detail.get("grace_min", r["rest_grace_min"]) * 60
            if t - open_a.clock >= grace and tw.cand is None:
                kmh = lt.live["speed"] * 3.6 if lt.live and lt.live.get("speed") is not None else None
                open_a.detail["driving_h_now"] = round(tw.drive_s / 3600, 1)
                self._resolve(open_a, "ignored",
                              f"no break of {r['rest_counts_min']:.0f} min in the {grace / 60:.0f} min after; still driving"
                              f"{f' at {kmh:.0f} km/h' if kmh else ''}, {tw.drive_s / 3600:.1f} h without a break",
                              time.time())
            return
        if stopped or tw.drive_s < r["rest_after_h"] * 3600 or t - tw.last_rest_advice < r["rest_repeat_min"] * 60:
            return
        self._give(lt, "rest", "driving_time", t, lat, lng,
                   {"driving_h": round(tw.drive_s / 3600, 1), "suggest": self.suggest_stop(lt), "grace_min": r["rest_grace_min"]},
                   speak=True)
        tw.last_rest_advice = t

    def speed_limit(self, lt) -> float:
        """The truck speed limit for the road the truck is on (owner's numbers)."""
        r = self.rules
        eid = None
        if lt.route is not None and lt.gps.status in ("on_route", "stopped"):
            span = lt.route.edge_at(lt.km)
            eid = span[0] if span else None
        eid = eid or lt.gps.edge_id
        e = geo.EDGES.get(eid) if eid else None
        if e is None:
            return r["speed_other_kmh"]
        name = (e.road or "").lower()
        highway = e.hw in ("motorway", "motorway_link", "trunk") or "expressway" in name or name.startswith("nh") or e.ref.upper().startswith("NH")
        return r["speed_highway_kmh"] if highway else r["speed_other_kmh"]

    def _check_speed(self, lt, tw: TruckWatch, t: float, lat: float, lng: float, speed: float | None) -> None:
        if speed is None or lt.source != "gps":
            return
        r = self.rules
        kmh = speed * 3.6
        limit = self.speed_limit(lt)
        over = kmh > limit + r["speed_tolerance_kmh"]
        open_a = self.open_advice(lt.truck.id, "speed")
        if open_a is not None:
            open_a.detail["max_kmh"] = round(max(open_a.detail.get("max_kmh", 0.0), kmh))
            if not over:
                self._resolve(open_a, "followed", f"slowed to {kmh:.0f} km/h after {t - open_a.clock:.0f} s", time.time())
            elif t - open_a.clock >= r["speed_grace_s"]:
                self._resolve(open_a, "ignored",
                              f"still at {kmh:.0f} km/h {t - open_a.clock:.0f} s later (top {open_a.detail['max_kmh']:.0f} km/h)",
                              time.time())
            return
        if not over:
            tw.over_since = None
            return
        tw.over_since = tw.over_since if tw.over_since is not None else t
        if t - tw.over_since >= r["speed_after_s"] and t - tw.last_speed_advice >= SPEED_COOLDOWN_S:
            tw.last_speed_advice = t
            self._give(lt, "speed", "over_limit", t, lat, lng,
                       {"limit_kmh": limit, "speed_kmh": round(kmh), "max_kmh": round(kmh)}, speak=True)

    def restriction_ahead(self, lt, restriction) -> None:
        """The co-pilot told this truck a restriction ahead blocks it (and reroutes)."""
        tw = self.tw(lt.truck.id)
        if any(a.kind == "avoid" and a.detail.get("restriction_id") == restriction.id for a in tw.advice):
            return
        from .store import KIND_LABEL_EN

        lat, lng = lt.position()
        self._give(lt, "avoid", "restriction", tw.last_t or 0.0, lat, lng,
                   {"restriction_id": restriction.id, "label": KIND_LABEL_EN.get(restriction.kind, restriction.kind),
                    "value": restriction.value, "r_lat": restriction.lat, "r_lng": restriction.lng}, speak=False)

    def _check_avoid(self, lt, tw: TruckWatch, t: float, lat: float, lng: float, speed: float | None, acc: float | None) -> None:
        if lt.source != "gps":
            return
        for a in tw.advice:
            if a.kind != "avoid" or a.status != "open":
                continue
            d = dist_m((lat, lng), (a.detail["r_lat"], a.detail["r_lng"]))
            if d > 40.0 + min(acc or 10.0, 30.0) or (speed is not None and speed < 2.0):
                continue
            r = self.store.restrictions.get(a.detail["restriction_id"])
            still_on_route = r is not None and any(x.id == r.id for x, _ in self.store.restrictions_on_route(lt.truck.id, ahead_only=False))
            if still_on_route:
                self._resolve(a, "expired", f"drove past it ({d:.0f} m) on the planned route: no other route was found", time.time())
            else:
                self._resolve(a, "ignored", f"GPS shows the truck drove past it ({d:.0f} m away) after the reroute", time.time())

    def left_route(self, lt, lat: float, lng: float) -> None:
        tw = self.tw(lt.truck.id)
        t = tw.last_t or 0.0
        if t - tw.last_route_left < ROUTE_LEFT_COOLDOWN_S:
            return
        tw.last_route_left = t
        from .copilot import nearest_place

        near = (nearest_place(lat, lng) or "").split(":", 1)[-1]
        a = self._give(lt, "route", "left_route", t, lat, lng, {"near": near}, speak=False)
        self._resolve(a, "ignored", f"took another road{' near ' + near if near else ''}; Saathi replanned from there", time.time())

    # ─── views ────────────────────────────────────────────────────────

    def stops_view(self, truck: str | None = None, limit: int = 50, days: float = 7) -> list[dict]:
        since = time.time() - days * 86400
        q = "SELECT * FROM stops WHERE started_at >= ?" + (" AND truck_id = ?" if truck else "") + " ORDER BY started_at DESC LIMIT ?"
        rows = self.db.execute(q, (since, truck, limit) if truck else (since, limit)).fetchall()
        out = []
        for r in rows:
            extra = json.loads(r["nearby"] or "{}")
            live = self.stops.get(r["id"])
            out.append({
                "id": r["id"], "truck_id": r["truck_id"], "driver": r["driver"], "lat": r["lat"], "lng": r["lng"],
                "started_at": r["started_at"], "ended_at": r["ended_at"],
                "duration_s": live["duration_s"] if live else r["duration_s"], "status": r["status"],
                "category": r["category"], "place_name": r["place_name"], "place_kind": r["place_kind"], "place_dist_m": r["place_dist_m"],
                "alcohol": extra.get("alcohol"), "nearby": extra.get("nearby", []), "crawl": bool(extra.get("crawl")),
                "places_known": bool(r["places_known"]), "planned": bool(r["planned"]), "planned_reason": r["planned_reason"],
                "notified": [x for x in (r["notified"] or "").split(",") if x], "review": r["review"], "review_note": r["review_note"],
                "source": r["source"],
            })
        return out

    def advice_view(self, truck: str | None = None, limit: int = 50, days: float = 7) -> list[dict]:
        since = time.time() - days * 86400
        q = "SELECT * FROM advice WHERE issued_at >= ?" + (" AND truck_id = ?" if truck else "") + " ORDER BY issued_at DESC LIMIT ?"
        rows = self.db.execute(q, (since, truck, limit) if truck else (since, limit)).fetchall()
        return [{k: r[k] for k in ("id", "truck_id", "driver", "kind", "reason", "text", "issued_at", "resolved_at", "status", "outcome", "lat", "lng")}
                | {"detail": json.loads(r["detail"] or "{}")} for r in rows]

    def summary(self, days: float = 7) -> dict:
        since = time.time() - days * 86400
        per: dict[str, dict] = {}
        for r in self.db.execute("SELECT truck_id, category, alcohol_dist_m, planned, duration_s, nearby FROM stops WHERE started_at >= ?", (since,)).fetchall():
            p = per.setdefault(r["truck_id"], {"stops": 0, "near_alcohol": 0, "unplanned": 0, "stopped_min": 0, "advice": 0, "followed": 0, "ignored": 0})
            p["stops"] += 1
            p["stopped_min"] += round((r["duration_s"] or 0) / 60)
            crawl = json.loads(r["nearby"] or "{}").get("crawl")
            if r["alcohol_dist_m"] is not None and not crawl:
                p["near_alcohol"] += 1
            if not r["planned"] and not crawl:
                p["unplanned"] += 1
        for r in self.db.execute("SELECT truck_id, status FROM advice WHERE issued_at >= ?", (since,)).fetchall():
            p = per.setdefault(r["truck_id"], {"stops": 0, "near_alcohol": 0, "unplanned": 0, "stopped_min": 0, "advice": 0, "followed": 0, "ignored": 0})
            p["advice"] += 1
            if r["status"] in ("followed", "ignored"):
                p[r["status"]] += 1
        return {"days": days, "trucks": per}

    def review(self, stop_id: str, verdict: str, note: str = "") -> dict | None:
        if verdict not in ("ok", "explained", "follow_up", ""):
            raise ValueError("verdict must be ok, explained or follow_up")
        row = self.db.execute("SELECT id FROM stops WHERE id = ?", (stop_id,)).fetchone()
        if row is None:
            return None
        self.db.execute("UPDATE stops SET review=?, review_note=?, reviewed_at=? WHERE id=?", (verdict, note[:300], time.time(), stop_id))
        self.db.commit()
        if stop_id in self.stops:
            self.stops[stop_id].update(review=verdict, review_note=note[:300])
        return {"id": stop_id, "review": verdict, "review_note": note[:300]}

    def status(self) -> dict:
        return {"places": self.fetcher.status(), "rules": self.rules, "push_phone": bool(self.owner.push_url), "pushed": self.owner.pushed}

    def reset(self) -> None:
        for t in ("stops", "advice", "owner_notices"):
            self.db.execute(f"DELETE FROM {t}")
        self.db.commit()
        self.stops.clear()
        self.state.clear()

