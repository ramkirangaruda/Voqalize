"""Turn-by-turn steps for a route: where the driver must do something, and what.

A route is a chain of road pieces (OpenStreetMap ways split at junctions). Most joins between
pieces need no action: the road simply goes on. A join becomes a step when:

  - the route turns at a junction (three or more roads meet and the heading changes a lot),
  - the route leaves a main road for a slip road ("keep left for the exit"), or joins one
    from a slip road ("merge onto NH44"),
  - the route keeps straight but the road it is on becomes a different road ("continue onto
    Hosur Road"); flyovers, underpasses and bridges that carry their own name for a few
    hundred metres do not count, because the driver stays on the same road.

Each step says where it is (km along the route and a point), what to do (``type`` and
``mod``, the same words OSRM uses so a page can map them to arrows) and onto which road.
The page turns these into words in the driver's language and into the arrow on the banner.
Everything here is computed from the route alone, so it costs nothing per poll once cached.
"""

from __future__ import annotations

import math
import re

from . import geo

# Flyovers, underpasses and bridges: their own name for a short stretch, same road for the driver.
STRUCTURE = re.compile(r"\b(flyover|underpass|overpass|bridge|elevated|subway|grade separator)\b", re.I)
GENERIC = {"Road", "Highway", "Expressway", "Main road", "Local road", ""}
LOOK_KM = 0.04  # heading measured over the last and next 40 m, so a kink in the drawing is not a turn
MERGE_KM = 0.06  # joins closer than 60 m are one step to the driver

_DEGREE: dict[str, int] | None = None
_DEGREE_FOR: int | None = None


def node_degree(node_id: str) -> int:
    """How many road pieces meet at a node: 3 or more is a junction."""
    global _DEGREE, _DEGREE_FOR
    if _DEGREE is None or _DEGREE_FOR != id(geo.EDGES):
        deg: dict[str, int] = {}
        for e in geo.EDGES.values():
            deg[e.a] = deg.get(e.a, 0) + 1
            deg[e.b] = deg.get(e.b, 0) + 1
        _DEGREE, _DEGREE_FOR = deg, id(geo.EDGES)
    return _DEGREE.get(node_id, 0)


def reset() -> None:
    global _DEGREE
    _DEGREE = None


