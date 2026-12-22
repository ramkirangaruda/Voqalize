"""Real-road support: build a truck road graph from OpenStreetMap data, find the nearest
road to a point, and plan a truck route between any two points on it.

Where the data comes from
-------------------------
``tools/fetch_osm.py`` downloads highways and main roads from OpenStreetMap through the
Overpass API and passes them to :func:`build_graph`, which splits every way into edges at
junctions and keeps the tags a truck cares about. The result is saved as a compressed
JSON file that :func:`load_graph` reads at start-up, so the app needs no internet to
route. OpenStreetMap is volunteer-mapped. In India, ``maxheight``, ``maxweight`` and
truck-ban tags exist on only a small share of roads, so what is here is a floor, not a
complete list. Driver reports are meant to fill the gaps.

How routing works
-----------------
A* over travel time. A road is skipped for a truck when a restriction on it blocks that
truck (see :meth:`geo.Restriction.blocks`) or the road is one-way against us. Roads
signed for local delivery only (``hgv=destination``) cost extra minutes rather than being
banned. Trips can start and end part-way along a road, so a plan is made from an
:class:`Anchor` (a road plus a position along it) to another anchor.
"""

from __future__ import annotations

import gzip
import heapq
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Iterable

from . import geo
from .geo import Edge, Node, Restriction, Route, Truck, haversine_km, polyline_km

# Truck speeds (km/h) used for travel time. These are deliberately lower than car speeds:
# trucks are limited to 80 km/h on expressways and crawl through towns. They are
# planning averages, not measurements.
CLASS_SPEED = {
    "motorway": 55.0,
    "motorway_link": 30.0,
    "trunk": 45.0,
    "trunk_link": 28.0,
    "primary": 38.0,
    "primary_link": 26.0,
    "secondary": 32.0,
    "secondary_link": 24.0,
    "tertiary": 28.0,
    "tertiary_link": 22.0,
    "unclassified": 24.0,
}
MAX_TRUCK_KMH = 60.0
UNPAVED = {"unpaved", "gravel", "dirt", "ground", "sand", "mud", "grass", "compacted", "fine_gravel"}
DESTINATION_PENALTY_H = 0.3  # hgv=destination: allowed for local delivery, so avoid but do not ban

HW_LABEL = {
    "motorway": "Expressway",
    "trunk": "Highway",
    "primary": "Main road",
    "secondary": "Main road",
    "tertiary": "Local road",
    "unclassified": "Local road",
}


# ─── reading OSM tag values ──────────────────────────────────────────────────


def parse_metres(v: str | None) -> float | None:
    """maxheight=4.5, "4.5 m", "4,5", or feet and inches such as 14'6"."""
    if not v:
        return None
    s = v.strip().lower().replace(",", ".")
    m = re.fullmatch(r"(\d+)'\s*(?:(\d+)(?:\.\d+)?\s*\"?)?", s)
    if m:
        return round((int(m.group(1)) * 12 + int(m.group(2) or 0)) * 0.0254, 2)
    m = re.match(r"(\d+(?:\.\d+)?)\s*(m|meter|metre|metres|meters)?\b", s)
    if m and "'" not in s:
        val = float(m.group(1))
        return val if 0.5 <= val <= 15 else None
    return None


def parse_tonnes(v: str | None) -> float | None:
    """maxweight=20, "20 t", "7.5", "15000 kg"."""
    if not v:
        return None
    s = v.strip().lower().replace(",", ".")
    m = re.match(r"(\d+(?:\.\d+)?)\s*(t|tonne|tonnes|kg|lbs)?\b", s)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2)
    if unit == "kg":
        val /= 1000.0
    elif unit == "lbs":
        val *= 0.000453592
    return round(val, 2) if 0.5 <= val <= 200 else None


def _truthy(v: str | None) -> bool:
    return bool(v) and v not in ("no", "false", "0")


def _condition_window(tags: dict) -> str:
    """A simple daily ban such as ``hgv:conditional = no @ (06:00-22:00)``. Returns
    ``"06:00-22:00"`` or "" when the tag is absent or too complex to read."""
    for key in ("hgv:conditional", "access:conditional", "motor_vehicle:conditional", "vehicle:conditional"):
        v = tags.get(key)
        if not v:
            continue
        m = re.match(r"\s*no\s*@\s*\(?\s*(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})\s*\)?\s*$", v)
        if m and ("hgv" in key or "hgv" in v or key != "access:conditional"):
            return f"{m.group(1)}-{m.group(2)}"
    return ""


