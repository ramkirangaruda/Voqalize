"""Chalans: who was driving and why the truck was fined.

When a traffic chalan (fine) reaches the fleet owner, usually as an SMS from the e-challan
system days or weeks later, the owner wants two answers: **who was driving** and **why it
happened**. This module keeps a log of chalans and works out both from what the server already
recorded at that moment:

* **Driver**: the driver shift covering the chalan time (``driver_shifts``), else the truck's
  assigned driver. A shift is recorded whenever another driver takes the truck.
* **Trip**: the trip the truck was on, with its roads.
* **Where and how fast**: the GPS breadcrumbs (``gps_points``) closest in time, the road there and
  the national speed limit for goods vehicles on that kind of road.
* **Warnings before it**: alerts Saathi gave the driver in the 30 minutes before (a restriction
  ahead, lane drift, harsh braking, a reroute), and whether the warned spot is where the chalan was.
* **Rules in force**: driver-reported and OpenStreetMap restrictions near the spot, and city
  truck-entry hours running at that time.

From that it gives a likely reason and says whether the data backs the offence printed on the
chalan, or contradicts it (truck elsewhere, plate not in the fleet, a payment link that is not a
government site), which is how a wrong or fake chalan shows up.

Nothing here is paid or online: no chalan API is called (the official e-challan portal has no
free API for fleets). The owner pastes the SMS or types the chalan and can attach a photo.
"""

from __future__ import annotations

import base64
import os
import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from loguru import logger

from . import geo, roadnet
from .geo import IST, TRUCKS

if TYPE_CHECKING:  # pragma: no cover
    from .store import Store


# ─── offences ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Offence:
    code: str
    label: str
    # Who usually answers for it: the person driving, the owner (papers, load, the truck
    # itself), or either. The owner decides; this is only the starting suggestion.
    usually: str
    keywords: tuple[str, ...]


OFFENCES: dict[str, Offence] = {
    o.code: o
    for o in [
        Offence("over_speed", "Over-speeding", "driver",
                ("overspeed", "over speed", "over-speed", "speeding", "speed limit", "exceeding speed", "excess speed",
                 "section 183", "u/s 183", "/183", "ओवरस्पीड", "तेज़ गति", "तेज गति")),
        Offence("no_entry", "No entry / truck-ban hours", "either",
                ("no entry", "no-entry", "noentry", "entry ban", "prohibited", "restricted time", "restricted hours",
                 "time restriction", "heavy vehicle ban", "goods vehicle ban", "nо entry", "नो एंट्री", "प्रवेश निषेध")),
        Offence("overload", "Overloading", "owner",
                ("overload", "over load", "over-load", "excess load", "overweight", "over weight", "194(1)", "ओवरलोड")),
        Offence("over_dimension", "Over height / projecting load", "owner",
                ("over dimension", "over-dimension", "overdimension", "projection", "projecting", "over height",
                 "overheight", "194(1a)", "194 (1a)")),
        Offence("red_light", "Jumping a red light", "driver",
                ("red light", "red-light", "signal jump", "jumping signal", "traffic signal", "रेड लाइट")),
        Offence("wrong_side", "Wrong side / one way", "driver",
                ("wrong side", "wrong-side", "wrong way", "one way", "one-way", "गलत दिशा")),
        Offence("dangerous", "Dangerous driving", "driver",
                ("dangerous driving", "rash", "negligent", "section 184", "u/s 184")),
        Offence("lane", "Lane violation", "driver",
                ("lane", "lane discipline", "lane driving", "लेन")),
        Offence("parking", "Parking / obstruction", "driver",
                ("no parking", "parking", "obstruction", "obstructing", "section 122", "पार्किंग")),
        Offence("phone", "Mobile phone while driving", "driver",
                ("mobile", "phone while driving", "using phone", "फ़ोन", "फोन")),
        Offence("seatbelt", "No seat belt", "driver",
                ("seat belt", "seatbelt", "seat-belt", "सीट बेल्ट")),
        Offence("licence", "Driving licence", "driver",
                ("driving licence", "driving license", "without licence", "without license", "dl not")),
        Offence("documents", "Papers: permit, fitness, insurance, PUC, tax", "owner",
                ("permit", "fitness", "insurance", "uninsured", "puc", "pollution", "registration", "road tax",
                 "tax not", "documents", "rc not", "हैवी परमिट")),
        Offence("other", "Other", "either", ()),
    ]
}


def classify(text: str) -> str:
    """The offence code a free-text description most likely means ("" when nothing matches)."""
    t = " " + (text or "").lower() + " "
    best, best_len = "", 0
    for o in OFFENCES.values():
        for k in o.keywords:
            # The longest matching phrase wins: "no parking" is parking, not "no entry".
            if k in t and len(k) > best_len:
                best, best_len = o.code, len(k)
    return best


# ─── reading an e-challan SMS ────────────────────────────────────────────────

