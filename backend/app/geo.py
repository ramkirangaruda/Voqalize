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
from dataclasses import dataclass, field

EARTH_KM = 6371.0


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

    def points(self, nodes: dict[str, Node], forward: bool = True) -> list[tuple[float, float]]:
        pts = [nodes[self.a].pos, *self.via, nodes[self.b].pos]
        return pts if forward else list(reversed(pts))

    def km(self, nodes: dict[str, Node]) -> float:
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


TRUCKS: dict[str, Truck] = {
    t.id: t
    for t in [
        Truck("T1", "HR 55 AK 4821", "Gurpreet Singh", 4.2, 31.0, 3.4, "hi"),
        Truck("T2", "DL 1L AB 2290", "Ramesh Yadav", 3.4, 16.0, 5.2, "hi"),
        Truck("T3", "TN 09 BX 7712", "Murugan K", 3.6, 19.0, 4.6, "ta"),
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

    @property
    def active(self) -> bool:
        return self.disputes <= self.confirms

    def blocks(self, truck: Truck) -> bool:
        if not self.active:
            return False
        if self.kind == "low_clearance" and self.value is not None:
            return self.value < truck.height_m + 0.1
        if self.kind == "weight_limit" and self.value is not None:
            return self.value < truck.gvw_t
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

    @property
    def km(self) -> float:
        return self.cum_km[-1] if self.cum_km else 0.0

    @property
    def roads(self) -> list[str]:
        out: list[str] = []
        for eid, _, _ in self.spans:
            r = EDGES[eid].road
            if not out or out[-1] != r:
                out.append(r)
        return out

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
        return any(eid == edge_id and k1 > after_km for eid, _, k1 in self.spans)

    def as_dict(self) -> dict:
        return {
            "points": [[round(p[0], 5), round(p[1], 5)] for p in self.points],
            "km": round(self.km, 2),
            "hours": round(self.hours, 3),
            "roads": self.roads,
        }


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


def blocked_edges(truck: Truck, restrictions: list[Restriction]) -> set[str]:
    return {r.edge_id for r in restrictions if r.edge_id and r.blocks(truck)}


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
    """The edge a reported location lies on, or None if it is off the demo network."""
    best: tuple[float, str] | None = None
    for e in EDGES.values():
        pts = e.points(NODES)
        for i in range(len(pts) - 1):
            d, _ = _point_segment_km((lat, lng), pts[i], pts[i + 1])
            if best is None or d < best[0]:
                best = (d, e.id)
    if best and best[0] <= max_km:
        return best[1]
    return None


def km_along(route: Route, lat: float, lng: float) -> float | None:
    """Distance along the route of the point closest to (lat, lng), if within 1.5 km."""
    best: tuple[float, float] | None = None
    for i in range(len(route.points) - 1):
        d, f = _point_segment_km((lat, lng), route.points[i], route.points[i + 1])
        k = route.cum_km[i] + f * (route.cum_km[i + 1] - route.cum_km[i])
        if best is None or d < best[0]:
            best = (d, k)
    if best and best[0] <= 1.5:
        return best[1]
    return None


def graph_geojson() -> dict:
    return {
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
