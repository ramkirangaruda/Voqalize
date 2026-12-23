"""A tiny truck road graph for the Delhi NCR demo corridor, and a truck-aware router.

This is demo data. The node positions follow real highways (NH44, the Outer Ring
Road, NH48, NH9, UER-II, the Dwarka Expressway and the KMP Expressway) closely
enough to draw on a map, but the geometry is hand-traced and simplified. It is not
survey data and must not be used for real navigation.

The router is plain Dijkstra over travel time. A restriction that a truck cannot
pass (a low underpass for a tall truck, a weight limit for a heavy one, a closed
road) removes its edge for that truck only.
"""

from __future__ import annotations

import heapq
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

EARTH_KM = 6371.0
IST = timezone(timedelta(hours=5, minutes=30))


_MARG = re.compile(r"\b(marg|rd)\b\.?")


def road_key(label: str, ref: str = "") -> str:
    """What makes two road labels the same road: the highway number when there is one, else the
    name with "Marg" read as "Road" (OpenStreetMap has both for one Delhi road)."""
    if ref:
        return ref.lower().replace(" ", "")
    return " ".join(_MARG.sub("road", label.lower()).replace("-", " ").split())


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1 = map(math.radians, a)
    lat2, lng2 = map(math.radians, b)
    d = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * EARTH_KM * math.asin(math.sqrt(d))


def polyline_km(points: list[tuple[float, float]]) -> float:
    return sum(haversine_km(points[i], points[i + 1]) for i in range(len(points) - 1))


@dataclass(frozen=True)
class Node:
    id: str
    name: str
    lat: float
    lng: float

    @property
    def pos(self) -> tuple[float, float]:
        return (self.lat, self.lng)


@dataclass(frozen=True)
class Edge:
    id: str
    a: str
    b: str
    road: str
    speed_kmh: float
    # Intermediate shape points between node a and node b (exclusive).
    via: tuple[tuple[float, float], ...] = ()
    # Extra detail that real (OpenStreetMap) roads carry. The hand-drawn demo roads leave these at defaults.
    hw: str = ""  # OSM highway class: motorway, trunk, primary, ...
    length_km: float = 0.0
    oneway: int = 0  # 1: only from a to b, -1: only from b to a, 0: both ways
    toll: bool = False
    surface: str = ""
    lanes: int = 0
    bridge: bool = False
    tunnel: bool = False
    hgv_destination: bool = False  # signed "trucks for local delivery only"
    ref: str = ""

    def points(self, nodes: dict[str, Node], forward: bool = True) -> list[tuple[float, float]]:
        pts = [nodes[self.a].pos, *self.via, nodes[self.b].pos]
        return pts if forward else list(reversed(pts))

    def km(self, nodes: dict[str, Node]) -> float:
        if self.length_km > 0:
            return self.length_km
        return polyline_km(self.points(nodes))


NODES: dict[str, Node] = {
    n.id: n
    for n in [
        Node("KUN", "Kundli border", 28.8780, 77.1180),
        Node("ALI", "Alipur", 28.7980, 77.1380),
        Node("MUK", "Mukarba Chowk", 28.7290, 77.1530),
        Node("PEE", "Peeragarhi", 28.6800, 77.0930),
        Node("DHK", "Dhaula Kuan", 28.5920, 77.1630),
        Node("MAH", "Mahipalpur", 28.5450, 77.1290),
        Node("GTL", "Kherki Daula toll", 28.3950, 76.9820),
        Node("MAN", "Manesar", 28.3570, 76.9380),
        Node("BAW", "Bawana", 28.7920, 77.0420),
        Node("MUN", "Mundka", 28.6830, 77.0300),
        Node("DWK", "Dwarka Sector 21", 28.5520, 77.0580),
        Node("BAH", "Bahadurgarh", 28.6830, 76.9350),
        Node("ASA", "KMP Asaudha", 28.6960, 76.8380),
        Node("FAR", "KMP Farrukhnagar", 28.4500, 76.8250),
    ]
}