def _road_label(tags: dict) -> tuple[str, str]:
    ref = (tags.get("ref") or "").split(";")[0].strip()
    ref = re.sub(r"^(NH|SH)\s*", r"\1", ref) if ref else ""
    name = (tags.get("name") or tags.get("name:en") or "").strip()
    hw = tags.get("highway", "")
    if ref and name and tags.get("highway") in ("motorway", "trunk") and name.lower() not in ref.lower():
        return f"{ref} {name}", ref
    if ref:
        return ref, ref
    if name:
        return name, ""
    return HW_LABEL.get(hw.replace("_link", ""), "Road"), ""


def edge_speed(tags: dict) -> float:
    hw = tags.get("highway", "unclassified")
    speed = CLASS_SPEED.get(hw, 24.0)
    m = re.match(r"(\d+)", tags.get("maxspeed", "") or "")
    if m:
        speed = min(speed, max(15.0, int(m.group(1)) * 0.8))
    if tags.get("surface") in UNPAVED or tags.get("tracktype") in ("grade4", "grade5"):
        speed *= 0.6
    lanes = tags.get("lanes")
    if lanes and lanes.isdigit() and int(lanes) == 1 and tags.get("oneway") not in ("yes", "1", "true"):
        speed *= 0.85
    return round(speed, 1)


# ─── building the graph from Overpass data ───────────────────────────────────


def build_graph(elements: list[dict], meta: dict | None = None) -> dict:
    """Overpass elements (ways with geometry and node ids, plus tagged nodes) -> a compact
    JSON-able graph: ``{"meta", "nodes": {id: [lat, lng]}, "edges": [...], "points": [...]}``."""
    ways = [e for e in elements if e.get("type") == "way" and e.get("geometry") and e.get("nodes")]
    uses: Counter = Counter()
    for w in ways:
        ids = w["nodes"]
        for n in ids:
            uses[n] += 1
        uses[ids[0]] += 1  # a way's ends are always graph nodes
        uses[ids[-1]] += 1
    nodes: dict[str, list[float]] = {}
    edges: list[dict] = []
    seen_way: set[int] = set()
    for w in ways:
        if w["id"] in seen_way:
            continue
        seen_way.add(w["id"])
        tags = w.get("tags", {})
        hw = tags.get("highway")
        if hw not in CLASS_SPEED:
            continue
        ids, geom = w["nodes"], w["geometry"]
        if len(ids) != len(geom):
            continue
        oneway = 0
        ow = tags.get("oneway")
        if ow in ("yes", "true", "1") or tags.get("junction") == "roundabout" or hw in ("motorway", "motorway_link") and ow != "no":
            oneway = 1
        elif ow == "-1":
            oneway = -1
        label, ref = _road_label(tags)
        base = {
            "road": label,
            "ref": ref,
            "hw": hw,
            "spd": edge_speed(tags),
            "ow": oneway,
        }
        mh = parse_metres(tags.get("maxheight"))
        mw = parse_tonnes(tags.get("maxweight:hgv") or tags.get("maxweight"))
        ma = parse_tonnes(tags.get("maxaxleload"))
        hgv = tags.get("hgv") or ""
        if tags.get("access") in ("no", "private") and not hgv:
            hgv = "no"
        if hgv in ("no", "destination", "delivery"):
            base["hgv"] = "destination" if hgv in ("destination", "delivery") else "no"
        if mh:
            base["mh"] = mh
        if mw:
            base["mw"] = mw
        if ma:
            base["ma"] = ma
        if _truthy(tags.get("toll")) or tags.get("toll:hgv") == "yes":
            base["toll"] = 1
        if tags.get("surface"):
            base["surf"] = tags["surface"]
        if (tags.get("lanes") or "").isdigit():
            base["lanes"] = int(tags["lanes"])
        if _truthy(tags.get("bridge")):
            base["br"] = 1
        if _truthy(tags.get("tunnel")):
            base["tun"] = 1
        cw = _condition_window(tags)
        if cw:
            base["cw"] = cw
        start = 0
        for i in range(1, len(ids)):
            if uses[ids[i]] >= 2 or i == len(ids) - 1:
                seg_ids = ids[start : i + 1]
                seg_geom = geom[start : i + 1]
                pts = [[round(g["lat"], 5), round(g["lon"], 5)] for g in seg_geom]
                a, b = str(seg_ids[0]), str(seg_ids[-1])
                if a != b or len(pts) > 3:
                    km = polyline_km([(p[0], p[1]) for p in pts])
                    if km > 0.0005:
                        nodes[a] = pts[0]
                        nodes[b] = pts[-1]
                        edge = {"id": f"w{w['id']}_{start}", "a": a, "b": b, "len": round(km, 4), **base}
                        if len(pts) > 2:
                            edge["via"] = pts[1:-1]
                        edges.append(edge)
                start = i
    points: list[dict] = []
    for e in elements:
        if e.get("type") != "node" or "lat" not in e:
            continue
        t = e.get("tags", {})
        mh = parse_metres(t.get("maxheight"))
        mw = parse_tonnes(t.get("maxweight"))
        if t.get("barrier") == "height_restrictor" and not mh:
            mh = parse_metres(t.get("maxheight:physical")) or parse_metres(t.get("height"))
        if mh:
            points.append({"lat": e["lat"], "lng": e["lon"], "kind": "low_clearance", "value": mh, "note": t.get("name", "")})
        elif mw:
            points.append({"lat": e["lat"], "lng": e["lon"], "kind": "weight_limit", "value": mw, "note": t.get("name", "")})
    out_meta = dict(meta or {})
    out_meta.update({"edges": len(edges), "nodes": len(nodes), "points": len(points)})
    return {"meta": out_meta, "nodes": nodes, "edges": edges, "points": points}