_PLATE = re.compile(r"\b([A-Z]{2})[\s\-.]?(\d{1,2})[\s\-.]?((?:[A-Z]{1,3}[\s\-.]?){0,2})(\d{3,4})\b")
_DATE = re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_WORDS = re.compile(r"\b(\d{1,2})[\s\-]?(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*[\s\-,]*(\d{4})\b", re.I)
_TIME = re.compile(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(am|pm|AM|PM)?\b")
_AMOUNT = re.compile(r"(?:rs\.?|inr|₹)\s*:?\s*([\d,]+(?:\.\d{1,2})?)|([\d,]+(?:\.\d{1,2})?)\s*(?:/-|rupees)", re.I)
_CHALAN_NO = re.compile(r"chall?an\s*(?:no\.?|number|num|#|id)?\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-]{7,30})", re.I)
_URL = re.compile(r"(?:https?://)?((?:[a-z0-9\-]+\.)+[a-z]{2,})(/[^\s]*)?", re.I)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def norm_plate(s: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _find_plate(text: str) -> str:
    up = text.upper()
    known = {norm_plate(t.plate): t.plate for t in TRUCKS.values()}
    flat = norm_plate(up)
    for k, plate in known.items():  # a fleet plate anywhere in the text, however it is spaced
        if k in flat:
            return plate
    for m in _PLATE.finditer(up):
        cand = norm_plate(m.group(0))
        if re.fullmatch(r"[A-Z]{2}\d{1,2}[A-Z]{0,4}\d{3,4}", cand) and not cand.startswith(("RS", "INR")):
            return m.group(0).strip()
    return ""


def _find_when(text: str) -> float | None:
    d = None
    m = _DATE.search(text)
    if m:
        if m.group(4):
            y, mo, da = int(m.group(4)), int(m.group(5)), int(m.group(6))
        else:
            da, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            y += 2000 if y < 100 else 0
        d = (y, mo, da)
    else:
        m = _DATE_WORDS.search(text)
        if m:
            d = (int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1)))
    if d is None:
        return None
    hh = mm = ss = 0
    t = _TIME.search(text)
    if t:
        hh, mm, ss = int(t.group(1)), int(t.group(2)), int(t.group(3) or 0)
        ampm = (t.group(4) or "").lower()
        if ampm == "pm" and hh < 12:
            hh += 12
        elif ampm == "am" and hh == 12:
            hh = 0
    try:
        return datetime(d[0], d[1], d[2], hh, mm, ss, tzinfo=IST).timestamp()
    except ValueError:
        return None


def parse_sms(text: str) -> dict:
    """Read the fields of an e-challan SMS (or any pasted chalan text).

    Messages differ by state and change over time, so this is tolerant and every field may be
    missing; the form shows what was read for the owner to check. It also flags links that are
    not government sites: fake "pay your challan" messages are a known scam.
    """
    text = (text or "").strip()
    out: dict[str, Any] = {"plate": "", "truck_id": None, "ts": None, "amount": None, "chalan_no": "",
                           "offence": "", "offence_text": "", "place": "", "warnings": []}
    if not text:
        return out
    out["plate"] = _find_plate(text)
    t = truck_for_plate(out["plate"])
    out["truck_id"] = t.id if t else None
    out["ts"] = _find_when(text)
    for m in _AMOUNT.finditer(text):
        raw = (m.group(1) or m.group(2) or "").replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        if 50 <= v <= 500000:
            out["amount"] = v
            break
    m = _CHALAN_NO.search(text)
    if m and re.search(r"\d", m.group(1)) and norm_plate(m.group(1)) != norm_plate(out["plate"]):
        out["chalan_no"] = m.group(1).rstrip(".,")
    m = re.search(r"(?:for\s+(?:the\s+)?violation\s+of|violation\s+of|offen[cs]e\s*[:\-]|for)\s*[:\-]?\s*(.+?)"
                  r"(?:\s+(?:on|at|dated|dt\.?|issued|against|of\s+rs|amount|fine|penalty|is|has|vide)\b|[.;,\n]|$)",
                  text, re.I)
    if m:
        out["offence_text"] = m.group(1).strip(" .,:-")[:160]
    out["offence"] = classify(out["offence_text"]) or classify(text)
    m = re.search(r"(?:\bat|location|place|near)\s*[:\-]?\s+([A-Za-z0-9][A-Za-z0-9 ,.'()\-/]{2,80}?)(?:\s+on\b|\s+dated\b|\s+at\s+\d|[.;\n]|$)", text, re.I)
    if m and not re.fullmatch(r"[\d:\s]+(am|pm)?", m.group(1), re.I):
        out["place"] = m.group(1).strip(" ,.")
    for m in _URL.finditer(text):
        host = m.group(1).lower()
        if "." not in host or re.fullmatch(r"[\d.]+", host) or not re.search(r"[a-z]", host.split(".")[-1]):
            continue
        if not (host.endswith(".gov.in") or host.endswith(".nic.in")):
            out["warnings"].append(
                f"The link goes to {host}, which is not a government site (those end in .gov.in). "
                "Do not pay through it; check the chalan on echallan.parivahan.gov.in instead."
            )
    if out["plate"] and not out["truck_id"]:
        out["warnings"].append(f"{out['plate']} is not one of your trucks. Check the number: it may be someone else's chalan or a fake message.")
    return out