EDGES: dict[str, Edge] = {
    e.id: e
    for e in [
        Edge("E1", "KUN", "ALI", "NH44", 50, ((28.8400, 77.1260),)),
        Edge("E2", "ALI", "MUK", "NH44", 40, ((28.7620, 77.1450),)),
        Edge("E3", "MUK", "PEE", "Outer Ring Road", 30, ((28.7050, 77.1250),)),
        Edge("E4", "PEE", "DHK", "Ring Road", 25, ((28.6500, 77.1150), (28.6200, 77.1450))),
        Edge("E5", "DHK", "MAH", "NH48", 35, ((28.5700, 77.1450),)),
        Edge("E6", "MAH", "GTL", "NH48", 45, ((28.5000, 77.0900), (28.4400, 77.0300))),
        Edge("E7", "GTL", "MAN", "NH48", 55, ()),
        Edge("E8", "KUN", "ASA", "KMP Expressway", 50, ((28.8600, 77.0500), (28.8100, 76.9700), (28.7500, 76.8900))),
        Edge("E9", "ASA", "FAR", "KMP Expressway", 50, ((28.6000, 76.8150), (28.5200, 76.8150))),
        Edge("E10", "FAR", "MAN", "KMP Expressway", 50, ((28.4000, 76.8700),)),
        Edge("E11", "PEE", "MUN", "NH9 Rohtak Road", 30, ()),
        Edge("E12", "MUN", "BAH", "NH9 Rohtak Road", 40, ((28.6850, 76.9800),)),
        Edge("E13", "BAH", "ASA", "Bahadurgarh link", 35, ()),
        Edge("E14", "ALI", "BAW", "UER-II", 50, ((28.7980, 77.0900),)),
        Edge("E15", "BAW", "MUN", "UER-II", 50, ((28.7400, 77.0350),)),
        Edge("E16", "MUN", "DWK", "UER-II", 50, ((28.6200, 77.0400),)),
        Edge("E17", "DWK", "GTL", "Dwarka Expressway", 55, ((28.5000, 77.0300), (28.4400, 77.0000))),
    ]
}

START = "KUN"
END = "MAN"


@dataclass
class Truck:
    id: str
    plate: str
    driver: str
    height_m: float
    gvw_t: float
    mileage_kmpl: float
    lang: str = "hi"
    axle_t: float = 8.0  # heaviest axle in tonnes (an estimate for the demo trucks)
    home: str = "NCR"  # which city region the truck is based in


TRUCKS: dict[str, Truck] = {
    t.id: t
    for t in [
        Truck("T1", "HR 55 AK 4821", "Gurpreet Singh", 4.2, 31.0, 3.4, "hi", axle_t=10.0),
        Truck("T2", "DL 1L AB 2290", "Ramesh Yadav", 3.4, 16.0, 5.2, "hi", axle_t=7.0),
        Truck("T3", "TN 09 BX 7712", "Murugan K", 3.6, 19.0, 4.6, "ta", axle_t=8.0),
        Truck("T4", "KA 01 AC 5530", "Manjunath G", 3.8, 21.0, 4.4, "kn", axle_t=8.5, home="BLR"),
    ]
}


