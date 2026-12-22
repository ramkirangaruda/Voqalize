#!/usr/bin/env python3
"""Download real road data from OpenStreetMap and save the truck road graph the app routes on.

    python tools/fetch_osm.py                 # Delhi NCR and Bengaluru, with the highways between and around them
    python tools/fetch_osm.py --regions blr   # only Bengaluru
    python tools/fetch_osm.py --list          # show the regions and the road classes each one asks for

The result is written to backend/data/roads.json.gz, which the app loads at start-up.
It needs the internet only for this download. The app never calls Overpass while running.

Be a good guest: this uses the public Overpass API (https://overpass-api.de), which is
shared and rate limited. The script fetches one small area at a time, waits between
requests, retries politely, and keeps every answer in tools/.osm_cache so that running it
again does not download anything twice. The data is (c) OpenStreetMap contributors (ODbL).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))

from app import roadnet  # noqa: E402

MAIN = "motorway|motorway_link|trunk|trunk_link|primary|primary_link"
CITY = MAIN + "|secondary|secondary_link|tertiary|tertiary_link"

# (south, west, north, east), road classes to download, tile size in degrees.
# "core" boxes are the cities in detail. "wide" boxes are the highways that approach them.
REGIONS: dict[str, list[tuple[str, tuple[float, float, float, float], str, float]]] = {
    "ncr": [
        ("Delhi NCR in detail", (28.28, 76.78, 28.98, 77.58), CITY, 0.17),
        ("Highways around Delhi: Jaipur, Agra, Chandigarh, Rohtak, Meerut", (26.60, 74.80, 31.00, 78.50), MAIN, 0.6),
    ],
    "blr": [
        # Bengaluru city plus the industrial belts: Peenya, Whitefield, Electronic City, Hosur Road,
        # Bommasandra, Jigani, Nelamangala, Dobbaspet, Hoskote, Narasapura, Malur.
        ("Bengaluru in detail", (12.72, 77.35, 13.30, 77.90), CITY, 0.14),
        # NH48 Tumakuru and Hassan side, NH75 Mysuru side, NH44 Hosur and Krishnagiri, NH44 Hyderabad side,
        # NH75 Kolar and Chennai side, NH48 Chennai side.
        ("Highways around Bengaluru", (11.90, 76.30, 14.10, 78.60), MAIN, 0.55),
    ],
}


def overpass_query(bbox: tuple[float, float, float, float], classes: str) -> str:
    s, w, n, e = bbox
    box = f"{s:.4f},{w:.4f},{n:.4f},{e:.4f}"
    return (
        "[out:json][timeout:240];("
        f'way["highway"~"^({classes})$"]({box});'
        ');out geom;'
        f'(node["maxheight"]({box});node["barrier"="height_restrictor"]({box});node["maxweight"]({box}););out;'
    )


def tiles(bbox, size):
    s, w, n, e = bbox
    lat = s
    while lat < n - 1e-9:
        lng = w
        while lng < e - 1e-9:
            yield (round(lat, 4), round(lng, 4), round(min(lat + size, n), 4), round(min(lng + size, e), 4))
            lng += size
        lat += size


def fetch(query: str, endpoint: str, cache_dir: str, user_agent: str, retries: int = 5) -> dict:
    key = hashlib.sha1((endpoint + query).encode()).hexdigest()[:16]
    path = os.path.join(cache_dir, key + ".json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    data = urllib.parse.urlencode({"data": query}).encode()
    delay = 10
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(endpoint, data=data, headers={"User-Agent": user_agent})
            with urllib.request.urlopen(req, timeout=300) as resp:
                body = json.load(resp)
            os.makedirs(cache_dir, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(body, f)
            return body
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ConnectionError) as exc:
            code = getattr(exc, "code", None)
            print(f"    attempt {attempt}/{retries} failed ({code or exc}); waiting {delay}s", file=sys.stderr)
            if attempt == retries:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 120)
    raise RuntimeError("unreachable")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--regions", default="ncr,blr", help="comma list of: " + ", ".join(REGIONS))
    ap.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "backend", "data", "roads.json.gz"))
    ap.add_argument("--endpoint", default="https://overpass-api.de/api/interpreter")
    ap.add_argument("--cache", default=os.path.join(HERE, ".osm_cache"))
    ap.add_argument("--pause", type=float, default=5.0, help="seconds to wait between requests")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    names = [r.strip() for r in args.regions.split(",") if r.strip()]
    for n in names:
        if n not in REGIONS:
            ap.error(f"unknown region {n!r}; choose from {', '.join(REGIONS)}")
    plan = [(n, label, bbox, classes, size) for n in names for label, bbox, classes, size in REGIONS[n]]
    if args.list:
        for n, label, bbox, classes, size in plan:
            print(f"{n:4} {label}\n     box={bbox} tiles={len(list(tiles(bbox, size)))} classes={classes}")
        return 0

    ua = "HighwaySaathi-buildathon-prototype/0.4 (truck routing demo; uses cached Overpass tiles)"
    elements: dict[tuple, dict] = {}
    total = sum(len(list(tiles(b, s))) for _, _, b, _, s in plan)
    done = 0
    for n, label, bbox, classes, size in plan:
        print(f"[{n}] {label}")
        for tile in tiles(bbox, size):
            done += 1
            cached = os.path.exists(os.path.join(args.cache, hashlib.sha1((args.endpoint + overpass_query(tile, classes)).encode()).hexdigest()[:16] + ".json"))
            print(f"  tile {done}/{total} {tile}{' (cached)' if cached else ''}", flush=True)
            body = fetch(overpass_query(tile, classes), args.endpoint, args.cache, ua)
            for el in body.get("elements", []):
                elements[(el["type"], el["id"])] = el
            if not cached:
                time.sleep(args.pause)
    meta = {
        "source": "OpenStreetMap contributors (ODbL), via the Overpass API",
        "fetched": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "regions": names,
        "boxes": [{"label": label, "bbox": bbox, "classes": classes} for _, label, bbox, classes, _ in plan],
    }
    graph = roadnet.build_graph(list(elements.values()), meta)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    roadnet.save_graph(graph, args.out)
    es = graph["edges"]
    print(f"\nSaved {args.out}  ({os.path.getsize(args.out) / 1e6:.1f} MB)")
    print(f"  {len(es)} road pieces, {sum(e['len'] for e in es):,.0f} km of road")
    for tag, label in [("mh", "height limit (maxheight)"), ("mw", "weight limit (maxweight)"), ("ma", "axle limit"),
                       ("hgv", "truck ban or local-only (hgv)"), ("cw", "timed truck ban"), ("toll", "toll"), ("surf", "surface known")]:
        print(f"  {label:34} {sum(1 for e in es if tag in e):6}")
    print(f"  node restrictions (height barriers etc.): {len(graph['points'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
