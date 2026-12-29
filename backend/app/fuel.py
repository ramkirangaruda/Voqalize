"""Fuel: how much a trip should take, how much it did take, and when the two disagree.

Fleet owners in India lose diesel to a few well-known tricks: fuel siphoned from a parked
truck, a pump bill for more litres than went into the tank (the driver and the pump split the
difference), a rate per litre above the pump's, the same bill sent twice, and trips padded with
side runs. This module gives the owner three things against that, all free:

1. **A fuel photo before and after each trip.** The driver photographs (or films a few seconds
   of) the fuel gauge; a free vision model suggests the level, the driver confirms it with a
   slider, and both numbers are kept with the photo, time and place (``fuelread.py``).
2. **An estimate for the trip** to the destination: litres, a band, and the cost in rupees with
   tolls, from the route's length and road types, how much it climbs (free elevation tiles,
   ``elevation.py``), the truck's load and its rated mileage, and once a few full-tank fills are
   logged, what this truck really does.
3. **A check afterwards**: expected against actually used, by the gauge photos or, much more
   precisely, from one full tank to the next (the method fleets use by hand). Clear gaps raise
   an owner alert that says what was expected, what happened, and how sure we are.

How good is it? A fuel gauge is a coarse instrument: an analogue truck gauge read to the
nearest eighth of a tank, with a float sender that is not linear and fuel sloshing on a slope,
is good to about a tenth of the tank per reading. Between two readings that is about 14 % of
the tank (about 50 litres on a 350 litre tank). Gauge checks therefore catch big losses
(siphoning a third of a tank overnight), not 20 litres. Full-tank to full-tank is good to a few
litres, so that is what the estimate learns from and what catches steady small losses.
The estimate itself is a physics-shaped model with assumed numbers (below), usually within
about 12 % of a real trip; it gets better per truck as fills are logged.
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
import statistics
import time
import uuid
from dataclasses import asdict, dataclass

from loguru import logger

from . import elevation, fuelread
from .geo import EDGES, TRUCKS, Route, Truck

# ─── the model's assumptions (each one is shown to the owner with the estimate) ─────────────

LHV_J_PER_L = 35.8e6  # energy in a litre of diesel
ENGINE_EFF = 0.36  # share of that energy reaching the wheels when climbing (engine and gearbox)
DESCENT_CREDIT = 0.5  # share of the climb energy won back going down (less throttle, coasting)
MAX_DESCENT_CREDIT = 0.15  # never more than this share of the road fuel
EMPTY_SHARE = 0.70  # an empty truck uses about 70 % of the fuel of a fully loaded one per km
IDLE_LPH = 2.0  # litres an hour idling (a heavy diesel at a dhaba or a toll queue)
IDLE_SHARE = 0.08  # share of driving time spent idling with the engine on, roughly
SPREAD = float(os.environ.get("FUEL_SPREAD", "0.12"))  # how far a real trip strays from the estimate
GAUGE_READ_ERR = 0.10  # one gauge reading is good to about a tenth of the tank
FULL_FILL_ERR = 0.02  # "fill to full" varies by about 2 % of the tank (auto shut-off vs brim)
PRICE_TOLERANCE = 0.05  # a bill's rate more than 5 % off the owner's price is pointed out

# Road speed -> how much more fuel a km takes than on an open highway (stop-and-go, gears).
SPEED_FACTORS = ((25.0, 1.30, "city crawl"), (40.0, 1.15, "slow roads"), (1e9, 1.00, "open roads"))

# NHAI toll per km by vehicle class, roughly (base rates of the 2008 fee rules times the yearly
# revisions since): an estimate the owner can change on the fleet page.
TOLL_INR_PER_KM = {"2": 5.5, "3": 6.0, "multi": 8.6}

DEFAULT_PRICE = float(os.environ.get("DIESEL_INR_PER_L", "90"))
LOADS = {"empty": 0.0, "half": 0.5, "full": 1.0}
WINDOW_S = 6 * 3600  # a gauge reading this close to a trip's start or end belongs to it
PHOTO_DAYS = int(os.environ.get("FUEL_PHOTO_DAYS", "120"))


@dataclass
class Profile:
    """What the fuel model needs to know about one truck. The owner can change any of it."""

    tank_l: float
    kerb_t: float  # empty weight
    rated_kmpl: float  # km per litre fully loaded on a highway (the truck's spec sheet figure)
    load: str = "full"  # the usual load, until the driver says otherwise at a fuel check

    def payload_max(self, gvw_t: float) -> float:
        return max(0.5, gvw_t - self.kerb_t)


# Made-up but realistic numbers for the demo trucks (like their sizes and drivers).
DEFAULT_PROFILES = {
    "T1": (350.0, 10.5),  # 31 t multi-axle
    "T2": (160.0, 5.5),  # 16 t two-axle
    "T3": (220.0, 6.5),
    "T4": (220.0, 7.0),
}


def axle_class(t: Truck) -> str:
    return "2" if t.gvw_t <= 16.5 else "3" if t.gvw_t <= 25.5 else "multi"


def frac_label(f: float | None) -> str:
    """0.62 -> '5/8'."""
    if f is None:
        return "?"
    e = round(f * 8)
    return {0: "E", 8: "F", 4: "1/2", 2: "1/4", 6: "3/4"}.get(e, f"{e}/8")


# ─── pure functions (tested on their own) ───────────────────────────────────────────────────


def estimate_route(
    route: Route,
    truck: Truck,
    prof: Profile,
    load: str = "full",
    price: float = DEFAULT_PRICE,
    toll_per_km: float | None = None,
    climb: tuple[float, float] | None = None,
    calib: dict | None = None,
    from_km: float = 0.0,
) -> dict:
    """Litres, a band, and rupees for driving ``route`` from ``from_km`` to its end."""
    load = load if load in LOADS else "full"
    pmax = prof.payload_max(truck.gvw_t)
    payload = LOADS[load] * pmax
    mass_t = prof.kerb_t + payload
    lpk = (1.0 / prof.rated_kmpl) * (EMPTY_SHARE + (1 - EMPTY_SHARE) * payload / pmax)

    road_l = 0.0
    km = 0.0
    by_kind: dict[str, float] = {}
    for eid, k0, k1 in route.spans:
        k0 = max(k0, from_km)
        if k1 <= k0:
            continue
        seg = k1 - k0
        speed = EDGES[eid].speed_kmh if eid in EDGES else 50.0
        f, kind = next((f, n) for lim, f, n in SPEED_FACTORS if speed <= lim)
        road_l += seg * lpk * f
        km += seg
        by_kind[kind] = by_kind.get(kind, 0.0) + seg
    share = km / route.km if route.km else 0.0
    hours = route.hours * share
    idle_l = hours * IDLE_SHARE * IDLE_LPH

    climb_l = credit = 0.0
    up = down = None
    if climb is not None:
        up, down = climb[0] * share, climb[1] * share
        joules = mass_t * 1000 * 9.81 / (LHV_J_PER_L * ENGINE_EFF)
        climb_l = joules * up
        credit = min(DESCENT_CREDIT * joules * down, MAX_DESCENT_CREDIT * road_l)

    raw = road_l + idle_l + climb_l - credit
    factor = (calib or {}).get("factor", 1.0)
    litres = raw * factor
    toll_rate = TOLL_INR_PER_KM[axle_class(truck)] if toll_per_km is None else toll_per_km
    toll_km = route.toll_km * share
    fuel_inr = round(litres, 1) * price  # from the litres shown, so the numbers on screen multiply out
    toll_inr = toll_km * toll_rate

    why = [
        f"{km:.0f} km: " + ", ".join(f"{v:.0f} km {k}" for k, v in sorted(by_kind.items(), key=lambda x: -x[1])),
        f"{truck.id} rated {prof.rated_kmpl:g} km/l fully loaded; {load} load "
        f"({mass_t:.1f} t) uses {lpk * 100:.1f} l per 100 km on open road",
        "climb " + (f"{up:.0f} m up, {down:.0f} m down: {climb_l - credit:+.1f} l" if up is not None else "not known (elevation not fetched)"),
        f"idling about {hours * IDLE_SHARE * 60:.0f} min at {IDLE_LPH:g} l/h: {idle_l:.1f} l",
    ]
    if calib and calib.get("fills"):
        why.append(f"learned from {calib['fills']} full-tank fills: this truck uses {calib['factor'] * 100 - 100:+.0f} % against the model")
    why.append(f"diesel ₹{price:g}/l; tolls about ₹{toll_rate:g}/km on {toll_km:.0f} km of toll road")
    return {
        "km": round(km, 1),
        "litres": round(litres, 1),
        "low": round(litres * (1 - SPREAD), 1),
        "high": round(litres * (1 + SPREAD), 1),
        "kmpl": round(km / litres, 2) if litres else None,
        "load": load,
        "mass_t": round(mass_t, 1),
        "climb_m": None if up is None else round(up),
        "descent_m": None if down is None else round(down),
        "parts": {"road": round(road_l, 1), "idle": round(idle_l, 1), "climb": round(climb_l, 1), "descent_credit": round(credit, 1)},
        "calibration": round(factor, 3),
        "price_inr_l": price,
        "fuel_inr": round(fuel_inr),
        "toll_km": round(toll_km, 1),
        "toll_inr": round(toll_inr),
        "cost_inr": round(fuel_inr + toll_inr),
        "why": why,
    }


def compare(expected_l: float, actual_l: float, model_band_l: float, measure_err_l: float) -> dict:
    """Expected against actually used. ``model_band_l``: how far a real trip can stray from the
    estimate; ``measure_err_l``: how well 'actually used' is known (gauge, or full-to-full)."""
    allowed = math.hypot(model_band_l, measure_err_l)
    excess = actual_l - expected_l
    if excess > allowed and excess >= max(10.0, 0.08 * expected_l):
        verdict = "flag"
    elif excess > 0.6 * allowed and excess >= 8.0:
        verdict = "watch"
    else:
        verdict = "ok"
    return {
        "expected_l": round(expected_l, 1),
        "actual_l": round(actual_l, 1),
        "excess_l": round(excess, 1),
        "allowed_l": round(allowed, 1),
        "verdict": verdict,
        "lower_than_expected": excess < -allowed,
    }


def learned(ratios: list[float]) -> dict:
    """The truck's own correction from full-to-full checks: median of actual/expected over the
    last fills, kept between 0.85 and 1.20 so one odd fill (or steady theft) cannot teach the
    model that a truck legitimately drinks 40 % more."""
    if len(ratios) < 3:
        return {"factor": 1.0, "fills": len(ratios), "raw": None}
    raw = statistics.median(ratios[-8:])
    return {"factor": round(min(1.20, max(0.85, raw)), 3), "fills": len(ratios), "raw": round(raw, 3)}


# ─── the fuel book: everything stored, and the checks ───────────────────────────────────────


class FuelBook:
    def __init__(self, store) -> None:
        self.store = store
        from .identity import Vault

        self.db = store.db
        self.lock = store.lock
        self.vault = Vault(os.environ.get("FACE_PHOTO_KEY"))  # photos are encrypted at rest
        self._climb: dict[str, tuple[float, float]] = {}  # route key -> (up m, down m)
        if os.environ.get("FUEL_SAMPLES", "1") != "0":
            try:
                self._seed_samples()
            except Exception as e:  # samples are a nicety; never stop the server for them
                logger.warning("fuel samples not added: {}", e)

    # ── settings ──────────────────────────────────────────────────────

    def _setting(self, key: str, default=None):
        row = self.db.execute("SELECT value FROM fuel_settings WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            return default

    def _put_setting(self, key: str, value) -> None:
        with self.lock:
            self.db.execute("DELETE FROM fuel_settings WHERE key=?", (key,))
            self.db.execute("INSERT INTO fuel_settings (key, value, updated_at) VALUES (?,?,?)", (key, json.dumps(value), time.time()))
            self.db.commit()

    def price(self) -> dict:
        p = self._setting("price", None)
        last = self.db.execute(
            "SELECT ts, price_inr_l, station FROM fuel_logs WHERE kind='refuel' AND price_inr_l IS NOT NULL AND sample=0 ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        return {
            "inr_l": float(p["inr_l"]) if p else DEFAULT_PRICE,
            "set_at": p["set_at"] if p else None,
            "source": "owner" if p else "default",
            "last_paid": {"inr_l": last["price_inr_l"], "ts": last["ts"], "station": last["station"]} if last else None,
        }

    def toll_rates(self) -> dict:
        return {**TOLL_INR_PER_KM, **(self._setting("toll_inr_km", {}) or {})}

    def profile(self, truck_id: str) -> Profile:
        t = TRUCKS[truck_id]
        tank, kerb = DEFAULT_PROFILES.get(truck_id, (max(100.0, t.gvw_t * 10), round(t.gvw_t * 0.33, 1)))
        p = Profile(tank, kerb, t.mileage_kmpl)
        for k, v in (self._setting(f"truck:{truck_id}", {}) or {}).items():
            if k in ("tank_l", "kerb_t", "rated_kmpl") and isinstance(v, (int, float)) and v > 0:
                setattr(p, k, float(v))
            elif k == "load" and v in LOADS:
                p.load = v
        return p

    def update_settings(self, body: dict) -> dict:
        if "price_inr_l" in body:
            v = float(body["price_inr_l"])
            if not 40 <= v <= 250:
                raise ValueError("diesel price must be between ₹40 and ₹250 a litre")
            self._put_setting("price", {"inr_l": v, "set_at": time.time()})
        if "toll_inr_km" in body and isinstance(body["toll_inr_km"], dict):
            rates = {k: float(v) for k, v in body["toll_inr_km"].items() if k in TOLL_INR_PER_KM and 0 <= float(v) <= 50}
            self._put_setting("toll_inr_km", {**(self._setting("toll_inr_km", {}) or {}), **rates})
        for tid, vals in (body.get("trucks") or {}).items():
            if tid not in TRUCKS or not isinstance(vals, dict):
                continue
            cur = self._setting(f"truck:{tid}", {}) or {}
            for k in ("tank_l", "kerb_t", "rated_kmpl"):
                if k in vals and vals[k] not in (None, ""):
                    v = float(vals[k])
                    if not math.isfinite(v) or v <= 0 or (k == "tank_l" and v > 2000) or (k == "rated_kmpl" and v > 30) or (k == "kerb_t" and v >= TRUCKS[tid].gvw_t):
                        raise ValueError(f"{tid}: {k} out of range")
                    cur[k] = v
            if vals.get("load") in LOADS:
                cur["load"] = vals["load"]
            self._put_setting(f"truck:{tid}", cur)
        return self.settings_view()

    def settings_view(self) -> dict:
        return {
            "price": self.price(),
            "toll_inr_km": self.toll_rates(),
            "trucks": {tid: {**asdict(self.profile(tid)), "axles": axle_class(t), "gvw_t": t.gvw_t, "plate": t.plate} for tid, t in TRUCKS.items()},
            "assumptions": {
                "empty_share": EMPTY_SHARE, "idle_lph": IDLE_LPH, "spread": SPREAD,
                "gauge_read_err": GAUGE_READ_ERR, "full_fill_err": FULL_FILL_ERR, "engine_eff": ENGINE_EFF,
            },
            "photo_reader": fuelread.llm.vision_enabled(),
            "elevation": elevation.enabled(),
        }

    # ── estimate ──────────────────────────────────────────────────────

    @staticmethod
    def route_key(r: Route) -> str:
        if not r.spans:
            return ""
        return f"{r.spans[0][0]}:{r.spans[-1][0]}:{len(r.spans)}:{r.km:.2f}"

    def calibration(self, truck_id: str) -> dict:
        rows = self.db.execute(
            "SELECT detail FROM fuel_trips WHERE truck_id=? AND method='fill_to_fill' AND verdict IN ('ok','watch') ORDER BY started",
            (truck_id,),
        ).fetchall()
        ratios = []
        for r in rows:
            d = json.loads(r["detail"] or "{}")
            if d.get("model_l"):
                ratios.append(d["actual_l"] / d["model_l"])
        return learned(ratios)

    def current_load(self, truck_id: str, now: float | None = None) -> str:
        now = now or time.time()
        row = self.db.execute(
            "SELECT load FROM fuel_logs WHERE truck_id=? AND kind='gauge' AND load != '' AND ts>=? ORDER BY ts DESC LIMIT 1",
            (truck_id, now - WINDOW_S),
        ).fetchone()
        return row["load"] if row else self.profile(truck_id).load

    def estimate(self, truck_id: str, route: Route | None = None, from_km: float = 0.0, load: str | None = None) -> dict | None:
        """The estimate with whatever climb is already known (never waits on the network)."""
        lt = self.store.trucks[truck_id]
        r = route or lt.route
        if r is None or not r.spans:
            return None
        climb = self._climb.get(self.route_key(r))
        price = self.price()
        rates = self.toll_rates()
        t = TRUCKS[truck_id]
        out = estimate_route(
            r, t, self.profile(truck_id), load or self.current_load(truck_id), price["inr_l"], rates[axle_class(t)],
            climb, self.calibration(truck_id), from_km,
        )
        out["price_source"] = price["source"]
        out["climb_known"] = climb is not None
        out["tank_l"] = self.profile(truck_id).tank_l
        return out

    async def fill_climb(self, route: Route | None) -> bool:
        """Fetch the heights along a route once (later estimates use them). False if unavailable."""
        if route is None or not route.points:
            return False
        key = self.route_key(route)
        if key in self._climb:
            return True
        prof = await elevation.profile(route.points, route.cum_km)
        if not prof:
            return False
        self._climb[key] = elevation.climb_descent(prof)
        if len(self._climb) > 200:
            self._climb.pop(next(iter(self._climb)))
        return True

    # ── trips (called by the store) ───────────────────────────────────

    def trip_started(self, lt) -> None:
        if not lt.trip_id or lt.route is None:
            return
        now = time.time()
        tid = lt.truck.id
        est = self.estimate(tid, lt.route) or {}
        before = self._gauge_near(tid, now - WINDOW_S, now + 60, latest=True)
        detail = {"before_log": before["id"] if before else None, "no_before": before is None}
        with self.lock:
            self.db.execute("DELETE FROM fuel_trips WHERE trip_id=?", (lt.trip_id,))
            self.db.execute(
                "INSERT INTO fuel_trips (trip_id, truck_id, started, planned_km, load, estimate, verdict, detail) VALUES (?,?,?,?,?,?,?,?)",
                (lt.trip_id, tid, now, est.get("km", lt.route.km), est.get("load", ""), json.dumps(est), "open", json.dumps(detail)),
            )
            self.db.commit()

    def trip_ended(self, lt) -> None:
        trip_id = lt.trip_id
        if not trip_id:
            return
        with self.lock:
            row = self.db.execute("SELECT trip_id FROM fuel_trips WHERE trip_id=?", (trip_id,)).fetchone()
            if not row:
                return
            self.db.execute("UPDATE fuel_trips SET ended=?, driven_km=? WHERE trip_id=?", (time.time(), round(lt.trip_km, 2), trip_id))
            self.db.commit()
        self.evaluate_trip(trip_id)

    # ── photos ────────────────────────────────────────────────────────

    async def add_photos(self, truck_id: str, purpose: str, images: list[dict]) -> dict:
        """Store up to three photos (or video frames) and read them. Returns their ids, the
        reading, and anything odd about the photos themselves."""
        if purpose not in ("gauge", "receipt", "odometer"):
            raise ValueError("purpose must be gauge, receipt or odometer")
        if not images:
            raise ValueError("no photo")
        now = time.time()
        stored = []
        for img in images[:3]:
            raw = fuelread.decode_b64(str(img.get("data") or ""))
            jpeg, w, h, dh = fuelread.normalise(raw)
            taken = None
            if img.get("head"):
                try:
                    taken = fuelread.exif_time(fuelread.decode_b64(str(img["head"]))[:262144])
                except fuelread.BadImage:
                    taken = None
            stored.append({"id": uuid.uuid4().hex[:12], "jpeg": jpeg, "b64": base64.b64encode(jpeg).decode(), "w": w, "h": h,
                           "dhash": dh, "taken": taken, "from_video": 1 if img.get("from_video") else 0})
        reading = await fuelread.read(purpose, [s["b64"] for s in stored])
        notes = self._photo_notes(truck_id, purpose, stored, now)
        with self.lock:
            for s in stored:
                self.db.execute(
                    "INSERT INTO fuel_photos (id, truck_id, ts, purpose, from_video, taken_at, dhash, w, h, data, reading, log_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (s["id"], truck_id, now, purpose, s["from_video"], s["taken"], s["dhash"], s["w"], s["h"], self.vault.seal(s["jpeg"]),
                     json.dumps({**reading, "notes": notes}), None),
                )
            self.db.commit()
        return {"photos": [s["id"] for s in stored], "reading": reading, "notes": notes}

    def _photo_notes(self, truck_id: str, purpose: str, stored: list[dict], now: float) -> list[dict]:
        notes = []
        rows = self.db.execute(
            "SELECT id, ts, truck_id, dhash, log_id FROM fuel_photos WHERE purpose=? AND ts>=? AND log_id IS NOT NULL",
            (purpose, now - 365 * 86400),
        ).fetchall()
        for s in stored:
            for r in rows:
                if fuelread.hamming(s["dhash"], r["dhash"]) <= fuelread.SAME_PHOTO_BITS:
                    notes.append({"code": "same_photo", "photo": s["id"], "earlier_photo": r["id"], "earlier_ts": r["ts"],
                                  "earlier_truck": r["truck_id"],
                                  "text": f"looks like the same photo as one sent {_ago(now - r['ts'])} ago" + (f" for {r['truck_id']}" if r["truck_id"] != truck_id else "")})
                    break
            if s["taken"] and now - s["taken"] > 3 * 3600:
                notes.append({"code": "old_photo", "photo": s["id"], "taken_at": s["taken"],
                              "text": f"the camera says this photo was taken {_ago(now - s['taken'])} before it was sent"})
            elif s["taken"] and s["taken"] - now > 3600:
                notes.append({"code": "clock", "photo": s["id"], "text": "the phone's clock is off (photo time is in the future)"})
        return notes

    def _photos(self, ids: list[str], truck_id: str) -> list:
        out = []
        for pid in ids[:6]:
            r = self.db.execute("SELECT id, truck_id, purpose, reading, log_id, ts FROM fuel_photos WHERE id=?", (pid,)).fetchone()
            if r is None or r["truck_id"] != truck_id:
                raise ValueError(f"unknown photo {pid}")
            if r["log_id"]:
                raise ValueError(f"photo {pid} is already on another entry")
            out.append(r)
        return out

    def photo(self, pid: str) -> bytes | None:
        r = self.db.execute("SELECT data FROM fuel_photos WHERE id=?", (pid,)).fetchone()
        return self.vault.open_any(r["data"]) if r else None

    # ── logging a gauge check or a refuel ─────────────────────────────

    def add_gauge(self, truck_id: str, level_frac: float, stage: str = "spot", photos: list[str] | None = None, load: str = "",
                  odometer_km: float | None = None, lat: float | None = None, lng: float | None = None,
                  note: str = "", now: float | None = None, sample: bool = False) -> dict:
        if not 0 <= level_frac <= 1:
            raise ValueError("level must be between 0 (empty) and 1 (full)")
        stage = stage if stage in ("before", "after", "spot") else "spot"
        now = now or time.time()
        prof = self.profile(truck_id)
        rows = self._photos(photos or [], truck_id)
        reading = _merged_reading(rows, "gauge")
        flags: list[dict] = [n for r in rows for n in json.loads(r["reading"] or "{}").get("notes", [])]
        read_frac = reading.get("fraction")
        if read_frac is not None and reading.get("confidence", 0) >= 0.6 and abs(read_frac - level_frac) >= 0.2:
            flags.append({"code": "changed_reading", "text": f"driver set {frac_label(level_frac)}, the photo reads {frac_label(read_frac)}"})
        if not rows:
            flags.append({"code": "no_photo", "text": "no photo, level typed by the driver"})
        if odometer_km is None and reading.get("odometer_km"):
            odometer_km = reading["odometer_km"]
        lt = self.store.trucks[truck_id]
        if lat is None:
            lat, lng = lt.position()
        prev = self._gauge_near(truck_id, now - 7 * 86400, now, latest=True)
        log = self._insert_log(
            truck_id=truck_id, trip_id=lt.trip_id, ts=now, lat=lat, lng=lng, kind="gauge", stage=stage,
            level_frac=round(level_frac, 3), level_l=round(level_frac * prof.tank_l, 1),
            read_frac=read_frac, read_conf=reading.get("confidence"), read_by=reading.get("by", "none"),
            odometer_km=odometer_km, load=load if load in LOADS else "", photos=[r["id"] for r in rows],
            flags=flags, note=note[:200], sample=sample,
        )
        self._alerts_for_log(log, flags)
        if prev is not None:
            self._check_parked_drop(prev, log, prof)
        for t in self.db.execute(
            "SELECT trip_id FROM fuel_trips WHERE truck_id=? AND verdict='open' AND ended IS NOT NULL AND ended>=? AND method != 'fill_to_fill'",
            (truck_id, now - WINDOW_S),
        ).fetchall():
            self.evaluate_trip(t["trip_id"])
        return self.log_view(log["id"])

    def add_refuel(self, truck_id: str, litres: float, amount_inr: float | None = None, price_inr_l: float | None = None,
                   full_tank: bool = False, photos: list[str] | None = None, station: str = "", odometer_km: float | None = None,
                   lat: float | None = None, lng: float | None = None, note: str = "", now: float | None = None,
                   sample: bool = False) -> dict:
        if not 1 <= litres <= 2000:
            raise ValueError("litres must be between 1 and 2000")
        now = now or time.time()
        prof = self.profile(truck_id)
        t = TRUCKS[truck_id]
        rows = self._photos(photos or [], truck_id)
        receipt = _merged_reading([r for r in rows if r["purpose"] == "receipt"], "receipt")
        gauge = _merged_reading([r for r in rows if r["purpose"] == "gauge"], "gauge")
        flags: list[dict] = [n for r in rows for n in json.loads(r["reading"] or "{}").get("notes", [])]
        if price_inr_l is None and amount_inr:
            price_inr_l = amount_inr / litres
        if amount_inr is None and price_inr_l:
            amount_inr = price_inr_l * litres
        if odometer_km is None and gauge.get("odometer_km"):
            odometer_km = gauge["odometer_km"]

        # The bill against itself and against the owner's price.
        if amount_inr and price_inr_l and abs(amount_inr - litres * price_inr_l) > max(20.0, 0.02 * amount_inr):
            flags.append({"code": "bill_math", "severity": "flag",
                          "text": f"bill does not add up: {litres:g} l × ₹{price_inr_l:.2f} is ₹{litres * price_inr_l:,.0f}, not ₹{amount_inr:,.0f}"})
        ref = self.price()["inr_l"]
        if price_inr_l and abs(price_inr_l - ref) / ref > PRICE_TOLERANCE:
            sev = "flag" if price_inr_l > ref * (1 + 2 * PRICE_TOLERANCE) else "watch"
            flags.append({"code": "price", "severity": sev,
                          "text": f"paid ₹{price_inr_l:.2f}/l against the ₹{ref:g}/l you set ({(price_inr_l / ref - 1) * 100:+.0f} %)"})
        # What the bill photo says against what was typed.
        if receipt.get("found"):
            if receipt.get("litres") and abs(receipt["litres"] - litres) > max(1.0, 0.03 * litres) and receipt.get("confidence", 0) >= 0.6:
                flags.append({"code": "receipt_litres", "severity": "flag",
                              "text": f"typed {litres:g} l, the bill photo reads {receipt['litres']:g} l"})
            if receipt.get("vehicle_no") and fuelread.plate_key(receipt["vehicle_no"]) not in ("", fuelread.plate_key(t.plate)):
                flags.append({"code": "receipt_vehicle", "severity": "watch",
                              "text": f"the bill names vehicle {receipt['vehicle_no']}, this truck is {t.plate}"})
            when = fuelread.receipt_time(receipt)
            if when and abs(now - when) > 18 * 3600:
                flags.append({"code": "receipt_date", "severity": "watch", "text": f"the bill is dated {receipt['date']}, {_ago(abs(now - when))} from when it was sent"})
            if receipt.get("fuel") and receipt["fuel"] not in ("diesel",):
                flags.append({"code": "receipt_fuel", "severity": "watch", "text": f"the bill reads as {receipt['fuel']}, not diesel"})
        elif not any(r["purpose"] == "receipt" for r in rows):
            flags.append({"code": "no_receipt", "text": "no bill photo"})
        # More litres than the tank had room for.
        before = self._gauge_near(truck_id, now - 3 * 3600, now, latest=True)
        if before is not None:
            room = prof.tank_l - before["level_l"]
            slack = max(8.0, GAUGE_READ_ERR * prof.tank_l)
            if litres > room + slack:
                flags.append({"code": "over_capacity", "severity": "flag",
                              "text": f"bill says {litres:g} l, but the tank had room for about {room:.0f} l "
                                      f"(gauge {frac_label(before['level_frac'])} at {_clock(before['ts'])}, {prof.tank_l:g} l tank)"})
        elif litres > prof.tank_l * 1.03:
            flags.append({"code": "over_capacity", "severity": "flag", "text": f"bill says {litres:g} l, more than the whole {prof.tank_l:g} l tank"})
        # A gauge photo after filling that does not show full.
        if full_tank and gauge.get("fraction") is not None and gauge.get("confidence", 0) >= 0.6 and gauge["fraction"] < 0.8:
            flags.append({"code": "not_full", "severity": "flag",
                          "text": f"marked as a full tank, but the gauge photo after filling reads {frac_label(gauge['fraction'])}"})

        lt = self.store.trucks[truck_id]
        if lat is None:
            lat, lng = lt.position()
        log = self._insert_log(
            truck_id=truck_id, trip_id=lt.trip_id, ts=now, lat=lat, lng=lng, kind="refuel", stage="refuel",
            # The level after filling: the gauge photo if there is one, else full when filled to full.
            level_frac=gauge.get("fraction") if gauge.get("fraction") is not None else (1.0 if full_tank else None),
            level_l=None, read_frac=gauge.get("fraction"), read_conf=gauge.get("confidence"),
            read_by=receipt.get("by") or gauge.get("by") or "none", odometer_km=odometer_km,
            litres=round(litres, 2), amount_inr=None if amount_inr is None else round(amount_inr, 2),
            price_inr_l=None if price_inr_l is None else round(price_inr_l, 2), full_tank=1 if full_tank else 0,
            station=(station or receipt.get("station") or "")[:80], photos=[r["id"] for r in rows], flags=flags,
            note=note[:200], sample=sample,
        )
        if log["level_frac"] is not None:
            with self.lock:
                self.db.execute("UPDATE fuel_logs SET level_l=? WHERE id=?", (round(log["level_frac"] * prof.tank_l, 1), log["id"]))
                self.db.commit()
        self._alerts_for_log(log, flags)
        if full_tank:
            self.fill_to_fill(log["id"])
        return self.log_view(log["id"])

    def _insert_log(self, **f) -> dict:
        f = {"id": uuid.uuid4().hex[:12], "driver": TRUCKS[f["truck_id"]].driver, "litres": None, "amount_inr": None,
             "price_inr_l": None, "full_tank": 0, "station": "", "load": "", **f}
        f["photos"] = json.dumps(f["photos"])
        f["flags"] = json.dumps(f["flags"], ensure_ascii=False)
        f["sample"] = 1 if f.get("sample") else 0
        cols = list(f)
        with self.lock:
            self.db.execute(f"INSERT INTO fuel_logs ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [f[c] for c in cols])
            for pid in json.loads(f["photos"]):
                self.db.execute("UPDATE fuel_photos SET log_id=? WHERE id=?", (f["id"], pid))
            self.db.commit()
        self.store.log(f["truck_id"], "fuel_" + f["kind"], {
            "level": frac_label(f.get("level_frac")) if f["kind"] == "gauge" else None, "litres": f.get("litres"),
            "stage": f["stage"], "photo": bool(json.loads(f["photos"])), **({"sample": True} if f["sample"] else {})})
        return self._log_row(f["id"])

    def _log_row(self, log_id: str) -> dict:
        r = self.db.execute("SELECT * FROM fuel_logs WHERE id=?", (log_id,)).fetchone()
        return dict(r) if r else {}

    def log_view(self, log_id: str) -> dict:
        r = self._log_row(log_id)
        if not r:
            return {}
        r["photos"] = json.loads(r["photos"] or "[]")
        r["flags"] = json.loads(r["flags"] or "[]")
        r["level_label"] = frac_label(r.get("level_frac")) if r.get("level_frac") is not None else None
        r["read_label"] = frac_label(r.get("read_frac")) if r.get("read_frac") is not None else None
        return r

    def _gauge_near(self, truck_id: str, t0: float, t1: float, latest: bool) -> dict | None:
        """A gauge level (a gauge check, or a refuel with a gauge photo) between t0 and t1."""
        r = self.db.execute(
            "SELECT * FROM fuel_logs WHERE truck_id=? AND ts>=? AND ts<=? AND level_l IS NOT NULL "
            f"ORDER BY ts {'DESC' if latest else 'ASC'} LIMIT 1",
            (truck_id, t0, t1),
        ).fetchone()
        return dict(r) if r else None

    # ── checks ────────────────────────────────────────────────────────

    def _km_between(self, truck_id: str, t0: float, t1: float) -> float:
        """Tracked km driven between two times (trips overlapping the window, prorated)."""
        km = 0.0
        for r in self.db.execute(
            "SELECT started, ended, km FROM trips WHERE truck_id=? AND started<? AND (ended IS NULL OR ended>?)", (truck_id, t1, t0)
        ).fetchall():
            s, e = r["started"], r["ended"] or time.time()
            dur = max(1.0, e - s)
            overlap = max(0.0, min(e, t1) - max(s, t0))
            k = r["km"] or 0.0
            if r["ended"] is None:
                lt = self.store.trucks.get(truck_id)
                k = (lt.trip_km + lt.km) if lt else k
            km += k * overlap / dur
        return km

    def _check_parked_drop(self, prev: dict, cur: dict, prof: Profile) -> None:
        drop = (prev["level_l"] or 0) - (cur["level_l"] or 0)
        refuelled = self.db.execute(
            "SELECT COALESCE(SUM(litres),0) FROM fuel_logs WHERE truck_id=? AND kind='refuel' AND ts>? AND ts<?",
            (cur["truck_id"], prev["ts"], cur["ts"]),
        ).fetchone()[0]
        drop += refuelled or 0.0
        km = self._km_between(cur["truck_id"], prev["ts"], cur["ts"])
        if prev.get("odometer_km") and cur.get("odometer_km") and cur["odometer_km"] >= prev["odometer_km"]:
            km = max(km, cur["odometer_km"] - prev["odometer_km"])
        expected = km / prof.rated_kmpl
        err = math.hypot(GAUGE_READ_ERR * prof.tank_l, GAUGE_READ_ERR * prof.tank_l)
        if km < 3 and drop > err + 5:
            self._alert(cur["truck_id"], "flag", "parked_drop",
                        f"{cur['truck_id']} lost about {drop:.0f} l while parked",
                        {"before": _reading_brief(prev), "after": _reading_brief(cur), "km": round(km, 1), "drop_l": round(drop, 1),
                         "allowed_l": round(err + 5), "photos": json.loads(prev["photos"] or "[]") + json.loads(cur["photos"] or "[]"),
                         "explain": f"Gauge {frac_label(prev['level_frac'])} at {_clock(prev['ts'])}, {frac_label(cur['level_frac'])} at {_clock(cur['ts'])}, "
                                    f"and the truck moved {km:.1f} km in between. Two gauge readings can differ by up to about {err:.0f} l "
                                    "on their own, so this is more than reading error. Check for siphoning."},
                        log_id=cur["id"], sample=bool(cur.get("sample")))

    def evaluate_trip(self, trip_id: str) -> dict | None:
        """Gauge before + refuels - gauge after, against the estimate prorated to the km driven."""
        with self.lock:
            row = self.db.execute("SELECT * FROM fuel_trips WHERE trip_id=?", (trip_id,)).fetchone()
            if row is None or row["method"] == "fill_to_fill":
                return None
            row = dict(row)
            detail = json.loads(row["detail"] or "{}")
            est = json.loads(row["estimate"] or "{}")
            if row["ended"] is None:
                return row
            tid = row["truck_id"]
            prof = self.profile(tid)
            # Before: the last level up to a minute after the start. After: the first level from 10 min
            # before the end (a photo taken while parking counts), but never the 'before' one again.
            before = self._gauge_near(tid, row["started"] - WINDOW_S, row["started"] + 60, latest=True)
            after = self._gauge_near(tid, max(row["started"] + 60, row["ended"] - 600), row["ended"] + WINDOW_S, latest=False)
            if before and after and after["ts"] <= before["ts"]:
                after = None
            driven = row["driven_km"] or 0.0
            if before is None or after is None or driven < 1 or not est.get("litres"):
                missing = []
                if before is None:
                    missing.append("no fuel photo before the trip")
                if after is None:
                    missing.append("no fuel photo after the trip yet")
                if driven < 1:
                    missing.append("hardly driven")
                verdict = "unknown" if (before is None or driven < 1 or time.time() - row["ended"] > WINDOW_S) else "open"
                detail.update({"missing": missing})
                self.db.execute("UPDATE fuel_trips SET verdict=?, detail=? WHERE trip_id=?", (verdict, json.dumps(detail), trip_id))
                self.db.commit()
                return {**row, "verdict": verdict, "detail": detail}
            refuels = self.db.execute(
                # A refuel *is* the 'after' reading when it is the first level after the trip: count its litres.
                "SELECT COALESCE(SUM(litres),0) FROM fuel_logs WHERE truck_id=? AND kind='refuel' AND ts>? AND ts<=?",
                (tid, before["ts"], after["ts"]),
            ).fetchone()[0] or 0.0
            actual = before["level_l"] + refuels - after["level_l"]
            planned = row["planned_km"] or est.get("km") or driven
            expected = est["litres"] * (driven / planned if planned else 1.0)
            measure = math.hypot(GAUGE_READ_ERR * prof.tank_l, GAUGE_READ_ERR * prof.tank_l)
            res = compare(expected, actual, expected * SPREAD, measure)
            odo = None
            if before.get("odometer_km") and after.get("odometer_km") and after["odometer_km"] > before["odometer_km"]:
                odo = after["odometer_km"] - before["odometer_km"]
            detail.update({
                **res, "before": _reading_brief(before), "after": _reading_brief(after), "refuelled_l": round(refuels, 1),
                "driven_km": round(driven, 1), "odometer_km": odo, "missing": [],
                "explain": (f"Expected about {expected:.0f} l for {driven:.0f} km. Gauge {frac_label(before['level_frac'])} before, "
                            f"{frac_label(after['level_frac'])} after" + (f", {refuels:.0f} l filled" if refuels else "") +
                            f": about {actual:.0f} l used. Gauge photos are only good to about ±{measure:.0f} l on this {prof.tank_l:g} l tank."),
            })
            self.db.execute("UPDATE fuel_trips SET actual_l=?, method='gauge', verdict=?, detail=? WHERE trip_id=?",
                            (round(actual, 1), res["verdict"], json.dumps(detail, ensure_ascii=False), trip_id))
            self.db.commit()
        photos = json.loads(before["photos"] or "[]") + json.loads(after["photos"] or "[]")
        if res["verdict"] in ("flag", "watch"):
            self._alert(tid, res["verdict"], "trip_excess",
                        f"{tid} used about {res['excess_l']:.0f} l more than expected on a {driven:.0f} km trip",
                        {**{k: detail[k] for k in ("expected_l", "actual_l", "excess_l", "allowed_l", "explain", "before", "after")}, "photos": photos},
                        trip_id=trip_id, sample=bool(row.get("sample")))
        if odo is not None and odo > driven * 1.15 + 5:
            self._alert(tid, "watch", "odometer_km",
                        f"{tid}'s odometer shows {odo:.0f} km, the tracked trip was {driven:.0f} km",
                        {"explain": "The truck may have been driven with the app off, or on a side run. Ask the driver.", "photos": photos},
                        trip_id=trip_id, sample=bool(row.get("sample")))
        return {**row, "verdict": res["verdict"], "detail": detail}

    def fill_to_fill(self, log_id: str) -> dict | None:
        """From the last full tank to this one: every litre bought in between was burned (or lost)."""
        with self.lock:
            cur = self._log_row(log_id)
            if not cur or not cur["full_tank"]:
                return None
            tid = cur["truck_id"]
            prev = self.db.execute(
                "SELECT * FROM fuel_logs WHERE truck_id=? AND kind='refuel' AND full_tank=1 AND ts<? ORDER BY ts DESC LIMIT 1",
                (tid, cur["ts"]),
            ).fetchone()
            if prev is None:
                return {"baseline": True}
            prev = dict(prev)
            litres = self.db.execute(
                "SELECT COALESCE(SUM(litres),0) FROM fuel_logs WHERE truck_id=? AND kind='refuel' AND ts>? AND ts<=?",
                (tid, prev["ts"], cur["ts"]),
            ).fetchone()[0] or 0.0
            prof = self.profile(tid)
            trips = self.db.execute(
                "SELECT trip_id, planned_km, driven_km, estimate FROM fuel_trips WHERE truck_id=? AND method != 'fill_to_fill' "
                "AND started>=? AND ended IS NOT NULL AND ended<=?",
                (tid, prev["ts"], cur["ts"]),
            ).fetchall()
            tracked_km = 0.0
            expected = 0.0
            for t in trips:
                est = json.loads(t["estimate"] or "{}")
                d = t["driven_km"] or 0.0
                tracked_km += d
                if est.get("litres") and (t["planned_km"] or 0) > 0:
                    # Without the learned correction: this check is what the correction learns from.
                    expected += est["litres"] / max(est.get("calibration") or 1.0, 0.01) * d / t["planned_km"]
                else:
                    expected += d / prof.rated_kmpl
            other_km = self._km_between(tid, prev["ts"], cur["ts"]) - tracked_km
            if other_km > 0.5:  # trips from before this feature, or the sample history
                tracked_km += other_km
                expected += other_km / prof.rated_kmpl
            odo_km = None
            if prev.get("odometer_km") and cur.get("odometer_km") and cur["odometer_km"] > prev["odometer_km"]:
                odo_km = cur["odometer_km"] - prev["odometer_km"]
            untracked = max(0.0, (odo_km or 0.0) - tracked_km)
            if untracked > 5:
                expected += untracked / prof.rated_kmpl
            km = max(tracked_km, odo_km or 0.0)
            key = f"fill-{log_id}"
            if km < 5 or expected <= 0:
                detail = {"actual_l": round(litres, 1), "km": round(km, 1), "explain": "too few km between the two full tanks to judge"}
                verdict, res = "unknown", None
            else:
                calib = self.calibration(tid)
                model_l = expected
                expected = model_l * calib["factor"]
                measure = math.hypot(FULL_FILL_ERR * prof.tank_l, FULL_FILL_ERR * prof.tank_l)
                res = compare(expected, litres, expected * SPREAD * 0.6, measure)
                verdict = res["verdict"]
                detail = {
                    **res, "model_l": round(model_l, 1), "km": round(km, 1), "tracked_km": round(tracked_km, 1), "odometer_km": odo_km,
                    "untracked_km": round(untracked, 1), "from": _reading_brief(prev), "to": _reading_brief(cur),
                    "explain": (f"From the full tank at {_clock(prev['ts'])} to the full tank at {_clock(cur['ts'])}: "
                                f"{litres:.0f} l bought for {km:.0f} km, about {km / litres if litres else 0:.2f} km/l. "
                                f"Expected about {expected:.0f} l. Full-to-full is good to about ±{measure:.0f} l."),
                }
            self.db.execute("DELETE FROM fuel_trips WHERE trip_id=?", (key,))
            self.db.execute(
                "INSERT INTO fuel_trips (trip_id, truck_id, started, ended, planned_km, driven_km, estimate, actual_l, method, verdict, detail, sample) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (key, tid, prev["ts"], cur["ts"], km, km, "{}", round(litres, 1), "fill_to_fill", verdict, json.dumps(detail, ensure_ascii=False),
                 1 if cur.get("sample") else 0),
            )
            self.db.commit()
        if res and verdict in ("flag", "watch"):
            self._alert(tid, verdict, "fill_excess", f"{tid} bought {res['excess_l']:.0f} l more than {km:.0f} km should take",
                        {**detail, "photos": json.loads(cur["photos"] or "[]")}, log_id=log_id, sample=bool(cur.get("sample")))
        if untracked > max(10.0, 0.15 * max(tracked_km, 1)):
            self._alert(tid, "watch", "untracked_km", f"{tid}: {untracked:.0f} km on the odometer that no tracked trip explains",
                        {"explain": f"Odometer {odo_km:.0f} km between full tanks, tracked trips {tracked_km:.0f} km. "
                                    "The truck may have been driven with the app off.", "photos": json.loads(cur["photos"] or "[]")},
                        log_id=log_id, sample=bool(cur.get("sample")))
        calib = self.calibration(tid)
        if calib.get("raw") and calib["raw"] > 1.15:
            self._alert(tid, "watch", "learned_high",
                        f"{tid} has used {calib['raw'] * 100 - 100:.0f} % more than its rated mileage over {calib['fills']} full tanks",
                        {"explain": "Either the rated km/l in the settings is too hopeful, or a little goes missing every time. "
                                    "Check the spec sheet, tyre pressure and the fills."}, dedupe=f"learned_high:{tid}:{calib['fills']}")
        return {"verdict": verdict, **detail}

    # ── alerts ────────────────────────────────────────────────────────

    def _alerts_for_log(self, log: dict, flags: list[dict]) -> None:
        serious = [f for f in flags if f.get("severity") in ("flag", "watch") or f.get("code") in ("same_photo", "changed_reading", "old_photo")]
        if not serious:
            return
        sev = "flag" if any(f.get("severity") == "flag" or f.get("code") == "same_photo" for f in serious) else "watch"
        what = "refuel" if log["kind"] == "refuel" else "fuel gauge check"
        self._alert(log["truck_id"], sev, f"{log['kind']}_check",
                    f"{log['truck_id']} {what}: " + "; ".join(f["text"] for f in serious[:2]),
                    {"flags": serious, "log": log["id"],
                     "photos": json.loads(log["photos"] or "[]") + [f["earlier_photo"] for f in serious if f.get("earlier_photo")]},
                    log_id=log["id"], sample=bool(log.get("sample")))

    def _alert(self, truck_id: str, severity: str, code: str, title: str, detail: dict, trip_id: str | None = None,
               log_id: str | None = None, sample: bool = False, dedupe: str | None = None) -> None:
        dedupe = dedupe or f"{code}:{trip_id or log_id or uuid.uuid4().hex}"
        with self.lock:
            if self.db.execute("SELECT id FROM fuel_alerts WHERE dedupe=?", (dedupe,)).fetchone():
                return
            self.db.execute(
                "INSERT INTO fuel_alerts (ts, truck_id, trip_id, log_id, severity, code, title, detail, status, sample, dedupe) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (time.time(), truck_id, trip_id, log_id, severity, code, title, json.dumps(detail, ensure_ascii=False), "open", 1 if sample else 0, dedupe),
            )
            self.db.commit()
        self.store.log(truck_id, "fuel_alert", {"severity": severity, "code": code, "title": title, **({"sample": True} if sample else {})})

    def alerts(self, after: int = 0, status: str | None = None, limit: int = 50) -> list[dict]:
        q = "SELECT * FROM fuel_alerts WHERE id>?"
        args: list = [after]
        if status:
            q += " AND status=?"
            args.append(status)
        rows = self.db.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d["detail"] or "{}")
            d["driver"] = TRUCKS[d["truck_id"]].driver if d["truck_id"] in TRUCKS else None
            out.append(d)
        return out

    def decide(self, alert_id: int, status: str, note: str = "") -> dict:
        if status not in ("ok", "explained", "open"):
            raise ValueError("status must be ok, explained or open")
        with self.lock:
            self.db.execute("UPDATE fuel_alerts SET status=?, note=?, decided_at=? WHERE id=?", (status, note[:300], time.time(), alert_id))
            self.db.commit()
        rows = [a for a in self.alerts(after=alert_id - 1, limit=1) if a["id"] == alert_id]
        return rows[0] if rows else {}

    # ── views ─────────────────────────────────────────────────────────

    def truck_status(self, truck_id: str) -> dict:
        """What the driver screen needs: the last level, what to ask for, and the trip estimate."""
        lt = self.store.trucks[truck_id]
        now = time.time()
        prof = self.profile(truck_id)
        last = self._gauge_near(truck_id, now - 30 * 86400, now, latest=True)
        need = None
        if lt.status in ("idle",) and (last is None or now - last["ts"] > WINDOW_S):
            need = "before"
        open_trip = self.db.execute(
            "SELECT trip_id, ended FROM fuel_trips WHERE truck_id=? AND verdict='open' AND ended IS NOT NULL AND ended>=? ORDER BY ended DESC LIMIT 1",
            (truck_id, now - WINDOW_S),
        ).fetchone()
        if open_trip is not None:
            need = "after"
        remaining = lt.km if lt.status in ("driving", "paused", "held") else 0.0
        est = self.estimate(truck_id, lt.route, from_km=remaining)
        level_l = last["level_l"] if last else None
        return {
            "truck": truck_id,
            "tank_l": prof.tank_l,
            "load": self.current_load(truck_id),
            "last": None if last is None else {"ts": last["ts"], "level_frac": last["level_frac"], "level_l": last["level_l"],
                                               "label": frac_label(last["level_frac"]), "photo": bool(json.loads(last["photos"] or "[]"))},
            "need": need,
            "status": lt.status,
            "estimate": est,
            # Only said from a recent reading: a level from yesterday says little about today.
            "enough": None if (level_l is None or est is None or now - last["ts"] > 2 * WINDOW_S) else bool(level_l - est["high"] > 0.1 * prof.tank_l),
            "photo_reader": fuelread.llm.vision_enabled(),
        }

    def fleet_view(self, days: int = 14) -> dict:
        now = time.time()
        since = now - days * 86400
        trucks = {}
        for tid, t in TRUCKS.items():
            prof = self.profile(tid)
            last = self._gauge_near(tid, now - 30 * 86400, now, latest=True)
            trips = [dict(r) for r in self.db.execute(
                "SELECT * FROM fuel_trips WHERE truck_id=? AND started>=? ORDER BY started DESC LIMIT 12", (tid, since)
            ).fetchall()]
            for tr in trips:
                tr["estimate"] = json.loads(tr["estimate"] or "{}")
                tr["detail"] = json.loads(tr["detail"] or "{}")
                if tr["verdict"] == "open" and tr["ended"] and now - tr["ended"] > WINDOW_S:
                    tr["verdict"] = "unknown"
            logs = [self.log_view(r["id"]) for r in self.db.execute(
                "SELECT id FROM fuel_logs WHERE truck_id=? AND ts>=? ORDER BY ts DESC LIMIT 12", (tid, since)
            ).fetchall()]
            lt = self.store.trucks[tid]
            trucks[tid] = {
                "id": tid, "plate": t.plate, "driver": t.driver, "status": lt.status, "tank_l": prof.tank_l,
                "rated_kmpl": prof.rated_kmpl, "learned": self.calibration(tid),
                "last": None if last is None else {**_reading_brief(last), "photos": json.loads(last["photos"] or "[]"), "sample": bool(last.get("sample"))},
                "trips": trips, "logs": logs,
                "estimate": self.estimate(tid, lt.route, from_km=lt.km if lt.status in ("driving", "paused", "held") else 0.0),
                "without_photo": sum(1 for tr in trips if tr["method"] != "fill_to_fill" and (tr["detail"] or {}).get("no_before")),
            }
        return {"trucks": trucks, "alerts": self.alerts(limit=40), "settings": self.settings_view(), "now": now}

    # ── housekeeping ──────────────────────────────────────────────────

    def reset(self) -> None:
        """Demo reset: drop everything except the labelled samples."""
        with self.lock:
            for table in ("fuel_logs", "fuel_trips", "fuel_alerts"):
                self.db.execute(f"DELETE FROM {table} WHERE sample=0")
            self.db.execute("DELETE FROM fuel_photos WHERE log_id IS NULL OR log_id NOT IN (SELECT id FROM fuel_logs)")
            self.db.execute("DELETE FROM fuel_settings")
            self.db.execute("UPDATE fuel_alerts SET status='open', note='', decided_at=0")
            self.db.commit()

    def prune(self) -> None:
        with self.lock:
            self.db.execute("DELETE FROM fuel_photos WHERE ts<? AND id NOT IN (SELECT id FROM fuel_photos WHERE log_id IN (SELECT id FROM fuel_logs WHERE sample=1))",
                            (time.time() - PHOTO_DAYS * 86400,))
            self.db.execute("DELETE FROM fuel_photos WHERE log_id IS NULL AND ts<?", (time.time() - 86400,))
            self.db.commit()

    def _seed_samples(self) -> None:
        """Three illustrative cases for the demo, labelled 'sample' on screen: a tank that
        dropped overnight while parked (T1), a refuel bill for more than the tank could take at
        a high rate (T2), and a normal trip (T3)."""
        if self.db.execute("SELECT COUNT(*) FROM fuel_logs WHERE sample=1").fetchone()[0]:
            return
        if not all(t in TRUCKS for t in ("T1", "T2", "T3")):
            return

        now = time.time()

        def photo(tid: str, frac: float, ts: float, odo: float) -> str:
            jpeg = sample_gauge_jpeg(frac, odo)
            pid = uuid.uuid4().hex[:12]
            from PIL import Image

            dh = fuelread.dhash(Image.open(io.BytesIO(jpeg)))
            self.db.execute(
                "INSERT INTO fuel_photos (id, truck_id, ts, purpose, from_video, taken_at, dhash, w, h, data, reading, log_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, tid, ts, "gauge", 0, ts, dh, 480, 320, base64.b64encode(jpeg).decode(),
                 json.dumps({"by": "sample", "found": True, "fraction": frac, "confidence": 0.9, "notes": []}), None),
            )
            return pid

        night = now - 9 * 3600
        morning = now - 2 * 3600
        self.add_gauge("T1", 0.75, "after", [photo("T1", 0.75, night, 184_220)], odometer_km=184_220,
                       lat=28.8780, lng=77.1180, note="parked at Kundli yard", now=night, sample=True)
        self.add_gauge("T1", 0.5, "spot", [photo("T1", 0.5, morning, 184_220)], odometer_km=184_220,
                       lat=28.8781, lng=77.1182, now=morning, sample=True)
        self.add_gauge("T2", 0.5, "spot", [photo("T2", 0.5, now - 5 * 3600, 96_410)], odometer_km=96_410,
                       lat=28.7400, lng=77.1000, now=now - 5 * 3600, sample=True)
        self.add_refuel("T2", 118.0, amount_inr=118 * 97.8, price_inr_l=97.8, full_tank=True, station="Highway fuel point (sample)",
                        lat=28.7402, lng=77.1003, now=now - 4.9 * 3600, sample=True)
        t0 = now - 30 * 3600
        self.add_gauge("T3", 0.625, "before", [photo("T3", 0.625, t0, 51_880)], odometer_km=51_880, load="full",
                       lat=28.8780, lng=77.1180, now=t0, sample=True)
        self.add_gauge("T3", 0.5, "after", [photo("T3", 0.5, t0 + 4 * 3600, 51_978)], odometer_km=51_978,
                       lat=28.3570, lng=76.9380, now=t0 + 4 * 3600, sample=True)
        est = {"km": 98.0, "litres": 24.6, "low": 21.6, "high": 27.6, "load": "full", "price_inr_l": DEFAULT_PRICE,
               "cost_inr": 2900, "fuel_inr": 2214, "toll_inr": 690, "calibration": 1.0, "why": ["sample trip"]}
        detail = {**compare(24.6, 27.5, 24.6 * SPREAD, math.hypot(22, 22)), "driven_km": 98.0, "refuelled_l": 0, "odometer_km": 98,
                  "explain": "Sample: expected about 25 l for 98 km; gauge 5/8 before, 1/2 after: about 28 l used. Within what gauge photos can tell."}
        self.db.execute(
            "INSERT INTO fuel_trips (trip_id, truck_id, started, ended, planned_km, driven_km, load, estimate, actual_l, method, verdict, detail, sample) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("sample-T3", "T3", t0 + 600, t0 + 3.8 * 3600, 98.0, 98.0, "full", json.dumps(est), 27.5, "gauge", detail["verdict"], json.dumps(detail), 1),
        )
        self.db.commit()


def _merged_reading(rows: list, purpose: str) -> dict:
    for r in rows:
        if r["purpose"] == purpose or (purpose == "gauge" and r["purpose"] == "odometer"):
            d = json.loads(r["reading"] or "{}")
            d.pop("notes", None)
            return d
    return {}


def _reading_brief(r: dict) -> dict:
    return {"id": r["id"], "ts": r["ts"], "level_frac": r.get("level_frac"), "level_l": r.get("level_l"),
            "label": frac_label(r.get("level_frac")), "odometer_km": r.get("odometer_km"), "litres": r.get("litres"),
            "photos": json.loads(r.get("photos") or "[]") if isinstance(r.get("photos"), str) else r.get("photos") or []}


def _ago(s: float) -> str:
    s = abs(s)
    if s < 3600:
        return f"{max(1, round(s / 60))} min"
    if s < 2 * 86400:
        return f"{s / 3600:.0f} h"
    return f"{s / 86400:.0f} days"


def _clock(ts: float) -> str:
    return time.strftime("%d %b %H:%M", time.gmtime(ts + 5.5 * 3600))


def sample_gauge_jpeg(frac: float, odometer: float | None = None) -> bytes:
    """A drawn fuel gauge for the sample data (clearly a drawing, marked SAMPLE)."""
    from PIL import Image, ImageDraw

    w, h = 480, 320
    im = Image.new("RGB", (w, h), (18, 20, 24))
    d = ImageDraw.Draw(im)
    cx, cy, r = 240, 230, 150
    d.arc((cx - r, cy - r, cx + r, cy + r), 200, 340, fill=(220, 220, 220), width=6)
    for i in range(9):
        a = math.radians(200 + 140 * i / 8)
        r0 = r - (22 if i % 2 == 0 else 12)
        d.line((cx + r0 * math.cos(a), cy + r0 * math.sin(a), cx + r * math.cos(a), cy + r * math.sin(a)), fill=(230, 230, 230), width=4)
    d.text((cx - r - 6, cy - 70), "E", fill=(240, 80, 70))
    d.text((cx + r - 4, cy - 70), "F", fill=(240, 240, 240))
    d.text((cx - 4, cy - 52), "1/2", fill=(200, 200, 200))
    a = math.radians(200 + 140 * frac)
    d.line((cx, cy, cx + (r - 20) * math.cos(a), cy + (r - 20) * math.sin(a)), fill=(255, 120, 30), width=7)
    d.ellipse((cx - 14, cy - 14, cx + 14, cy + 14), fill=(60, 60, 60))
    d.text((cx - 30, cy + 30), "DIESEL", fill=(180, 180, 180))
    if odometer:
        d.rectangle((cx - 70, cy + 52, cx + 70, cy + 78), fill=(5, 30, 10))
        d.text((cx - 58, cy + 58), f"{odometer:08.0f} km", fill=(120, 255, 140))
    d.text((12, 10), "SAMPLE (drawn, not a real photo)", fill=(255, 210, 0))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=80)
    return out.getvalue()
