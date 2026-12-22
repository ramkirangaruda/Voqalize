#!/usr/bin/env python3
"""Build the truck road graph from Geofabrik's OpenStreetMap extracts instead of Overpass.

    python tools/osm_from_pbf.py                  # Delhi NCR and Bengaluru, like fetch_osm.py
    python tools/osm_from_pbf.py --regions blr

Same regions, road classes and output (backend/data/roads.json.gz) as tools/fetch_osm.py,
but the data comes from the daily India extracts at download.geofabrik.de, which are made
for bulk downloads. Use this when the public Overpass servers are busy or refuse cloud
machines (the "Build road data" workflow uses it by default).

Needs the osmium command (apt install osmium-tool) and pyosmium (pip install osmium), and
about 1.1 GB of downloads for both regions. Downloads are kept in --cache and reused for a
day. The data is (c) OpenStreetMap contributors (ODbL).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))

import fetch_osm  # noqa: E402  (regions and road classes live there)
from app import roadnet  # noqa: E402

GEOFABRIK = "https://download.geofabrik.de/asia/india/{zone}/{zone}-latest.osm.pbf"
# Geofabrik's India zones that cover each region's boxes. Delhi NCR spills into Uttar Pradesh
# (Noida, Ghaziabad, Meerut, Agra: central zone); Bengaluru's highways reach Tamil Nadu and
# Andhra Pradesh (southern zone).
ZONES = {
    "ncr": ["northern-zone", "central-zone"],
    "blr": ["southern-zone"],
}
UA = "HighwaySaathi-buildathon-prototype/0.4 (truck routing demo)"


def download(url: str, path: str, max_age_s: float = 86400) -> str:
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age_s:
        print(f"  have {os.path.basename(path)} ({os.path.getsize(path) / 1e6:.0f} MB)")
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    print(f"  downloading {url}", flush=True)
    tmp = path + ".part"
    for attempt in range(1, 5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=600) as resp, open(tmp, "wb") as f:
                shutil.copyfileobj(resp, f, length=1 << 20)
            os.replace(tmp, path)
            print(f"  saved {os.path.basename(path)} ({os.path.getsize(path) / 1e6:.0f} MB)")
            return path
        except Exception as exc:  # noqa: BLE001
            print(f"    attempt {attempt}/4 failed: {exc}", file=sys.stderr)
            if attempt == 4:
                raise
            time.sleep(15 * attempt)
    raise RuntimeError("unreachable")


def osmium(*args: str) -> None:
    subprocess.run(["osmium", *args, "--overwrite", "--no-progress"], check=True)


def elements_in_box(pbf: str, bbox: tuple[float, float, float, float], classes: str) -> list[dict]:
    """Ways of the given highway classes and restriction nodes in the box, in the shape of
    an Overpass ``out geom`` answer, so roadnet.build_graph treats them the same way."""
    import osmium as pyosmium

    s, w, n, e = bbox
    wanted = set(classes.split("|"))

    def inside(lat: float, lon: float) -> bool:
        return s <= lat <= n and w <= lon <= e

    out: list[dict] = []
    for o in pyosmium.FileProcessor(pbf).with_locations():
        if o.is_way():
            tags = {t.k: t.v for t in o.tags}
            if tags.get("highway") not in wanted:
                continue
            refs, geom = [], []
            for nd in o.nodes:
                if not nd.location.valid():
                    refs = None
                    break
                refs.append(nd.ref)
                geom.append({"lat": nd.location.lat, "lon": nd.location.lon})
            if not refs or len(refs) < 2 or not any(inside(g["lat"], g["lon"]) for g in geom):
                continue
            out.append({"type": "way", "id": o.id, "nodes": refs, "geometry": geom, "tags": tags})
        elif o.is_node() and len(o.tags):
            tags = {t.k: t.v for t in o.tags}
            if not ("maxheight" in tags or "maxweight" in tags or tags.get("barrier") == "height_restrictor"):
                continue
            loc = o.location
            if loc.valid() and inside(loc.lat, loc.lon):
                out.append({"type": "node", "id": o.id, "lat": loc.lat, "lon": loc.lon, "tags": tags})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--regions", default="ncr,blr", help="comma list of: " + ", ".join(fetch_osm.REGIONS))
    ap.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "backend", "data", "roads.json.gz"))
    ap.add_argument("--cache", default=os.path.join(HERE, ".osm_cache", "pbf"))
    ap.add_argument("--pbf", action="append", default=[], help="use this .osm.pbf instead of downloading (repeatable)")
    args = ap.parse_args()

    if not shutil.which("osmium"):
        ap.error("the osmium command is missing: apt install osmium-tool (or brew install osmium-tool)")
    names = [r.strip() for r in args.regions.split(",") if r.strip()]
    for n in names:
        if n not in fetch_osm.REGIONS:
            ap.error(f"unknown region {n!r}; choose from {', '.join(fetch_osm.REGIONS)}")

    work = os.path.join(args.cache, "work")
    os.makedirs(work, exist_ok=True)
    if args.pbf:
        sources = args.pbf
    else:
        zones = sorted({z for n in names for z in ZONES[n]})
        print("Geofabrik extracts:", ", ".join(zones))
        sources = [download(GEOFABRIK.format(zone=z), os.path.join(args.cache, f"{z}.osm.pbf")) for z in zones]

    elements: dict[tuple, dict] = {}
    plan = [(n, label, bbox, classes) for n in names for label, bbox, classes, _ in fetch_osm.REGIONS[n]]
    for i, (n, label, bbox, classes) in enumerate(plan):
        s, w, nn, e = bbox
        print(f"[{n}] {label}", flush=True)
        # Only the extracts that overlap this box, cut to the box with complete ways, then
        # only the roads and restriction nodes we use (osmium keeps the ways' nodes).
        parts = []
        for j, src in enumerate(sources):
            box = os.path.join(work, f"box{i}_{j}.osm.pbf")
            osmium("extract", "-b", f"{w},{s},{e},{nn}", "--strategy", "complete_ways", "-o", box, src)
            parts.append(box)
        merged = os.path.join(work, f"box{i}.osm.pbf")
        if len(parts) == 1:
            os.replace(parts[0], merged)
        else:
            osmium("merge", "-o", merged, *parts)
        filtered = os.path.join(work, f"box{i}_roads.osm.pbf")
        highway = "w/highway=" + ",".join(classes.split("|"))
        osmium("tags-filter", merged, highway, "n/maxheight", "n/maxweight", "n/barrier=height_restrictor", "-o", filtered)
        found = elements_in_box(filtered, bbox, classes)
        print(f"  {sum(1 for x in found if x['type'] == 'way')} roads, {sum(1 for x in found if x['type'] == 'node')} restriction points")
        for el in found:
            elements[(el["type"], el["id"])] = el

    meta = {
        "source": "OpenStreetMap contributors (ODbL), via Geofabrik extracts",
        "fetched": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "regions": names,
        "boxes": [{"label": label, "bbox": bbox, "classes": classes} for _, label, bbox, classes in plan],
    }
    graph = roadnet.build_graph(list(elements.values()), meta)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    roadnet.save_graph(graph, args.out)
    es = graph["edges"]
    print(f"\nSaved {args.out}  ({os.path.getsize(args.out) / 1e6:.1f} MB)")
    print(f"  {len(es)} road pieces, {sum(x['len'] for x in es):,.0f} km of road")
    print(f"  node restrictions (height barriers etc.): {len(graph['points'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
