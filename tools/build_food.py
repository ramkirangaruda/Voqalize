#!/usr/bin/env python3
"""Build the food places file (backend/data/food.json.gz) from OpenStreetMap.

    python tools/build_food.py                         # Geofabrik extracts (needs osmium), NCR + Bengaluru
    python tools/build_food.py --source overpass       # the public Overpass API instead (no osmium)
    python tools/build_food.py --regions blr --roads backend/data/roads.json.gz

What it keeps: restaurants, fast food, food courts, cafes and tea stalls, highway service
areas, and anything named "dhaba" (in Latin, Devanagari, Kannada or Tamil script), each with
its name, kind, veg or non-veg hints, opening hours and brand; and next to them, what tells a
driver a truck can stop there (truck parks, rest areas, fuel pumps). See app/food.py for how
these become "cheap", "truck parking" and the score.

With ``--roads`` (the road graph the app routes on) only places within about a kilometre of
one of its roads are kept: a restaurant deep in a city lane is no use to a truck, and the
file stays small. (The app itself only suggests places within 300 m of the route.)

Same regions as tools/fetch_osm.py. The app reads the result at start-up and never calls a
map service while running. The data is (c) OpenStreetMap contributors (ODbL).
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))

# app.geo loads the whole road network on import; this tool reads roads itself (--roads).
os.environ["ROADS_FILE"] = "demo"

import fetch_osm  # noqa: E402  (regions and the polite Overpass fetcher)
from app import food  # noqa: E402

DEFAULT_OUT = os.path.join(os.path.dirname(HERE), "backend", "data", "food.json.gz")

DHABA_RE = "dhaba|dhabba|dhaaba|ढाबा|ಡಾಬಾ|ದಾಬಾ|தாபா"


def overpass_query(bbox: tuple[float, float, float, float]) -> str:
    s, w, n, e = bbox
    box = f"{s:.4f},{w:.4f},{n:.4f},{e:.4f}"
    return (
        "[out:json][timeout:240];("
        f'nwr["amenity"~"^(restaurant|fast_food|food_court|cafe|fuel)$"]({box});'
        f'nwr["highway"~"^(services|rest_area)$"]({box});'
        f'nwr["amenity"="parking"]["hgv"~"^(yes|designated)$"]({box});'
        f'nwr["amenity"="parking"]["parking"="truck"]({box});'
        f'nwr["name"~"{DHABA_RE}",i]({box});'
        ");out center tags;"
    )


def from_overpass(names: list[str], endpoints: list[str], cache: str, pause: float) -> list[dict]:
    ua = "HighwaySaathi-buildathon-prototype/0.7 (food stops for truck drivers; cached Overpass tiles)"
    elements: dict[tuple, dict] = {}
    plan = [(n, label, bbox) for n in names for label, bbox, _, _ in fetch_osm.REGIONS[n]]
    tiles = [(n, label, t) for n, label, bbox in plan for t in fetch_osm.tiles(bbox, 0.5)]
    for i, (n, label, tile) in enumerate(tiles, 1):
        q = overpass_query(tile)
        cached = os.path.exists(fetch_osm.cache_path(q, cache))
        print(f"  [{n}] tile {i}/{len(tiles)} {tile}{' (cached)' if cached else ''}", flush=True)
        body = fetch_osm.fetch(q, endpoints, cache, ua)
        for el in body.get("elements", []):
            elements[(el["type"], el["id"])] = el
        if not cached:
            time.sleep(pause)
    return list(elements.values())


def from_pbf(names: list[str], cache: str, pbfs: list[str]) -> list[dict]:
    """The same objects from Geofabrik's extracts: osmium cuts each region's boxes and keeps the
    tags we need, pyosmium reads nodes and ways (a way's position is the mean of its nodes)."""
    import osmium as pyosmium

    import osm_from_pbf

    if not shutil.which("osmium"):
        raise SystemExit("the osmium command is missing: apt install osmium-tool (or use --source overpass)")
    if pbfs:
        sources = pbfs
    else:
        zones = sorted({z for n in names for z in osm_from_pbf.ZONES[n]})
        sources = [osm_from_pbf.download(osm_from_pbf.GEOFABRIK.format(zone=z), os.path.join(cache, f"{z}.osm.pbf")) for z in zones]
    work = os.path.join(cache, "work")
    os.makedirs(work, exist_ok=True)
    out: dict[tuple, dict] = {}
    boxes = [bbox for n in names for _, bbox, _, _ in fetch_osm.REGIONS[n]]
    for i, (s, w, nn, e) in enumerate(boxes):
        for j, src in enumerate(sources):
            cut = os.path.join(work, f"food{i}_{j}.osm.pbf")
            subprocess.run(["osmium", "extract", "-b", f"{w},{s},{e},{nn}", "--strategy", "complete_ways", "-o", cut, src, "--overwrite", "--no-progress"], check=True)
            kept = os.path.join(work, f"food{i}_{j}_f.osm.pbf")
            subprocess.run(["osmium", "tags-filter", cut, "nw/amenity=restaurant,fast_food,food_court,cafe,fuel,parking", "nw/highway=services,rest_area",
                            "nw/name", "-o", kept, "--overwrite", "--no-progress"], check=True)
            for o in pyosmium.FileProcessor(kept).with_locations():
                if not (o.is_node() or o.is_way()) or not len(o.tags):
                    continue
                tags = {t.k: t.v for t in o.tags}
                if not (food.classify_osm(tags) or food.is_truck_spot(tags)):
                    continue
                if o.is_node():
                    if not o.location.valid():
                        continue
                    lat, lng = o.location.lat, o.location.lon
                else:
                    pts = [(nd.location.lat, nd.location.lon) for nd in o.nodes if nd.location.valid()]
                    if not pts:
                        continue
                    lat, lng = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
                if not (s <= lat <= nn and w <= lng <= e):
                    continue
                kind = "node" if o.is_node() else "way"
                out[(kind, o.id)] = {"type": kind, "id": o.id, "lat": lat, "lon": lng, "tags": tags}
        print(f"  box {i + 1}/{len(boxes)}: {len(out)} objects so far", flush=True)
    return list(out.values())


def road_cells(path: str) -> set[tuple[int, int]]:
    """Grid cells (about 1.1 km) that hold a point of the road graph, and their neighbours."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        g = json.load(f)
    # {"nodes": {id: [lat, lng]}, "edges": [{"a", "b", "via": [[lat, lng], ...]}, ...]} (roadnet.build_graph)
    pts: list[tuple[float, float]] = [(p[0], p[1]) for p in g["nodes"].values()]
    for e in g.get("edges", []):
        pts.extend((p[0], p[1]) for p in e.get("via") or [])
    cells = set()
    for lat, lng in pts:
        cells.add((int(math.floor(lat / 0.01)), int(math.floor(lng / 0.01))))
    return cells


def near_roads(rows: list[list], cells: set[tuple[int, int]]) -> list[list]:
    keep = []
    for r in rows:
        ci, cj = int(math.floor(r[2] / 0.01)), int(math.floor(r[3] / 0.01))
        if any((ci + di, cj + dj) in cells for di in (-1, 0, 1) for dj in (-1, 0, 1)):
            keep.append(r)
    return keep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--regions", default="ncr,blr", help="comma list of: " + ", ".join(fetch_osm.REGIONS))
    ap.add_argument("--source", choices=["pbf", "overpass"], default="pbf")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--roads", default="", help="road graph (roads.json.gz): keep only places near its roads")
    ap.add_argument("--cache", default=os.path.join(HERE, ".osm_cache"))
    ap.add_argument("--pbf", action="append", default=[], help="use this .osm.pbf instead of downloading (repeatable)")
    ap.add_argument("--endpoint", default=",".join(fetch_osm.MIRRORS))
    ap.add_argument("--pause", type=float, default=5.0)
    args = ap.parse_args()

    names = [r.strip() for r in args.regions.split(",") if r.strip()]
    for n in names:
        if n not in fetch_osm.REGIONS:
            ap.error(f"unknown region {n!r}; choose from {', '.join(fetch_osm.REGIONS)}")
    print(f"Food places from OpenStreetMap ({args.source}) for {', '.join(names)}")
    if args.source == "overpass":
        elements = from_overpass(names, [e for e in args.endpoint.split(",") if e], os.path.join(args.cache, "food"), args.pause)
    else:
        elements = from_pbf(names, os.path.join(args.cache, "pbf"), args.pbf)
    rows = food.records_from_osm(elements)
    print(f"  {len(elements)} objects -> {len(rows)} places to eat")
    if args.roads:
        before = len(rows)
        rows = near_roads(rows, road_cells(args.roads))
        print(f"  {len(rows)} of {before} are near the app's roads")
    meta = {
        "source": f"OpenStreetMap contributors (ODbL), via {'Geofabrik extracts' if args.source == 'pbf' else 'the Overpass API'}",
        "fetched": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "regions": names,
        "columns": ["id", "name", "lat", "lng", "kind", "diet", "price", "parking", "hours", "brand", "cuisine", "names"],
    }
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    tmp = args.out + ".part"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump({"meta": meta, "places": rows}, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, args.out)
    kinds: dict[str, int] = {}
    parking: dict[str, int] = {}
    for r in rows:
        kinds[r[4]] = kinds.get(r[4], 0) + 1
        parking[r[7] or "unknown"] = parking.get(r[7] or "unknown", 0) + 1
    print(f"\nSaved {args.out} ({os.path.getsize(args.out) / 1e6:.2f} MB)")
    print("  by kind:   " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])))
    print("  parking:   " + ", ".join(f"{k} {v}" for k, v in sorted(parking.items(), key=lambda x: -x[1])))
    print(f"  with opening hours: {sum(1 for r in rows if r[8])}, veg/non-veg known: {sum(1 for r in rows if r[5])}")
    if len(rows) < 50:
        print("  WARNING: suspiciously few places", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