def truck_for_plate(plate: str | None):
    k = norm_plate(plate)
    if not k:
        return None
    for t in TRUCKS.values():
        if norm_plate(t.plate) == k:
            return t
    return None


# ─── speed limits ────────────────────────────────────────────────────────────

# Maximum speeds for goods vehicles (category N), MoRTH notification S.O. 1522(E), 6 April 2018:
# 80 km/h on expressways and on four-lane divided roads, 60 km/h on other roads and inside
# municipal limits. A state or city may set lower limits on a stretch; those are not in our data.
# The same notification says no action is taken within 5 % of the limit.
LIMIT_DIVIDED = 80.0
LIMIT_OTHER = 60.0
TOLERANCE = 1.05


def limit_for(edge: geo.Edge) -> tuple[float, str]:
    """The national limit for a goods vehicle on this road, and the basis for it."""
    name = f"{edge.road} {edge.ref}".lower()
    if edge.hw == "motorway" or "expressway" in name:
        return LIMIT_DIVIDED, "expressway"
    divided = edge.oneway != 0 or edge.lanes >= 4
    highway = re.search(r"\bnh\s?\d|\bne\s?\d|national highway", name) is not None
    if edge.hw in ("trunk", "primary") and divided or (highway and (divided or not edge.hw)):
        return LIMIT_DIVIDED, "divided highway"
    return LIMIT_OTHER, "other road"


# ─── the log ─────────────────────────────────────────────────────────────────

WARN_KINDS = ("restriction_alert", "lane_drift", "harsh_brake", "reroute")
WARN_LABEL = {
    "restriction_alert": "warned about a restriction ahead",
    "lane_drift": "warned about lane drift",
    "harsh_brake": "noted harsh braking",
    "reroute": "offered a new route",
}
BEFORE_S = 30 * 60  # warnings this long before the chalan count
GPS_NEAR_S = 10 * 60  # a breadcrumb this close in time places the truck
SPEED_NEAR_S = 120  # breadcrumbs this close in time give its speed
FAR_KM = 3.0  # GPS this far from the place on the chalan makes it doubtful
PHOTO_MAX_BYTES = 2_000_000
PHOTOS_PER_CHALAN = 4


def _ist(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, IST)


def _hhmm(ts: float) -> str:
    return _ist(ts).strftime("%H:%M")


