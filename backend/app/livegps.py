"""Live GPS: turn a stream of phone fixes into "where is the truck on its route", and
notice when it has left the route.

One call to :func:`step` per fix. It is pure: it reads the truck's tracking state and
route, and returns a :class:`Decision`. The store applies the decision.

What it does, in order
----------------------
1. **Filter.** Drop fixes that are too inaccurate, old, or physically impossible (a jump of
   hundreds of metres in a second). Three impossible jumps in a row are taken as real (the
   phone was out of signal, or the device clock was fixed) and tracking restarts there.
2. **Follow the route.** Project the fix onto the planned route near where the truck was.
   Close enough means the truck is on its route and progress moves forward. Progress never
   goes backwards, so jitter at a red light cannot undo distance already driven.
3. **Notice a departure.** Several moving fixes in a row away from the route mean the driver
   took another road. Then find which road the truck is on (the nearest roads, scored by
   distance and by whether the road runs the way the truck is heading) so the store can
   replan from there.

What it cannot do: it does not know about traffic, and it trusts the phone's accuracy
figure. On a flyover over another road, or two roads side by side within about 30 m,
it can pick the wrong one for a few fixes. The heading check reduces that, it does not
remove it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import geo, roadnet

MAX_ACCURACY_M = 60.0
MAX_SPEED_MS = 45.0  # 162 km/h: no truck; a faster apparent move is a GPS glitch
JUMP_RESET_AFTER = 3  # impossible jumps in a row that we accept as real
OFF_ROUTE_FIXES = 3  # moving fixes in a row away from the route before we call it
REROUTE_COOLDOWN_S = 10.0
MIN_MOVING_MS = 1.0
BACK_ALLOW_KM = 0.15  # how far behind the last progress we still search the route
AHEAD_KM = 2.5  # how far ahead of the last progress we search first
ARRIVE_M = 60.0


@dataclass
class Fix:
    lat: float
    lng: float
    ts: float  # seconds since 1970 (the phone's GPS time)
    acc: float | None = None  # metres
    speed: float | None = None  # m/s
    bearing: float | None = None  # degrees

    @classmethod
    def from_dict(cls, d: dict) -> "Fix":
        t = d.get("t") or d.get("ts")
        ts = (t / 1000.0 if t and t > 1e11 else t) if t else None
        return cls(float(d["lat"]), float(d["lng"]), ts, d.get("acc"), d.get("speed"), d.get("bearing"))


@dataclass
class GpsState:
    last_ts: float = 0.0
    last: tuple[float, float] | None = None
    jumps: int = 0
    off_count: int = 0
    last_reroute_ts: float = 0.0
    edge_id: str | None = None  # the road we last decided the truck is on
    fixes: int = 0
    rejected: int = 0
    speed_ms: float = 0.0
    bearing: float | None = None
    acc: float | None = None
    status: str = "waiting"  # waiting | on_route | off_route | off_network | stopped | stale


@dataclass
class Decision:
    accepted: bool
    reason: str = ""
    status: str = "waiting"
    km: float | None = None  # progress along the route
    lat: float | None = None  # position to show (snapped to the route when on it)
    lng: float | None = None
    lateral_m: float | None = None
    arrived: bool = False
    reroute_from: roadnet.Anchor | None = None
    heading: str | None = None  # 'a' or 'b': which end of that road the truck is heading to


def _tolerance_m(acc: float | None) -> float:
    return max(30.0, min(70.0, 1.5 * (acc or 10.0) + 15.0))


def _project(route: geo.Route, lat: float, lng: float, k_lo: float, k_hi: float) -> tuple[float, float] | None:
    """(lateral km, km along the route) of the closest point on the route between km k_lo and
    k_hi, or None if the route has no point in that window."""
    best: tuple[float, float] | None = None
    pts, cum = route.points, route.cum_km
    for i in range(len(pts) - 1):
        if cum[i + 1] < k_lo:
            continue
        if cum[i] > k_hi:
            break
        d, f = geo._point_segment_km((lat, lng), pts[i], pts[i + 1])
        if best is None or d < best[0]:
            best = (d, cum[i] + f * (cum[i + 1] - cum[i]))
    return best


def _angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def pick_road(lat: float, lng: float, fix: Fix, prev_edge: str | None) -> tuple[roadnet.Anchor, str | None] | None:
    """Which road is the truck on, and which end is it heading to?

    Score = distance (in units of the fix's accuracy) plus a penalty when the road runs
    across the truck's heading, with a small bonus for staying on the previous road.
    """
    sigma = max(10.0, fix.acc or 10.0) / 1000.0
    moving = (fix.speed or 0.0) >= 2.0 and fix.bearing is not None
    best: tuple[float, roadnet.Candidate, str | None] | None = None
    for c in roadnet.candidates(lat, lng, max_km=0.09):
        edge = geo.EDGES[c.anchor.edge_id]
        heading: str | None = None
        score = (c.dist_km / sigma) ** 2
        if moving:
            fwd = _angle_diff(fix.bearing, c.bearing)
            rev = 180.0 - fwd
            along_ab = fwd <= 90.0
            heading = "b" if along_ab else "a"
            off = min(fwd, rev)
            score += (off / 35.0) ** 2
            if edge.oneway == 1 and not along_ab or edge.oneway == -1 and along_ab:
                score += 6.0  # driving against a one-way is possible (GPS error) but unlikely
        if c.anchor.edge_id == prev_edge:
            score -= 0.7
        if best is None or score < best[0]:
            best = (score, c, heading)
    if best is None:
        return None
    return best[1].anchor, best[2]


def step(state: GpsState, route: geo.Route | None, km: float, fix: Fix, now: float) -> Decision:
    """Process one fix. Updates ``state``; returns what the store should do."""
    if fix.ts is None:
        fix.ts = now
    # 1. filter ─────────────────────────────────────────────
    if fix.acc is not None and fix.acc > MAX_ACCURACY_M:
        state.rejected += 1
        return Decision(False, "low_accuracy", state.status)
    if fix.ts <= state.last_ts:
        state.rejected += 1
        return Decision(False, "old", state.status)
    here = (fix.lat, fix.lng)
    dt = fix.ts - state.last_ts if state.last_ts else None
    moved_km = geo.haversine_km(state.last, here) if state.last else 0.0
    if state.last and dt and moved_km > 0.1 and moved_km * 1000.0 / dt > MAX_SPEED_MS:
        state.jumps += 1
        if state.jumps < JUMP_RESET_AFTER:
            state.rejected += 1
            return Decision(False, "jump", state.status)
        state.off_count = 0  # accepted as a real move: start matching afresh
    state.jumps = 0
    state.fixes += 1
    state.last_ts, state.last = fix.ts, here
    state.acc = fix.acc
    state.bearing = fix.bearing if fix.bearing is not None else state.bearing
    speed = fix.speed if fix.speed is not None else (moved_km * 1000.0 / dt if dt else 0.0)
    state.speed_ms = speed
    moving = speed >= MIN_MOVING_MS or moved_km * 1000.0 > 15.0

    if route is None or not route.points:
        # No plan to follow: just report where we are and which road.
        hit = pick_road(fix.lat, fix.lng, fix, state.edge_id)
        if hit:
            state.edge_id = hit[0].edge_id
        state.status = "stopped" if not moving else "on_route" if hit else "off_network"
        return Decision(True, "", state.status, None, fix.lat, fix.lng)

    # 2. follow the route ───────────────────────────────────
    tol_km = _tolerance_m(fix.acc) / 1000.0
    allowed_ahead = AHEAD_KM + (max(0.0, dt or 0.0) * MAX_SPEED_MS / 1000.0 if dt and dt > 5 else 0.0)
    hit = _project(route, fix.lat, fix.lng, km - BACK_ALLOW_KM, km + allowed_ahead)
    if hit is None or hit[0] > tol_km:
        # Not near the part we expected. Look at the whole route before calling it a departure:
        # after a signal gap the truck can be well ahead.
        full = _project(route, fix.lat, fix.lng, 0.0, route.km)
        if full is not None and full[0] <= tol_km and full[1] >= km - BACK_ALLOW_KM:
            hit = full
    if hit is not None and hit[0] <= tol_km:
        along = max(km, hit[1])
        state.off_count = 0
        state.status = "on_route" if moving or along > km else "stopped"
        lat, lng = route.position_at(along)
        arrived = geo.haversine_km((lat, lng), route.points[-1]) * 1000.0 <= ARRIVE_M and along >= route.km - 0.15
        eid = route.edge_at(along)
        if eid:
            state.edge_id = eid[0]
        return Decision(True, "", state.status, along, lat, lng, hit[0] * 1000.0, arrived)

    # 3. off the route ──────────────────────────────────────
    lateral_m = (hit[0] * 1000.0) if hit else None
    if moving:
        state.off_count += 1
    state.status = "off_route"
    if state.off_count < OFF_ROUTE_FIXES or now - state.last_reroute_ts < REROUTE_COOLDOWN_S:
        return Decision(True, "", "off_route", None, fix.lat, fix.lng, lateral_m)
    road = pick_road(fix.lat, fix.lng, fix, state.edge_id)
    if road is None:
        state.status = "off_network"
        return Decision(True, "no_road_here", "off_network", None, fix.lat, fix.lng, lateral_m)
    anchor, heading = road
    state.last_reroute_ts = now
    state.off_count = 0
    state.edge_id = anchor.edge_id
    return Decision(True, "left_route", "off_route", None, anchor.lat, anchor.lng, lateral_m, False, anchor, heading)