def save_graph(graph: dict, path: str) -> None:
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(graph, f, separators=(",", ":"))


def load_graph(path: str) -> dict:
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        return json.load(f)


# ─── the same graph in the database ──────────────────────────────────────────


def save_graph_db(graph: dict, db, set_id: str = "default") -> dict:
    """Store a graph in the database (replacing the set with this id). On PostgreSQL every
    edge also gets a PostGIS line, so roads can be queried in SQL."""
    import time

    for t in ("road_points", "road_edges", "road_nodes", "road_sets"):
        db.execute(f"DELETE FROM {t} WHERE " + ("id" if t == "road_sets" else "set_id") + " = ?", (set_id,))
    db.execute("INSERT INTO road_sets (id, meta, loaded_at) VALUES (?,?,?)", (set_id, json.dumps(graph.get("meta", {})), time.time()))
    nodes = [(set_id, nid, p[0], p[1]) for nid, p in graph["nodes"].items()]
    edges = [(set_id, e["id"], e["a"], e["b"], e.get("hw", ""), e.get("len", 0.0), json.dumps(e, separators=(",", ":"))) for e in graph["edges"]]
    points = [(set_id, p["lat"], p["lng"], p["kind"], p["value"], p.get("note", "")) for p in graph.get("points", [])]
    if db.kind == "postgres":
        db.copy_rows("road_nodes", ["set_id", "id", "lat", "lng"], nodes)
        db.copy_rows("road_edges", ["set_id", "id", "a", "b", "hw", "len_km", "props"], edges)
        db.copy_rows("road_points", ["set_id", "lat", "lng", "kind", "value", "note"], points)
        # Edge geometry: node a, the bends (via), node b.
        db.execute(
            """
            UPDATE road_edges e SET geom = ST_SetSRID(ST_MakeLine(ARRAY(
              SELECT ST_MakePoint(p.lng, p.lat) FROM (
                SELECT 0 AS o, n.lng, n.lat FROM road_nodes n WHERE n.set_id = e.set_id AND n.id = e.a
                UNION ALL
                SELECT 1 + (v.ord)::int, (v.pt->>1)::float8, (v.pt->>0)::float8
                  FROM jsonb_array_elements(COALESCE((e.props::jsonb)->'via', '[]'::jsonb)) WITH ORDINALITY AS v(pt, ord)
                UNION ALL
                SELECT 1000000, n.lng, n.lat FROM road_nodes n WHERE n.set_id = e.set_id AND n.id = e.b
              ) p ORDER BY p.o)), 4326)
            WHERE e.set_id = ?
            """,
            (set_id,),
        )
    else:
        for t, cols, rows in (("road_nodes", 4, nodes), ("road_edges", 7, edges), ("road_points", 6, points)):
            for r in rows:
                db.execute(f"INSERT INTO {t} VALUES ({','.join('?' * cols)})", r)
        db.commit()
    return {"nodes": len(nodes), "edges": len(edges), "points": len(points)}