@dataclass
class Restriction:
    id: str
    kind: str  # low_clearance | weight_limit | road_closed | no_entry | police_check | accident | pothole | construction
    value: float | None
    lat: float
    lng: float
    edge_id: str | None
    note: str
    source: str  # "seed" or "driver"
    reported_by: str | None = None
    created_at: float = 0.0
    client_ref: str | None = None
    # What the shared knowledge base keeps beyond the pin: the driver's own words,
    # how many drivers confirmed it, how many said it is gone, and when it was last
    # confirmed. A report with more "gone" than "confirmed" stops counting.
    text: str = ""
    confirms: int = 1
    disputes: int = 0
    last_confirmed: float = 0.0
    window: str = ""  # a daily no-trucks window such as "06:00-22:00" (OSM hgv:conditional)

    @property
    def active(self) -> bool:
        return self.disputes <= self.confirms

    def in_window(self, now=None) -> bool:
        """True when ``now`` (default: the current time in India) falls inside the daily window."""
        if not self.window:
            return False
        m = re.fullmatch(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", self.window)
        if not m:
            return False
        t = now or datetime.now(IST)
        cur = t.hour * 60 + t.minute
        a = int(m.group(1)) * 60 + int(m.group(2))
        b = int(m.group(3)) * 60 + int(m.group(4))
        return a <= cur < b if a <= b else (cur >= a or cur < b)

    def blocks(self, truck: Truck, now=None) -> bool:
        if not self.active:
            return False
        if self.kind == "low_clearance" and self.value is not None:
            return self.value < truck.height_m + 0.1
        if self.kind == "weight_limit" and self.value is not None:
            return self.value < truck.gvw_t
        if self.kind == "axle_limit" and self.value is not None:
            return self.value < truck.axle_t
        if self.kind == "timed_ban":
            return self.in_window(now)
        return self.kind in ("road_closed", "no_entry")

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "value": self.value,
            "lat": self.lat,
            "lng": self.lng,
            "edge_id": self.edge_id,
            "note": self.note,
            "source": self.source,
            "reported_by": self.reported_by,
            "created_at": self.created_at,
            "text": self.text,
            "confirms": self.confirms,
            "disputes": self.disputes,
            "last_confirmed": self.last_confirmed or self.created_at,
            "active": self.active,
            "window": self.window,
            # Set when a driver or the fleet desk confirmed a sign seen in a street photo.
            "from_sign": self.client_ref[4:] if (self.client_ref or "").startswith("mly:") else None,
        }