def bearing(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Compass bearing from a to b in degrees (0 north, 90 east)."""
    la1, la2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    y = math.sin(dl) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def turn_angle(b_in: float, b_out: float) -> float:
    """Signed change of heading, -180..180: negative is to the left, positive to the right."""
    return (b_out - b_in + 540.0) % 360.0 - 180.0


def modifier(angle: float) -> str:
    a = abs(angle)
    if a < 20:
        return "straight"
    side = "right" if angle > 0 else "left"
    if a < 50:
        return f"slight {side}"
    if a < 135:
        return side
    if a < 165:
        return f"sharp {side}"
    return "uturn"


def _is_link(e: geo.Edge) -> bool:
    return e.hw.endswith("_link")


def _major(e: geo.Edge) -> bool:
    return e.hw in ("motorway", "trunk", "primary")


def _ids(e: geo.Edge) -> set[str]:
    """The names a road piece answers to: its name and its highway number. Empty for links and
    unnamed pieces, which belong to no road of their own."""
    if _is_link(e) or e.road in GENERIC:
        return set()
    ids = {geo.road_key(e.road)}
    if e.ref:
        ids.add(geo.road_key("", e.ref))
    return ids


def _key(e: geo.Edge) -> str:
    """What counts as 'the same road' for guidance: highway number, else name; generic labels
    and links have no identity of their own."""
    if _is_link(e):
        return "~link"
    if e.road in GENERIC:
        return "~" + (e.hw or "road")
    return geo.road_key(e.road, e.ref)


def _shared_node(e1: geo.Edge, e2: geo.Edge) -> str | None:
    for n in (e1.a, e1.b):
        if n in (e2.a, e2.b):
            return n
    return None


def _label(e: geo.Edge) -> str:
    return "" if e.road in GENERIC or _is_link(e) else e.road


def _road_after(route: geo.Route, i: int) -> str:
    """The name of the road the route is on after span i, looking past links, unnamed pieces and
    short flyovers (the first real name within 3 km)."""
    k_start = route.spans[i][1]
    for eid, k0, k1 in route.spans[i:]:
        if k0 - k_start > 3.0:
            break
        e = geo.EDGES[eid]
        name = _label(e)
        if name and not (STRUCTURE.search(name) and k1 - k0 < 1.5):
            return name
    return _label(geo.EDGES[route.spans[i][0]])


def steps(route: geo.Route) -> list[dict]:
    """The route's turn-by-turn steps, first ('depart') to last ('arrive')."""
    cached = route.__dict__.get("_steps")
    if cached is not None and cached[0] == len(route.spans):
        return cached[1]
    out = _build(route)
    route.__dict__["_steps"] = (len(route.spans), out)
    return out


def _point(route: geo.Route, km: float) -> list[float]:
    lat, lng = route.position_at(km)
    return [round(lat, 6), round(lng, 6)]


def _build(route: geo.Route) -> list[dict]:
    if not route.spans or route.km <= 0:
        return []
    out: list[dict] = []
    first = geo.EDGES[route.spans[0][0]]
    b0 = bearing(route.position_at(0.0), route.position_at(min(route.km, LOOK_KM * 2)))
    out.append({"km": 0.0, "type": "depart", "angle": 0.0, "road": _road_after(route, 0), "bearing": round(b0), "at": _point(route, 0.0)})

    # Which road the driver is "on", as a set of identities (name and highway number), so that
    # "NH44" and "NH44 Hosur Road" are one road. Flyovers, links and unnamed pieces keep it.
    on = _ids(first) or ({geo.road_key(out[0]["road"])} if out[0]["road"] else set())
    for i in range(len(route.spans) - 1):
        eid1, _, k = route.spans[i]
        eid2 = route.spans[i + 1][0]
        e1, e2 = geo.EDGES[eid1], geo.EDGES[eid2]
        if eid1 == eid2:
            continue
        b_in = bearing(route.position_at(max(0.0, k - LOOK_KM)), route.position_at(k))
        b_out = bearing(route.position_at(k), route.position_at(min(route.km, k + LOOK_KM)))
        angle = turn_angle(b_in, b_out)
        node = _shared_node(e1, e2)
        junction = node is not None and node_degree(node) >= 3
        structure = bool(STRUCTURE.search(e2.road)) and not _is_link(e2)
        ids2 = _ids(e2)
        new_road = bool(ids2) and not structure and not (ids2 & on)

        kind: str | None = None
        if not _is_link(e1) and _is_link(e2) and junction:
            kind = "turn" if abs(angle) >= 50 else ("ramp" if _major(e1) else "fork")
        elif _is_link(e1) and not _is_link(e2):
            if abs(angle) >= 50 and junction:
                kind = "turn"
            elif junction or new_road:
                kind = "merge"
        elif junction and abs(angle) >= 50:
            kind = "turn"
        elif junction and abs(angle) >= 20 and (new_road or _major(e1) != _major(e2)):
            kind = "fork"  # the route takes the branch that bends away
        elif new_road and _run_km(route, i + 1) >= 0.5 and not (on and _rejoins(route, i + 1, on)):
            kind = "continue" if abs(angle) < 20 else "turn"

        if ids2 and not structure and (new_road is False or _run_km(route, i + 1) >= 0.3):
            on = ids2  # a 100 m piece of a crossing highway does not make it "our" road
        if kind is None:
            continue
        step = {"km": round(k, 3), "type": kind, "angle": angle, "b_in": b_in, "road": _road_after(route, i + 1), "bearing": round(b_out), "at": _point(route, k)}
        prev = out[-1]
        if k - prev["km"] < MERGE_KM:
            # Joins a few metres apart (crossing a divided road, a short slip): one step.
            if prev["type"] == "depart":
                prev.update({"road": step["road"], "bearing": step["bearing"]})
                continue
            # The turn as the driver feels it: heading before the first join to heading after the
            # last one (adding the two angles would count the short piece between them twice).
            total = turn_angle(prev["b_in"], b_out) if "b_in" in prev else prev["angle"] + angle
            if abs(total) < 20 and "turn" not in (prev["type"], kind) and prev["type"] != "continue":
                out.pop()  # out and back onto the same line: nothing to do
                continue
            prev.update({"angle": total, "road": step["road"], "bearing": step["bearing"]})
            if kind == "turn" or abs(total) >= 50:
                prev["type"] = "turn"
            continue
        out.append(step)

    # "Continue onto X" or "merge onto X" right after a step that already named X says nothing new.
    kept: list[dict] = []
    for s in out:
        prev = kept[-1] if kept else None
        if prev and s["type"] in ("continue", "merge") and s["road"] and geo.road_key(s["road"]) == geo.road_key(prev["road"] or "") and s["km"] - prev["km"] < 2.0:
            continue
        kept.append(s)
    out[:] = kept

    for s in out:
        s.pop("b_in", None)
        s["mod"] = modifier(s.pop("angle", 0.0))
        if s["type"] in ("ramp", "fork", "merge") and s["mod"] in ("left", "right", "sharp left", "sharp right"):
            s["mod"] = "slight " + s["mod"].split()[-1]
        if s["type"] in ("ramp", "fork") and s["mod"] == "straight":
            s["mod"] = "slight right" if s.get("_side", 1) > 0 else "slight left"
        if s["type"] == "continue" and s["mod"] != "straight":
            s["type"] = "turn"
    out.append({"km": round(route.km, 3), "type": "arrive", "mod": "straight", "road": "", "bearing": None, "at": _point(route, route.km)})
    return out


def _strength(mod: str) -> int:
    return {"straight": 0, "slight left": 1, "slight right": 1, "left": 2, "right": 2, "sharp left": 3, "sharp right": 3, "uturn": 4}.get(mod, 0)


def _rejoins(route: geo.Route, i: int, on: set[str]) -> bool:
    """Does the route come back to the road it is on within 1 km of span i (a short stretch that
    happens to carry another name, such as a shared piece of a crossing highway)?"""
    start = route.spans[i][1]
    for eid, k0, _ in route.spans[i + 1 :]:
        if k0 - start > 1.0:
            return False
        if _ids(geo.EDGES[eid]) & on:
            return True
    return False


def _run_km(route: geo.Route, i: int) -> float:
    """How long the route stays on the road of span i (same name or number, structures included)."""
    key = _key(geo.EDGES[route.spans[i][0]])
    start = route.spans[i][1]
    end = route.spans[i][2]
    for eid, k0, k1 in route.spans[i + 1 :]:
        e = geo.EDGES[eid]
        if _key(e) == key or STRUCTURE.search(e.road):
            end = k1
        else:
            break
    return end - start