def load_graph_db(db, set_id: str = "default") -> dict | None:
    """The graph stored under ``set_id``, exactly as it was saved, or None if there is none."""
    row = db.execute("SELECT meta FROM road_sets WHERE id = ?", (set_id,)).fetchone()
    if row is None:
        return None
    return {
        "meta": json.loads(row["meta"] or "{}"),
        "nodes": {r["id"]: [r["lat"], r["lng"]] for r in db.execute("SELECT id, lat, lng FROM road_nodes WHERE set_id = ?", (set_id,)).fetchall()},
        "edges": [json.loads(r["props"]) for r in db.execute("SELECT props FROM road_edges WHERE set_id = ? ORDER BY id", (set_id,)).fetchall()],
        "points": [
            {"lat": r["lat"], "lng": r["lng"], "kind": r["kind"], "value": r["value"], "note": r["note"]}
            for r in db.execute("SELECT lat, lng, kind, value, note FROM road_points WHERE set_id = ?", (set_id,)).fetchall()
        ],
    }


# ─── turning a saved graph into the objects the app routes over ──────────────


def install(graph: dict) -> None:
    """Make ``graph`` the active road network (replaces the contents of geo.NODES/EDGES)."""
    geo.NODES.clear()
    geo.EDGES.clear()
    for nid, (lat, lng) in graph["nodes"].items():
        geo.NODES[nid] = Node(nid, nid, lat, lng)
    for e in graph["edges"]:
        geo.EDGES[e["id"]] = Edge(
            id=e["id"],
            a=e["a"],
            b=e["b"],
            road=e.get("road", "Road"),
            speed_kmh=e.get("spd", 25.0),
            via=tuple((p[0], p[1]) for p in e.get("via", ())),
            hw=e.get("hw", ""),
            length_km=e.get("len", 0.0),
            oneway=e.get("ow", 0),
            toll=bool(e.get("toll")),
            surface=e.get("surf", ""),
            lanes=e.get("lanes", 0),
            bridge=bool(e.get("br")),
            tunnel=bool(e.get("tun")),
            hgv_destination=e.get("hgv") == "destination",
            ref=e.get("ref", ""),
        )
    geo.DATASET = "osm"
    geo.DATASET_META = dict(graph.get("meta", {}))
    geo.reset_caches()
    geo.OSM_RESTRICTIONS[:] = osm_restrictions(graph)