@dataclass
class Route:
    """A drawn path: the line, cumulative km per point, and which edge covers which km.

    ``spans`` lists (edge id, km where it starts, km where it ends) along the route. A
    rerouted path can begin part-way along an edge, so spans are stored rather than
    derived from whole edges.
    """

    points: list[tuple[float, float]] = field(default_factory=list)
    cum_km: list[float] = field(default_factory=list)
    spans: list[tuple[str, float, float]] = field(default_factory=list)
    hours: float = 0.0
    toll_km: float = 0.0
    zones: list[dict] = field(default_factory=list)  # city truck rules this route still passes through

    @property
    def km(self) -> float:
        return self.cum_km[-1] if self.cum_km else 0.0

    GENERIC = ("Road", "Highway", "Expressway", "Main road", "Local road")

    def _road_km(self) -> list[tuple[str, float]]:
        """Road labels in travel order with the km driven on each (consecutive pieces merged)."""
        out: list[list] = []
        for eid, k0, k1 in self.spans:
            r = EDGES[eid].road
            if out and out[-1][0] == r:
                out[-1][1] += k1 - k0
            else:
                out.append([r, k1 - k0])
        return [(r, k) for r, k in out]

    @property
    def roads(self) -> list[str]:
        """The roads this route follows, in order. On real data, unnamed pieces and tiny
        links are left out so the list reads like a driver would say it."""
        legs = self._road_km()
        named = [(r, k) for r, k in legs if r not in self.GENERIC]
        legs = named or legs
        if self.km > 5:
            kept = [(r, k) for r, k in legs if k >= 0.3]
            legs = kept or legs
        out: list[str] = []
        for r, _ in legs:
            if not out or out[-1] != r:
                out.append(r)
        return out

    @property
    def roads_by_km(self) -> list[str]:
        """The same roads, longest stretch first: the ones worth naming out loud."""
        tot: dict[str, float] = {}
        for r, k in self._road_km():
            tot[r] = tot.get(r, 0.0) + k
        keep = set(self.roads)
        return [r for r, _ in sorted(tot.items(), key=lambda x: -x[1]) if r in keep]

    def main_roads(self, limit: int = 3) -> list[str]:
        """The few roads that carry most of the trip, in the order they are driven.

        A real route through a city crosses dozens of OpenStreetMap names: every flyover and
        underpass is its own way, a highway changes name ("NH48", "NH48 Delhi-Gurugram
        Expressway", "NH48 Mahipalpur Flyover") and one road is mapped twice ("Mahatma Gandhi
        Marg" and "Mahatma Gandhi Road"). Pieces of the same highway number, or of the same
        name, count as one road; the label shown is the one driven longest. Roads shorter than
        a tenth of the trip (and 2 km) are left out unless nothing else is left."""
        groups: dict[str, dict] = {}
        for eid, k0, k1 in self.spans:
            e = EDGES[eid]
            if e.road in self.GENERIC:
                continue
            key = road_key(e.road, e.ref)
            g = groups.get(key)
            if g is None:
                g = groups[key] = {"km": 0.0, "labels": {}, "mid": 0.0}
            g["km"] += k1 - k0
            g["mid"] += (k0 + k1) / 2 * (k1 - k0)  # km-weighted position, for the travel order
            g["labels"][e.road] = g["labels"].get(e.road, 0.0) + (k1 - k0)
        if not groups:
            return self.roads[:limit]
        floor = max(2.0, 0.1 * self.km) if self.km > 5 else 0.0
        ranked = sorted(groups, key=lambda k: -groups[k]["km"])
        picked = [k for k in ranked if groups[k]["km"] >= floor][:limit] or ranked[: min(limit, 2)]
        picked.sort(key=lambda k: groups[k]["mid"] / (groups[k]["km"] or 1.0))
        return [max(groups[k]["labels"].items(), key=lambda x: x[1])[0] for k in picked]

    def position_at(self, km: float) -> tuple[float, float]:
        if not self.points:
            return NODES[START].pos
        km = max(0.0, min(km, self.km))
        for i in range(len(self.points) - 1):
            k0, k1 = self.cum_km[i], self.cum_km[i + 1]
            if k1 >= km:
                f = 0.0 if k1 == k0 else (km - k0) / (k1 - k0)
                a, b = self.points[i], self.points[i + 1]
                return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        return self.points[-1]

    def edge_at(self, km: float) -> tuple[str, float, float] | None:
        for span in self.spans:
            if km <= span[2] + 1e-9:
                return span
        return self.spans[-1] if self.spans else None

    def uses_edge(self, edge_id: str, after_km: float = 0.0) -> bool:
        ends = self.__dict__.get("_edge_end")
        if ends is None or ends[0] != len(self.spans):
            by: dict[str, float] = {}
            for eid, _, k1 in self.spans:
                by[eid] = max(by.get(eid, 0.0), k1)
            ends = (len(self.spans), by)
            self.__dict__["_edge_end"] = ends
        return ends[1].get(edge_id, -1.0) > after_km

    def as_dict(self) -> dict:
        return {
            "points": [[round(p[0], 5), round(p[1], 5)] for p in self.points],
            "km": round(self.km, 2),
            "hours": round(self.hours, 3),
            "roads": self.roads,
            "main_roads": self.main_roads(),
            "toll_km": round(self.toll_km, 1),
            "zones": self.zones,
            "steps": self.steps(),
        }

    def steps(self) -> list[dict]:
        """Turn-by-turn steps (see guidance.py), worked out once per route."""
        from . import guidance

        return guidance.steps(self)


def build_route(steps: list[tuple[str, bool]], head: list[tuple[float, float]] | None = None, head_edge: str | None = None) -> Route:
    """Join whole edges into a route. ``head`` is an optional partial first stretch (the
    rest of the edge the truck is on), which ends where the first step begins."""
    pts: list[tuple[float, float]] = list(head or [])
    spans: list[tuple[str, float, float]] = []
    hours = 0.0
    if head and len(head) > 1 and head_edge:
        hk = polyline_km(head)
        spans.append((head_edge, 0.0, hk))
        hours += hk / EDGES[head_edge].speed_kmh
    for eid, fwd in steps:
        e = EDGES[eid]
        seg = e.points(NODES, fwd)
        k0 = polyline_km(pts) if pts else 0.0
        pts.extend(seg if not pts else seg[1:])
        spans.append((eid, k0, k0 + e.km(NODES)))
        hours += e.km(NODES) / e.speed_kmh
    cum = [0.0]
    for i in range(len(pts) - 1):
        cum.append(cum[-1] + haversine_km(pts[i], pts[i + 1]))
    return Route(points=pts, cum_km=cum, spans=spans, hours=hours)


def shortest_route(
    start: str, end: str, truck: Truck, restrictions: list[Restriction], avoid_edges: set[str] | None = None
) -> Route | None:
    """Fastest route from node ``start`` to node ``end`` that the truck can legally pass."""
    steps = shortest_steps(start, end, truck, restrictions, avoid_edges)
    return None if steps is None else build_route(steps)