class ChalanLog:
    """The chalan log and the driver shifts, stored in the app's database."""

    def __init__(self, store: "Store") -> None:
        from .identity import Vault

        self.store = store
        self.db = store.db
        self.vault = Vault(os.environ.get("FACE_PHOTO_KEY"))  # photos are encrypted at rest

    # ─── drivers ──────────────────────────────────────────────────────

    def driver_at(self, truck_id: str, ts: float) -> dict:
        """Who was driving ``truck_id`` at ``ts``: a recorded shift, else the assigned driver."""
        row = self.db.execute(
            "SELECT driver, started, ended FROM driver_shifts WHERE truck_id=? AND started<=? "
            "AND (ended IS NULL OR ended>?) ORDER BY started DESC LIMIT 1",
            (truck_id, ts, ts),
        ).fetchone()
        if row:
            return {"name": row["driver"], "source": "shift", "since": row["started"], "until": row["ended"]}
        t = TRUCKS.get(truck_id)
        return {"name": t.driver if t else "", "source": "assigned", "since": None, "until": None}

    def set_driver(self, truck_id: str, driver: str, started: float | None = None, note: str = "") -> dict:
        """``driver`` takes ``truck_id`` from ``started`` (default now). The open shift ends then."""
        if truck_id not in TRUCKS:
            raise KeyError(truck_id)
        driver = (driver or "").strip()[:80]
        if not driver:
            raise ValueError("driver name is empty")
        started = float(started or time.time())
        with self.store.lock:
            self.db.execute(
                "UPDATE driver_shifts SET ended=? WHERE truck_id=? AND started<? AND (ended IS NULL OR ended>?)",
                (started, truck_id, started, started),
            )
            # A later shift already recorded bounds this one.
            nxt = self.db.execute(
                "SELECT MIN(started) FROM driver_shifts WHERE truck_id=? AND started>?", (truck_id, started)
            ).fetchone()[0]
            self.db.execute(
                "INSERT INTO driver_shifts (truck_id, driver, started, ended, note, created_at) VALUES (?,?,?,?,?,?)",
                (truck_id, driver, started, nxt, (note or "")[:200], time.time()),
            )
            self.db.commit()
            self.store.log(truck_id, "driver_change", {"driver": driver, "from": started})
        return self.driver_at(truck_id, started)

    def drivers(self) -> list[dict]:
        now = time.time()
        out = []
        for tid, t in TRUCKS.items():
            cur = self.driver_at(tid, now)
            shifts = self.db.execute(
                "SELECT driver, started, ended, note FROM driver_shifts WHERE truck_id=? ORDER BY started DESC LIMIT 5", (tid,)
            ).fetchall()
            out.append({"truck_id": tid, "plate": t.plate, "assigned": t.driver, "current": cur,
                        "shifts": [dict(r) for r in shifts]})
        return out

    # ─── analysis ─────────────────────────────────────────────────────

    def analyse(self, truck_id: str | None, ts: float, offence: str = "", lat: float | None = None,
                lng: float | None = None, plate: str = "", points: list[dict] | None = None) -> dict:
        """Who was driving, what the truck was doing and the likely reason, at ``ts``.

        ``points`` replaces the stored GPS history (used only for the sample chalans, whose
        sample GPS must not mix with real history that other features read)."""
        a: dict[str, Any] = {"made_at": time.time(), "findings": [], "doubts": []}
        if not truck_id:
            a["driver"] = {"name": "", "source": "unknown"}
            a["doubts"].append(f"{plate or 'This vehicle'} is not one of your trucks, so there is no driver or trip to match. "
                               "Check the vehicle number: it may be someone else's chalan or a fake message.")
            a["reason"] = self._reason(offence, [], a)
            a["summary"] = a["doubts"][0]
            return a
        t = TRUCKS[truck_id]
        with self.store.lock:
            a["driver"] = self.driver_at(truck_id, ts)
            trip = self.db.execute(
                "SELECT id, started, ended, km, roads, status FROM trips WHERE truck_id=? AND started<=? "
                "AND (ended IS NULL OR ended>=?) ORDER BY started DESC LIMIT 1",
                (truck_id, ts, ts - 300),
            ).fetchone()
            near = points if points is not None else self.db.execute(
                "SELECT ts, lat, lng, speed, status, trip_id FROM gps_points WHERE truck_id=? AND ts BETWEEN ? AND ? ORDER BY ts",
                (truck_id, ts - GPS_NEAR_S, ts + GPS_NEAR_S),
            ).fetchall()
            evs = self.db.execute(
                "SELECT ts, kind, detail FROM events WHERE truck_id=? AND ts BETWEEN ? AND ? ORDER BY ts",
                (truck_id, ts - BEFORE_S, ts + 60),
            ).fetchall()
        a["trip"] = None
        if trip:
            roads = json.loads(trip["roads"] or "[]")
            a["trip"] = {"id": trip["id"], "started": trip["started"], "ended": trip["ended"], "km": trip["km"],
                         "roads": roads[:6], "status": trip["status"]}
        # Where the truck was, and how fast.
        pos, gap = None, None
        if near:
            best = min(near, key=lambda r: abs(r["ts"] - ts))
            pos, gap = (best["lat"], best["lng"]), best["ts"] - ts
        a["at"] = None
        if pos or lat is not None:
            here = pos if pos else (lat, lng)
            at: dict[str, Any] = {"lat": here[0], "lng": here[1], "from": "gps" if pos else "chalan",
                                  "gap_s": round(gap) if gap is not None else None}
            anchor = roadnet.nearest(here[0], here[1], 0.5)
            edge = geo.EDGES.get(anchor.edge_id) if anchor else None
            if edge:
                limit, basis = limit_for(edge)
                at.update({"road": edge.road or edge.ref or "", "edge_id": edge.id, "limit_kmh": limit, "limit_basis": basis})
            speeds = [(r["speed"] or 0.0) * 3.6 for r in near if abs(r["ts"] - ts) <= SPEED_NEAR_S and r["speed"] is not None]
            if speeds:
                at["speed_kmh"] = round(max(speeds))
                at["speed_points"] = len(speeds)
                at["simulated"] = any(r["status"] in ("sim", "sample") for r in near)
            a["at"] = at
            if pos and lat is not None and lng is not None:
                off = geo.haversine_km(pos, (lat, lng))
                at["km_from_chalan_place"] = round(off, 1)
                if off > FAR_KM:
                    a["doubts"].append(f"GPS put the truck {off:.0f} km from the place on the chalan at {_hhmm(ts)}. "
                                       "Check the time and the vehicle number before paying.")
        # Warnings in the 30 minutes before.
        warned = []
        for e in evs:
            if e["kind"] not in WARN_KINDS:
                continue
            d = json.loads(e["detail"] or "{}")
            w = {"ts": e["ts"], "kind": e["kind"], "text": WARN_LABEL.get(e["kind"], e["kind"]),
                 "minutes_before": round((ts - e["ts"]) / 60), "sample": bool(d.get("sample"))}
            r = self.store.restrictions.get(d.get("restriction") or "")
            if r is not None:
                w["text"] = f"warned: {_kind_label(r.kind)}{_value(r)} ahead"
                w["restriction"] = r.id
                if a["at"]:
                    w["km_from_chalan"] = round(geo.haversine_km((a["at"]["lat"], a["at"]["lng"]), (r.lat, r.lng)), 1)
            warned.append(w)
        a["warnings_before"] = warned
        # Rules in force at that spot and hour.
        rules = []
        when = _ist(ts)
        if a["at"]:
            here = (a["at"]["lat"], a["at"]["lng"])
            for r in self.store.restrictions.values():
                if not r.active or geo.haversine_km(here, (r.lat, r.lng)) > 1.0:
                    continue
                if r.kind in ("timed_ban", "no_entry", "road_closed", "weight_limit", "axle_limit", "low_clearance", "police_check"):
                    rules.append({"kind": r.kind, "label": _kind_label(r.kind) + _value(r), "source": r.source,
                                  "applies": r.blocks(t, when) if r.kind != "police_check" else False,
                                  "window": r.window, "id": r.id,
                                  "km": round(geo.haversine_km(here, (r.lat, r.lng)), 2)})
            eid = a["at"].get("edge_id")
            for rule in roadnet.zones().get(eid, []) if eid else []:
                rules.append({"kind": "city_rule", "label": rule.get("name", "city truck hours"), "source": "city rule",
                              "applies": roadnet._rule_active(rule, t, when), "window": rule.get("window", ""),
                              "verified": bool(rule.get("verified")), "id": rule.get("id")})
        a["rules"] = rules
        a["findings"] = self._findings(t, offence, a)
        a["reason"] = self._reason(offence, a["findings"], a)
        a["summary"] = self._summary(t, a)
        return a

    def _findings(self, t: geo.Truck, offence: str, a: dict) -> list[dict]:
        f: list[dict] = []
        at = a.get("at") or {}
        if "speed_kmh" in at and "limit_kmh" in at:
            sp, lim = at["speed_kmh"], at["limit_kmh"]
            if sp > lim * TOLERANCE:
                f.append({"code": "over_speed", "strength": "strong",
                          "text": f"GPS showed {sp} km/h on {at.get('road') or 'this road'}, where goods vehicles may do {lim:.0f} km/h ({at['limit_basis']})."})
            elif offence == "over_speed":
                f.append({"code": "over_speed", "strength": "against",
                          "text": f"GPS showed at most {sp} km/h around that time; the national limit there is {lim:.0f} km/h. "
                                  "A lower local limit may apply, so check the speed on the chalan."})
            if sp < 3 and offence in ("parking", ""):
                f.append({"code": "parking", "strength": "some", "text": "The truck was standing still at that time."})
        elif offence == "over_speed":
            f.append({"code": "over_speed", "strength": "unknown", "text": "No GPS speed recorded at that time to check the speed."})
        for r in a.get("rules", []):
            if not r["applies"]:
                continue
            if r["kind"] in ("timed_ban", "city_rule", "no_entry", "road_closed"):
                extra = f" ({r['window']})" if r.get("window") else ""
                f.append({"code": "no_entry", "strength": "strong" if r["kind"] != "city_rule" or r.get("verified") else "some",
                          "text": f"The truck was on a road with {r['label']}{extra} in force at that hour."})
            elif r["kind"] in ("weight_limit", "axle_limit"):
                f.append({"code": "overload", "strength": "some",
                          "text": f"{r['label'].capitalize()} there, and this truck is {t.gvw_t:.0f} t loaded (as registered with us)."})
            elif r["kind"] == "low_clearance":
                f.append({"code": "over_dimension", "strength": "some",
                          "text": f"{r['label'].capitalize()} there; this truck is {t.height_m} m tall."})
        if offence == "overload" and not any(x["code"] == "overload" for x in f):
            f.append({"code": "overload", "strength": "unknown",
                      "text": "We do not record the load on each trip, so overloading cannot be checked here: compare with the loading slip."})
        # Warnings the driver had, and whether they were about this spot.
        for w in a.get("warnings_before", []):
            if w["minutes_before"] < 0:
                continue
            same_place = w.get("km_from_chalan") is not None and w["km_from_chalan"] <= 1.5
            if w["kind"] == "restriction_alert" and (same_place or offence in ("no_entry", "overload", "over_dimension")):
                f.append({"code": "ignored_warning", "strength": "strong" if same_place else "some",
                          "text": f"Saathi {w['text']} at {_hhmm(w['ts'])}, {w['minutes_before']} min before"
                                  + (", at the same spot." if same_place else ".")})
            elif w["kind"] in ("lane_drift", "harsh_brake"):
                f.append({"code": "dangerous" if w["kind"] == "harsh_brake" else "lane", "strength": "some",
                          "text": f"Saathi {w['text']} at {_hhmm(w['ts'])}, {w['minutes_before']} min before."})
            elif w["kind"] == "reroute":
                f.append({"code": "ignored_warning", "strength": "some",
                          "text": f"Saathi {w['text']} at {_hhmm(w['ts'])}, {w['minutes_before']} min before."})
        if a.get("trip") is None and a.get("at") is None:
            f.append({"code": "no_trip", "strength": "some",
                      "text": "No trip or GPS was recorded for this truck at that time, so it may have been parked or driven without the app."})
        return f

    def _reason(self, offence: str, findings: list[dict], a: dict) -> dict:
        o = OFFENCES.get(offence)
        backing = [x for x in findings if x["code"] == offence and x["strength"] in ("strong", "some")]
        against = [x for x in findings if x["code"] == offence and x["strength"] == "against"]
        ignored = any(x["code"] == "ignored_warning" for x in findings)
        if o and o.code != "other":
            supported = True if backing else (False if against else None)
            text = o.label
            if ignored:
                text += ", after a warning from Saathi"
            return {"code": o.code, "label": o.label, "text": text, "usually": o.usually, "supported": supported,
                    "source": "chalan"}
        # No offence given (or "other"): the strongest thing the data shows.
        order = {"strong": 0, "some": 1}
        cands = sorted((x for x in findings if x["strength"] in order and x["code"] in OFFENCES), key=lambda x: order[x["strength"]])
        if cands:
            c = OFFENCES[cands[0]["code"]]
            return {"code": c.code, "label": c.label, "text": f"Probably {c.label.lower()}" + (", after a warning from Saathi" if ignored else ""),
                    "usually": c.usually, "supported": None, "source": "data"}
        label = o.label if o else "Not known"
        return {"code": offence or "", "label": label, "text": "Not clear from the trip data" if not o else label,
                "usually": o.usually if o else "either", "supported": None, "source": "none"}

    def _summary(self, t: geo.Truck, a: dict) -> str:
        d = a["driver"]
        who = d["name"] or "An unknown driver"
        how = " (recorded shift)" if d["source"] == "shift" else " (assigned driver; no shift recorded)"
        where = ""
        if a.get("at") and a["at"].get("road"):
            where = f" on {a['at']['road']}"
        elif a.get("trip") and a["trip"]["roads"]:
            where = f" on a trip via {', '.join(a['trip']['roads'][:2])}"
        r = a["reason"]
        why = r["text"]
        lead = [x for x in a["findings"] if x["code"] in (r["code"], "ignored_warning") and x["strength"] in ("strong", "some", "against")]
        s = f"{who}{how} was driving {t.id} ({t.plate}){where}. Reason: {why}."
        if lead:
            s += " " + lead[0]["text"]
        if a["doubts"]:
            s += " Doubt: " + a["doubts"][0]
        return s

    # ─── the log itself ───────────────────────────────────────────────

    def add(self, data: dict) -> dict:
        """Record a chalan. ``data`` may carry ``sms`` (pasted text, read with parse_sms) and any
        field typed by the owner (those win over what the SMS gave)."""
        parsed = parse_sms(data.get("sms") or "") if data.get("sms") else {}
        get = lambda k, default=None: data.get(k) if data.get(k) not in (None, "") else parsed.get(k, default)  # noqa: E731
        truck_id = data.get("truck_id") or None
        plate = (get("plate") or "").strip()
        if truck_id and truck_id not in TRUCKS:
            raise KeyError(truck_id)
        if not truck_id:
            tk = truck_for_plate(plate)
            truck_id = tk.id if tk else None
        if truck_id and not plate:
            plate = TRUCKS[truck_id].plate
        if not truck_id and not plate:
            raise ValueError("Say which truck (or the vehicle number on the chalan).")
        ts = get("ts")
        if ts is None:
            raise ValueError("Give the date and time on the chalan.")
        ts = float(ts)
        if ts > 1e12:  # milliseconds from a browser
            ts /= 1000.0
        if ts > time.time() + 86400:
            raise ValueError("The chalan time is in the future.")
        offence_text = (get("offence_text") or "").strip()[:200]
        offence = data.get("offence") or parsed.get("offence") or classify(offence_text)
        if offence and offence not in OFFENCES:
            offence = "other"
        lat, lng = data.get("lat"), data.get("lng")
        lat = float(lat) if lat not in (None, "") else None
        lng = float(lng) if lng not in (None, "") else None
        place = (get("place") or "").strip()[:120]
        if place and lat is None:
            lat, lng = _locate(place)
        amount = get("amount")
        amount = float(amount) if amount not in (None, "") else None
        a = self.analyse(truck_id, ts, offence, lat, lng, plate, points=data.get("_points"))
        a["doubts"].extend(w for w in parsed.get("warnings", []) if w not in a["doubts"])
        if parsed.get("warnings") and not a["summary"].count("Doubt"):
            a["summary"] += " Doubt: " + parsed["warnings"][0]
        cid = f"C{uuid.uuid4().hex[:8]}"
        now = time.time()
        source = data.get("source") or ("sms" if data.get("sms") else "manual")
        with self.store.lock:
            self.db.execute(
                "INSERT INTO chalans (id, truck_id, plate, driver, driver_source, ts, place, lat, lng, offence, offence_text, "
                "amount, chalan_no, status, charged_to, paid, source, note, sms, created_at, updated_at, analysis) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, truck_id, plate, a["driver"]["name"], a["driver"]["source"], ts, place, lat, lng, offence or "",
                 offence_text, amount, (get("chalan_no") or "")[:40], "reviewed" if source == "sample" else "new", "", 0, source, (data.get("note") or "")[:500],
                 (data.get("sms") or "")[:2000], now, now, json.dumps(a)),
            )
            self.db.commit()
            self.store.log(truck_id, "chalan", {"chalan": cid, "driver": a["driver"]["name"], "reason": a["reason"]["label"],
                                                "amount": amount, **({"sample": True} if source == "sample" else {})})
        return self.get(cid)

    def reanalyse(self, cid: str) -> dict | None:
        row = self._row(cid)
        if row is None:
            return None
        old = json.loads(row["analysis"] or "{}")
        a = self.analyse(row["truck_id"], row["ts"], row["offence"], row["lat"], row["lng"], row["plate"])
        # Raw GPS is pruned after 30 days: never replace a picture that had GPS with one that lost it.
        if old.get("at") and old["at"].get("from") == "gps" and not (a.get("at") and a["at"].get("from") == "gps"):
            return self.get(cid)
        a["doubts"].extend(d for d in old.get("doubts", []) if d not in a["doubts"] and "not a government site" in d)
        with self.store.lock:
            self.db.execute("UPDATE chalans SET analysis=?, driver=?, driver_source=?, updated_at=? WHERE id=?",
                            (json.dumps(a), a["driver"]["name"], a["driver"]["source"], time.time(), cid))
            self.db.commit()
        return self.get(cid)

    UPDATABLE = {"status": ("new", "reviewed", "disputed"), "charged_to": ("", "driver", "owner"), "paid": (0, 1, True, False)}

    def update(self, cid: str, changes: dict) -> dict | None:
        if self._row(cid) is None:
            return None
        sets, vals = [], []
        for k, allowed in self.UPDATABLE.items():
            if k in changes:
                v = changes[k]
                if v not in allowed:
                    raise ValueError(f"{k} must be one of {allowed}")
                sets.append(f"{k}=?")
                vals.append(int(v) if k == "paid" else v)
        if "note" in changes:
            sets.append("note=?")
            vals.append(str(changes["note"] or "")[:500])
        if sets:
            with self.store.lock:
                self.db.execute(f"UPDATE chalans SET {', '.join(sets)}, updated_at=? WHERE id=?", (*vals, time.time(), cid))
                self.db.commit()
        return self.get(cid)

    def delete(self, cid: str) -> bool:
        with self.store.lock:
            n = self.db.execute("DELETE FROM chalans WHERE id=?", (cid,)).rowcount
            self.db.execute("DELETE FROM chalan_photos WHERE chalan_id=?", (cid,))
            self.db.commit()
        return bool(n)

    def _row(self, cid: str):
        with self.store.lock:
            return self.db.execute("SELECT * FROM chalans WHERE id=?", (cid,)).fetchone()

    def _view(self, r, photos: list[int]) -> dict:
        d = {k: r[k] for k in ("id", "truck_id", "plate", "driver", "driver_source", "ts", "place", "lat", "lng", "offence",
                               "offence_text", "amount", "chalan_no", "status", "charged_to", "source", "note", "created_at")}
        d["paid"] = bool(r["paid"])
        d["analysis"] = json.loads(r["analysis"] or "{}")
        d["offence_label"] = OFFENCES[r["offence"]].label if r["offence"] in OFFENCES else ""
        d["photos"] = photos
        return d

    def get(self, cid: str) -> dict | None:
        r = self._row(cid)
        if r is None:
            return None
        with self.store.lock:
            ph = [p["id"] for p in self.db.execute("SELECT id FROM chalan_photos WHERE chalan_id=? ORDER BY id", (cid,)).fetchall()]
        return self._view(r, ph)

    def list(self, truck_id: str | None = None, limit: int = 100) -> dict:
        with self.store.lock:
            if truck_id:
                rows = self.db.execute("SELECT * FROM chalans WHERE truck_id=? ORDER BY ts DESC LIMIT ?", (truck_id, limit)).fetchall()
            else:
                rows = self.db.execute("SELECT * FROM chalans ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
            photos: dict[str, list[int]] = {}
            for p in self.db.execute("SELECT id, chalan_id FROM chalan_photos ORDER BY id").fetchall():
                photos.setdefault(p["chalan_id"], []).append(p["id"])
        items = [self._view(r, photos.get(r["id"], [])) for r in rows]
        by_driver: dict[str, dict] = {}
        for c in items:
            k = c["driver"] or "Unknown"
            s = by_driver.setdefault(k, {"driver": k, "count": 0, "amount": 0.0, "unpaid": 0.0, "after_warning": 0})
            s["count"] += 1
            s["amount"] += c["amount"] or 0.0
            s["unpaid"] += 0.0 if c["paid"] else (c["amount"] or 0.0)
            s["after_warning"] += any(f["code"] == "ignored_warning" for f in c["analysis"].get("findings", []))
        return {"chalans": items, "by_driver": sorted(by_driver.values(), key=lambda s: -s["count"]),
                "new": sum(1 for c in items if c["status"] == "new" and c["source"] != "sample"),
                "offences": [{"code": o.code, "label": o.label, "usually": o.usually} for o in OFFENCES.values()]}

    # ─── photos ───────────────────────────────────────────────────────

    def add_photo(self, cid: str, data_url: str) -> int:
        if self._row(cid) is None:
            raise KeyError(cid)
        m = re.match(r"data:(image/(?:jpeg|png|webp));base64,(.+)$", data_url or "", re.S)
        if not m:
            raise ValueError("Send the photo as a JPEG, PNG or WebP data URL.")
        raw = base64.b64decode(m.group(2), validate=False)
        if len(raw) > PHOTO_MAX_BYTES:
            raise ValueError("The photo is too large (2 MB at most).")
        kind = m.group(1)
        real = {"image/jpeg": raw[:3] == b"\xff\xd8\xff", "image/png": raw[:8] == b"\x89PNG\r\n\x1a\n", "image/webp": raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"}
        if not real[kind]:
            raise ValueError("That file is not the kind of photo it says it is.")
        with self.store.lock:
            n = self.db.execute("SELECT COUNT(*) FROM chalan_photos WHERE chalan_id=?", (cid,)).fetchone()[0]
            if n >= PHOTOS_PER_CHALAN:
                raise ValueError(f"A chalan keeps at most {PHOTOS_PER_CHALAN} photos.")
            self.db.execute("INSERT INTO chalan_photos (chalan_id, mime, data, bytes, created_at) VALUES (?,?,?,?,?)",
                            (cid, m.group(1), self.vault.seal(raw), len(raw), time.time()))
            self.db.commit()
            pid = self.db.execute("SELECT MAX(id) FROM chalan_photos WHERE chalan_id=?", (cid,)).fetchone()[0]
        return int(pid)

    def photo(self, cid: str, pid: int) -> tuple[str, bytes] | None:
        with self.store.lock:
            r = self.db.execute("SELECT mime, data FROM chalan_photos WHERE id=? AND chalan_id=?", (pid, cid)).fetchone()
        data = self.vault.open_any(r["data"]) if r else None
        return (r["mime"], data) if data is not None else None

    # ─── sample chalans for the demo ──────────────────────────────────

    def seed_samples(self) -> None:
        """Two sample chalans on the sample trip history, so the panel has something to show.
        Marked as samples everywhere, like the rest of the sample history. Only once per database."""
        with self.store.lock:
            done = self.db.execute("SELECT COUNT(*) FROM events WHERE kind='chalan_samples'").fetchone()[0]
            if done or self.db.execute("SELECT COUNT(*) FROM chalans").fetchone()[0]:
                return
            self.store.log(None, "chalan_samples", {"sample": True})
            trips = self.db.execute("SELECT id, truck_id, started, ended FROM trips WHERE status='done' AND id NOT LIKE 'live-%' "
                                    "ORDER BY started DESC").fetchall()
        try:
            self._seed_speeding(trips)
            self._seed_lane(trips)
        except Exception as exc:  # samples are a nicety; never stop the server for them
            logger.warning("could not add sample chalans: {}", exc)

    def _seed_speeding(self, trips) -> None:
        trip = next((r for r in trips if r["truck_id"] == "T2"), None)
        lt = self.store.trucks.get("T2")
        if trip is None or lt is None or lt.route is None or lt.route.km < 6:
            return
        # A short stretch of sample GPS along T2's usual route, too fast. It is used for this
        # chalan's analysis only and never written to the GPS history.
        mid = (trip["started"] + trip["ended"]) / 2
        km0 = min(lt.route.km * 0.4, lt.route.km - 3)
        points = []
        for i in range(-20, 21):
            speed_ms = 26.0 if -5 <= i <= 5 else 20.0  # 94 km/h around the chalan time, 72 before and after
            lat, lng = lt.route.position_at(km0 + i * 0.03)
            points.append({"ts": mid + i * 6, "lat": lat, "lng": lng, "speed": speed_ms, "status": "sample", "trip_id": trip["id"]})
        self.add({"_points": points, "truck_id": "T2", "ts": mid, "offence": "over_speed", "offence_text": "Over speeding (sample)",
                  "amount": 2000, "chalan_no": "SAMPLE-0001", "source": "sample",
                  "note": "Sample chalan for the demo, not a real fine."})

    def _seed_lane(self, trips) -> None:
        with self.store.lock:
            ev = self.db.execute("SELECT ts, truck_id FROM events WHERE kind='lane_drift' AND truck_id != 'T2' ORDER BY ts DESC LIMIT 1").fetchone()
        if ev is None:
            return
        self.add({"truck_id": ev["truck_id"], "ts": ev["ts"] + 7 * 60, "offence": "lane", "offence_text": "Lane violation (sample)",
                  "amount": 500, "chalan_no": "SAMPLE-0002", "source": "sample",
                  "note": "Sample chalan for the demo, not a real fine."})


def _kind_label(kind: str) -> str:
    from .store import KIND_LABEL_EN

    return KIND_LABEL_EN.get(kind, kind.replace("_", " "))


def _value(r) -> str:
    if r.value is None:
        return ""
    unit = {"low_clearance": " m", "weight_limit": " t", "axle_limit": " t"}.get(r.kind, "")
    return f" {r.value:g}{unit}"


def _locate(place: str) -> tuple[float | None, float | None]:
    """The place named on a chalan, from the built-in list only (no network on the request path)."""
    try:
        from . import places

        hits = places.builtin_search(place, 1)
        if hits and hits[0][0] >= 1.5:
            p = hits[0][1]
            return p.lat, p.lng
    except Exception:
        pass
    return None, None