def osm_restrictions(graph: dict) -> list[Restriction]:
    """The restrictions that OpenStreetMap itself records, as Restriction objects, so that
    they show on the map, block routes, and can be confirmed or disputed by drivers."""
    out: list[Restriction] = []

    def mid(e: dict) -> tuple[float, float]:
        pts = [graph["nodes"][e["a"]], *e.get("via", ()), graph["nodes"][e["b"]]]
        half, acc = e["len"] / 2, 0.0
        for i in range(len(pts) - 1):
            seg = haversine_km(tuple(pts[i]), tuple(pts[i + 1]))
            if acc + seg >= half:
                f = (half - acc) / seg if seg else 0
                return (pts[i][0] + (pts[i + 1][0] - pts[i][0]) * f, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * f)
            acc += seg
        return tuple(pts[-1])

    def add(e: dict, kind: str, value: float | None, note: str, window: str = "") -> None:
        lat, lng = mid(e)
        rid = f"O-{e['id']}-{kind[:3]}"
        out.append(
            Restriction(
                rid, kind, value, lat, lng, e["id"], note, "osm", None, 0.0,
                text="From OpenStreetMap", confirms=1, disputes=0, window=window,
            )
        )

    for e in graph["edges"]:
        where = e.get("road", "road")
        if "mh" in e:
            add(e, "low_clearance", e["mh"], f"{e['mh']:g} m clearance on {where} (OpenStreetMap)")
        if "mw" in e:
            add(e, "weight_limit", e["mw"], f"{e['mw']:g} t limit on {where} (OpenStreetMap)")
        if "ma" in e:
            add(e, "axle_limit", e["ma"], f"{e['ma']:g} t axle limit on {where} (OpenStreetMap)")
        if e.get("hgv") == "no":
            add(e, "no_entry", None, f"Trucks not allowed on {where} (OpenStreetMap)")
        if "cw" in e:
            add(e, "timed_ban", None, f"No trucks {e['cw']} on {where} (OpenStreetMap)", window=e["cw"])
    # Point restrictions (a height barrier on a node) belong to the nearest road.
    for i, p in enumerate(graph.get("points", ())):
        snapped = nearest(p["lat"], p["lng"], 0.2)
        if snapped:
            out.append(
                Restriction(
                    f"O-pt{i}", p["kind"], p["value"], p["lat"], p["lng"], snapped.edge_id,
                    (p.get("note") or "Restriction") + " (OpenStreetMap)", "osm", None, 0.0,
                    text="From OpenStreetMap", confirms=1, disputes=0,
                )
            )
    return out


# ─── finding the road at a point ─────────────────────────────────────────────


@dataclass(frozen=True)
class Anchor:
    """A spot on a road: ``frac`` is how far along the edge from node ``a`` to node ``b``."""

    edge_id: str
    frac: float
    lat: float
    lng: float
    dist_km: float = 0.0  # how far the original point was from the road


def edge_profile(edge_id: str) -> tuple[list[tuple[float, float]], list[float]]:
    """The edge's polyline and cumulative km along it (cached)."""
    prof = geo.PROFILES.get(edge_id)
    if prof is None:
        e = geo.EDGES[edge_id]
        pts = e.points(geo.NODES)
        cum = [0.0]
        for i in range(len(pts) - 1):
            cum.append(cum[-1] + haversine_km(pts[i], pts[i + 1]))
        prof = (pts, cum)
        geo.PROFILES[edge_id] = prof
    return prof


CELL = 0.02  # degrees, about 2.2 km


def _cell(lat: float, lng: float) -> tuple[int, int]:
    return (int(math.floor(lat / CELL)), int(math.floor(lng / CELL)))