def blocked_edges(truck: Truck, restrictions, now=None) -> set[str]:
    return {r.edge_id for r in restrictions if r.edge_id and r.blocks(truck, now)}


def shortest_steps(
    start: str, end: str, truck: Truck, restrictions: list[Restriction], avoid_edges: set[str] | None = None
) -> list[tuple[str, bool]] | None:
    if start == end:
        return []
    blocked = blocked_edges(truck, restrictions) | (avoid_edges or set())
    adj: dict[str, list[tuple[str, str, bool, float]]] = {}
    for e in EDGES.values():
        if e.id in blocked:
            continue
        t = e.km(NODES) / e.speed_kmh
        adj.setdefault(e.a, []).append((e.b, e.id, True, t))
        adj.setdefault(e.b, []).append((e.a, e.id, False, t))
    dist = {start: 0.0}
    prev: dict[str, tuple[str, str, bool]] = {}
    heap = [(0.0, start)]
    while heap:
        d, n = heapq.heappop(heap)
        if n == end:
            break
        if d > dist.get(n, math.inf):
            continue
        for m, eid, fwd, t in adj.get(n, []):
            nd = d + t
            if nd < dist.get(m, math.inf):
                dist[m] = nd
                prev[m] = (n, eid, fwd)
                heapq.heappush(heap, (nd, m))
    if end not in dist:
        return None
    steps: list[tuple[str, bool]] = []
    n = end
    while n != start:
        p, eid, fwd = prev[n]
        steps.append((eid, fwd))
        n = p
    steps.reverse()
    return steps


def _point_segment_km(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    """Distance from p to segment ab in km, and the fraction along ab of the closest point.

    Uses a local equirectangular projection, which is accurate enough at city scale.
    """
    lat0 = math.radians(p[0])
    kx = 111.32 * math.cos(lat0)
    ky = 110.57
    ax, ay = (a[1] - p[1]) * kx, (a[0] - p[0]) * ky
    bx, by = (b[1] - p[1]) * kx, (b[0] - p[0]) * ky
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    f = 0.0 if L2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / L2))
    cx, cy = ax + f * dx, ay + f * dy
    return math.hypot(cx, cy), f


def nearest_edge(lat: float, lng: float, max_km: float = 1.5) -> str | None:
    """The edge a reported location lies on, or None if it is off the road network."""
    from . import roadnet

    a = roadnet.nearest(lat, lng, max_km)
    return a.edge_id if a else None


def km_along(route: Route, lat: float, lng: float, within_km: float = 1.5) -> float | None:
    """Distance along the route of the point closest to (lat, lng), if within ``within_km``."""
    best: tuple[float, float] | None = None
    for i in range(len(route.points) - 1):
        d, f = _point_segment_km((lat, lng), route.points[i], route.points[i + 1])
        k = route.cum_km[i] + f * (route.cum_km[i + 1] - route.cum_km[i])
        if best is None or d < best[0]:
            best = (d, k)
    if best and best[0] <= within_km:
        return best[1]
    return None


def graph_geojson() -> dict:
    """The hand-drawn demo network is small enough to draw whole. A real road graph is not:
    the page then gets only a summary and draws the route and the pins."""
    if DATASET != "demo":
        return {"dataset": DATASET, "meta": DATASET_META, "nodes": [], "edges": []}
    return {
        "dataset": "demo",
        "meta": {},
        "nodes": [{"id": n.id, "name": n.name, "lat": n.lat, "lng": n.lng} for n in NODES.values()],
        "edges": [
            {
                "id": e.id,
                "road": e.road,
                "points": [[p[0], p[1]] for p in e.points(NODES)],
                "km": round(e.km(NODES), 2),
            }
            for e in EDGES.values()
        ],
    }


# ─── which road network is active ────────────────────────────────────────────

DATASET = "demo"  # "demo" (hand-drawn) or "osm" (real roads from OpenStreetMap)
DATASET_META: dict = {}
OSM_RESTRICTIONS: list = []
ZONES = None  # {edge_id: [rule, ...]} built on first use; see roadnet.zones()
PROFILES: dict = {}
INDEX = None
ADJ = None