def _build_index() -> dict[tuple[int, int], list[tuple[str, int]]]:
    idx: dict[tuple[int, int], list[tuple[str, int]]] = defaultdict(list)
    for eid in geo.EDGES:
        pts, _ = edge_profile(eid)
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            steps = max(1, int(haversine_km(a, b) / 1.0))
            seen = set()
            for s in range(steps + 1):
                f = s / steps
                c = _cell(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
                if c not in seen:
                    seen.add(c)
                    idx[c].append((eid, i))
    return idx


def nearest(lat: float, lng: float, max_km: float = 5.0) -> Anchor | None:
    """The closest point on any road within ``max_km``, or None."""
    if geo.INDEX is None:
        geo.INDEX = _build_index()
    rings = int(max_km / (CELL * 111.0)) + 1
    c0 = _cell(lat, lng)
    best: tuple[float, str, int, float] | None = None
    for ring in range(rings + 1):
        for dy in range(-ring, ring + 1):
            for dx in range(-ring, ring + 1):
                if max(abs(dx), abs(dy)) != ring:
                    continue
                for eid, i in geo.INDEX.get((c0[0] + dy, c0[1] + dx), ()):
                    pts, _ = edge_profile(eid)
                    d, f = geo._point_segment_km((lat, lng), pts[i], pts[i + 1])
                    if best is None or d < best[0]:
                        best = (d, eid, i, f)
        # Once a hit is closer than the inner edge of the next ring, nothing farther can beat it.
        if best is not None and best[0] <= ring * CELL * 100.0:
            break
    if best is None or best[0] > max_km:
        return None
    d, eid, i, f = best
    pts, cum = edge_profile(eid)
    along = cum[i] + f * (cum[i + 1] - cum[i])
    total = cum[-1] or 1.0
    a, b = pts[i], pts[i + 1]
    return Anchor(eid, max(0.0, min(1.0, along / total)), a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, d)


@dataclass(frozen=True)
class Candidate:
    """One road the GPS fix might be on: how far, which way the road runs there."""

    anchor: Anchor
    dist_km: float
    bearing: float  # compass bearing of the road at that spot, running from node a to node b


def bearing_deg(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    y = math.sin(dl) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def candidates(lat: float, lng: float, max_km: float = 0.08, limit: int = 6) -> list[Candidate]:
    """The roads within ``max_km`` of a point, closest first, one entry per road piece.

    Map matching needs more than the single closest road: on a flyover, a service road or a
    divided highway the closest line is often the wrong one, and the direction of travel
    tells them apart.
    """
    if geo.INDEX is None:
        geo.INDEX = _build_index()
    rings = int(max_km / (CELL * 111.0)) + 1
    c0 = _cell(lat, lng)
    best: dict[str, tuple[float, int, float]] = {}
    for dy in range(-rings, rings + 1):
        for dx in range(-rings, rings + 1):
            for eid, i in geo.INDEX.get((c0[0] + dy, c0[1] + dx), ()):
                pts, _ = edge_profile(eid)
                d, f = geo._point_segment_km((lat, lng), pts[i], pts[i + 1])
                if d <= max_km and (eid not in best or d < best[eid][0]):
                    best[eid] = (d, i, f)
    out: list[Candidate] = []
    for eid, (d, i, f) in sorted(best.items(), key=lambda kv: kv[1][0])[:limit]:
        pts, cum = edge_profile(eid)
        a, b = pts[i], pts[i + 1]
        along = cum[i] + f * (cum[i + 1] - cum[i])
        anchor = Anchor(eid, max(0.0, min(1.0, along / (cum[-1] or 1.0))), a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, d)
        out.append(Candidate(anchor, d, bearing_deg(a, b)))
    return out


def anchor_at(edge_id: str, frac: float) -> Anchor:
    pts, cum = edge_profile(edge_id)
    target = cum[-1] * frac
    for i in range(len(pts) - 1):
        if cum[i + 1] >= target:
            seg = cum[i + 1] - cum[i]
            f = 0.0 if seg == 0 else (target - cum[i]) / seg
            a, b = pts[i], pts[i + 1]
            return Anchor(edge_id, frac, a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
    return Anchor(edge_id, frac, pts[-1][0], pts[-1][1])


def node_anchor(node_id: str) -> Anchor | None:
    """An anchor at a graph node (the end of any road that touches it)."""
    for eid, e in geo.EDGES.items():
        if e.a == node_id:
            return anchor_at(eid, 0.0)
        if e.b == node_id:
            return anchor_at(eid, 1.0)
    return None


def slice_edge(edge_id: str, f0: float, f1: float) -> list[tuple[float, float]]:
    """The part of an edge between two fractions, in the direction f0 -> f1."""
    pts, cum = edge_profile(edge_id)
    total = cum[-1]
    lo, hi = sorted((f0 * total, f1 * total))

    def at(k: float) -> tuple[float, float]:
        for i in range(len(pts) - 1):
            if cum[i + 1] >= k:
                seg = cum[i + 1] - cum[i]
                f = 0.0 if seg == 0 else (k - cum[i]) / seg
                a, b = pts[i], pts[i + 1]
                return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        return pts[-1]

    out = [at(lo)] + [pts[i] for i in range(len(pts)) if lo < cum[i] < hi] + [at(hi)]
    return out if f0 <= f1 else list(reversed(out))


# ─── city truck rules ────────────────────────────────────────────────────────

ZONE_MULTIPLIER = 6.0  # a road inside a running no-truck window counts as six times as long


def load_rules(path: str | None = None) -> list[dict]:
    import os

    path = path or os.environ.get("LOCAL_RULES") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "local_rules.json"
    )
    try:
        with open(path, encoding="utf-8") as f:
            return [r for r in json.load(f).get("rules", []) if r.get("enabled", True)]
    except (OSError, ValueError):
        return []


def zones() -> dict[str, list[dict]]:
    """For each road piece, the city rules that cover it (built once per loaded network)."""
    if geo.ZONES is None:
        out: dict[str, list[dict]] = defaultdict(list)
        rules = load_rules()
        if rules:
            for e in geo.EDGES.values():
                if not e.hw:
                    continue
                a, b = geo.NODES[e.a], geo.NODES[e.b]
                mid = ((a.lat + b.lat) / 2, (a.lng + b.lng) / 2)
                for rule in rules:
                    if e.hw.replace("_link", "") not in rule.get("hw", ()):
                        continue
                    if haversine_km(mid, tuple(rule["center"])) > rule["radius_km"]:
                        continue
                    if any(e.ref.upper().startswith(p) for p in rule.get("exempt_ref_prefix", ())):
                        continue
                    if any(n.lower() in e.road.lower() for n in rule.get("exempt_names", ())):
                        continue
                    out[e.id].append(rule)
        geo.ZONES = out
    return geo.ZONES


def _rule_active(rule: dict, truck: Truck, now) -> bool:
    if truck.gvw_t < rule.get("min_gvw_t", 0):
        return False
    probe = Restriction("z", "timed_ban", None, 0, 0, None, "", "osm", None, 0.0, window=rule["window"])
    return probe.in_window(now)


# ─── planning ────────────────────────────────────────────────────────────────


def _adjacency() -> dict[str, list[tuple[str, str, bool]]]:
    if geo.ADJ is None:
        adj: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
        for e in geo.EDGES.values():
            if e.oneway != -1:
                adj[e.a].append((e.b, e.id, True))
            if e.oneway != 1:
                adj[e.b].append((e.a, e.id, False))
        geo.ADJ = adj
    return geo.ADJ


def plan(
    origin: Anchor,
    dest: Anchor,
    truck: Truck,
    restrictions: Iterable[Restriction],
    *,
    heading: str | None = None,
    avoid: set[str] | None = None,
    now=None,
) -> Route | None:
    """Fastest legal route between two anchors, or None when the truck cannot get there.

    ``heading`` is ``"b"`` or ``"a"`` when the truck is already moving towards that end of
    its road and should not turn round, unless it has to.
    """
    blocked = geo.blocked_edges(truck, restrictions, now) | (avoid or set())
    adj = _adjacency()
    edges, nodes = geo.EDGES, geo.NODES

    def hours(e: Edge, frac: float = 1.0) -> float:
        return e.km(nodes) * frac / e.speed_kmh

    zmap = zones()
    active = {r["id"] for rs in zmap.values() for r in rs if _rule_active(r, truck, now)} if zmap else set()

    def arc_cost(e: Edge) -> float:
        h = hours(e)
        if active and any(r["id"] in active for r in zmap.get(e.id, ())):
            h *= ZONE_MULTIPLIER
        if e.hgv_destination:
            h += DESTINATION_PENALTY_H
        return h

    # Where the truck can leave its starting road, and what that costs.
    oe = edges[origin.edge_id]
    exits: list[tuple[float, str, bool]] = []  # (hours, node, head goes forward (towards b))
    if oe.oneway != -1:
        exits.append((hours(oe, 1 - origin.frac), oe.b, True))
    if oe.oneway != 1:
        exits.append((hours(oe, origin.frac), oe.a, False))
    if heading in ("a", "b") and len(exits) > 1:
        want = heading == "b"
        keep = [x for x in exits if x[2] == want]
        if origin.edge_id in blocked:
            keep = [x for x in exits if x[2] != want]
        exits = keep or exits

    # Where the truck can enter its last road.
    de = edges[dest.edge_id]
    entries: dict[str, tuple[float, bool]] = {}  # node -> (hours on last road, travelling towards b)
    if de.oneway != -1:
        entries[de.a] = (hours(de, dest.frac), True)
    if de.oneway != 1:
        entries[de.b] = (hours(de, 1 - dest.frac), False)

    best_total = math.inf
    best_direct: tuple[bool] | None = None
    if origin.edge_id == dest.edge_id:
        if dest.frac >= origin.frac and oe.oneway != -1:
            best_total, best_direct = hours(oe, dest.frac - origin.frac), (True,)
        elif dest.frac <= origin.frac and oe.oneway != 1:
            best_total, best_direct = hours(oe, origin.frac - dest.frac), (False,)

    goal = (dest.lat, dest.lng)

    def h(n: str) -> float:
        return haversine_km(nodes[n].pos, goal) / MAX_TRUCK_KMH

    dist: dict[str, float] = {}
    prev: dict[str, tuple[str | None, str, bool]] = {}
    heap: list[tuple[float, float, str]] = []
    for cost, node, fwd in exits:
        if cost < dist.get(node, math.inf):
            dist[node] = cost
            prev[node] = (None, origin.edge_id, fwd)
            heapq.heappush(heap, (cost + h(node), cost, node))
    done: set[str] = set()
    end_node: str | None = None
    while heap:
        _, d, n = heapq.heappop(heap)
        if n in done:
            continue
        done.add(n)
        if d >= best_total:
            break
        if n in entries and d + entries[n][0] < best_total:
            best_total = d + entries[n][0]
            end_node = n
            best_direct = None
        for m, eid, fwd in adj.get(n, ()):
            if eid in blocked or m in done:
                continue
            nd = d + arc_cost(edges[eid])
            if nd < dist.get(m, math.inf):
                dist[m] = nd
                prev[m] = (n, eid, fwd)
                heapq.heappush(heap, (nd + h(m), nd, m))
    if best_total == math.inf:
        return None

    legs: list[tuple[str, list[tuple[float, float]]]] = []
    if best_direct is not None:
        legs.append((origin.edge_id, slice_edge(origin.edge_id, origin.frac, dest.frac)))
        return _finish(_route_from_legs(legs), truck, now)
    assert end_node is not None
    # Walk back from the entry node to the source.
    middle: list[tuple[str, list[tuple[float, float]]]] = []
    n: str | None = end_node
    while n is not None:
        p, eid, fwd = prev[n]
        if p is None:
            head_to = 1.0 if fwd else 0.0
            head = (eid, slice_edge(eid, origin.frac, head_to))
        else:
            middle.append((eid, edges[eid].points(nodes, fwd)))
        n = p
    middle.reverse()
    legs.append(head)
    legs.extend(middle)
    tail_fwd = entries[end_node][1]
    tail_from = 0.0 if tail_fwd else 1.0
    legs.append((dest.edge_id, slice_edge(dest.edge_id, tail_from, dest.frac)))
    return _finish(_route_from_legs(legs), truck, now)


def _finish(route: Route, truck: Truck, now) -> Route:
    route.zones = _zone_hits(route, truck, now)
    return route


def _zone_hits(route: Route, truck: Truck | None, now) -> list[dict]:
    zmap = zones()
    if not zmap or truck is None:
        return []
    km: dict[str, float] = {}
    rules: dict[str, dict] = {}
    for eid, k0, k1 in route.spans:
        for rule in zmap.get(eid, ()):
            if _rule_active(rule, truck, now):
                km[rule["id"]] = km.get(rule["id"], 0.0) + (k1 - k0)
                rules[rule["id"]] = rule
    return [
        {"id": i, "name": rules[i]["name"], "city": rules[i].get("city", ""), "km": round(k, 1), "window": rules[i]["window"],
         "note": rules[i].get("note", ""), "verified": bool(rules[i].get("verified"))}
        for i, k in km.items() if k >= 0.2
    ]


def _route_from_legs(legs: list[tuple[str, list[tuple[float, float]]]]) -> Route:
    pts: list[tuple[float, float]] = []
    spans: list[tuple[str, float, float]] = []
    cum = [0.0]
    hours = 0.0
    toll_km = 0.0
    for eid, seg in legs:
        if len(seg) < 2 and pts:
            continue
        k0 = cum[-1]
        for p in seg if not pts else seg[1:]:
            if pts:
                cum.append(cum[-1] + haversine_km(pts[-1], p))
            pts.append(p)
        k1 = cum[-1]
        if k1 - k0 < 1e-6 and spans:
            continue
        spans.append((eid, k0, k1))
        e = geo.EDGES[eid]
        hours += (k1 - k0) / e.speed_kmh
        if e.toll:
            toll_km += k1 - k0
    if not pts:
        return Route()
    return Route(points=pts, cum_km=cum, spans=spans, hours=hours, toll_km=toll_km)