DEMO_NODES = dict(NODES)
DEMO_EDGES = dict(EDGES)
ALL_TRUCKS = dict(TRUCKS)

# Cities where the demo trucks start and where they are going by default: (name, lat, lng).
CITY_BOX = {
    "NCR": (27.9, 76.4, 29.2, 77.9),
    "BLR": (12.6, 77.2, 13.4, 78.0),
}
DEFAULT_TRIPS = {
    "T1": (("Kundli border", 28.8780, 77.1180), ("Manesar", 28.3570, 76.9380)),
    "T2": (("Kundli border", 28.8780, 77.1180), ("Manesar", 28.3570, 76.9380)),
    "T3": (("Kundli border", 28.8780, 77.1180), ("Manesar", 28.3570, 76.9380)),
    "T4": (("Peenya Industrial Area", 13.0285, 77.5197), ("Hosur", 12.7409, 77.8253)),
}


def reset_caches() -> None:
    global PROFILES, INDEX, ADJ, ZONES
    ZONES = None
    PROFILES = {}
    INDEX = None
    ADJ = None
    from . import guidance

    guidance.reset()
    _sync_trucks()


def covers(region: str) -> bool:
    """Does the active road network reach this city region?"""
    if DATASET == "demo":
        return region == "NCR"
    s, w, n, e = CITY_BOX[region]
    return any(s <= nd.lat <= n and w <= nd.lng <= e for nd in list(NODES.values())[:: max(1, len(NODES) // 4000)])


def _sync_trucks() -> None:
    TRUCKS.clear()
    for tid, t in ALL_TRUCKS.items():
        if covers(t.home):
            TRUCKS[tid] = t


def use_demo() -> None:
    """Switch back to the small hand-drawn network."""
    global DATASET, DATASET_META
    NODES.clear()
    NODES.update(DEMO_NODES)
    EDGES.clear()
    EDGES.update(DEMO_EDGES)
    DATASET, DATASET_META = "demo", {}
    OSM_RESTRICTIONS.clear()
    reset_caches()


def use_file(path: str) -> dict:
    """Make a saved OpenStreetMap graph the active network. Returns the loaded graph dict."""
    from . import roadnet

    graph = roadnet.load_graph(path)
    roadnet.install(graph)
    return graph


def default_roads_file() -> str | None:
    env = os.environ.get("ROADS_FILE")
    if env == "demo":
        return None
    if env:
        return env
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ("roads.json.gz", "roads.json"):
        p = os.path.join(here, "data", name)
        if os.path.exists(p):
            return p
    return None


def plan_route(origin, dest, truck: Truck, restrictions, heading: str | None = None, avoid: set[str] | None = None, now=None):
    from . import roadnet

    return roadnet.plan(origin, dest, truck, restrictions, heading=heading, avoid=avoid, now=now)


def use_db(url: str | None = None, set_id: str = "default") -> dict | None:
    """Make the road network stored in the database the active one. None if there is none."""
    from . import db as dbmod
    from . import roadnet

    d = dbmod.connect(url)
    try:
        graph = roadnet.load_graph_db(d, set_id)
    finally:
        d.close()
    if graph is None:
        return None
    roadnet.install(graph)
    return graph


_sync_trucks()
_autoload = default_roads_file()
_db_url = os.environ.get("DATABASE_URL", "")
if not _autoload and os.environ.get("ROADS_FILE") != "demo" and _db_url.startswith(("postgres://", "postgresql://")):
    try:
        if use_db(_db_url):
            import logging

            logging.getLogger("saathi").info("road network loaded from the database")
    except Exception as exc:
        import logging

        logging.getLogger("saathi").warning("could not read roads from the database: %s; using the demo network", exc)
        use_demo()
if _autoload:
    try:
        use_file(_autoload)
    except Exception as exc:  # a broken data file must not stop the app: fall back to the demo roads
        import logging

        logging.getLogger("saathi").warning("could not load road data %s: %s; using the demo network", _autoload, exc)
        use_demo()
