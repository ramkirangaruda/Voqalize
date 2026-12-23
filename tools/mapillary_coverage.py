"""Measure what Mapillary actually has along the demo routes: street-photo coverage and traffic signs.

Run from backend/ (needs the road data and a free Mapillary token):

    cd backend
    MAPILLARY_TOKEN='MLY|...' ROADS_FILE=data/roads.json.gz python ../tools/mapillary_coverage.py > coverage.md

It plans each demo truck's default route (and its alternatives) with the app's own router, then
asks Mapillary for the zoom-14 tiles along them, twice: the photo layer (where photos were taken,
and when) and the traffic-sign layer (what the image recognition found). It reports, per route:

- how much of the route has a photo within 25 m, any age and taken since 2022;
- every traffic-sign type found within 35 m of the route, with counts;
- the truck-relevant ones (height, weight, axle, no-trucks) and whether something we already
  know (OpenStreetMap or driver reports) explains each.

It makes a few hundred tile requests at most (Mapillary allows 50,000 a day), two a second.
"""

from __future__ import annotations

import collections
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend"))

import httpx  # noqa: E402

from app import geo, mvt  # noqa: E402
from app.signs import Sign, SignCheck, classify, is_warning  # noqa: E402
from app.store import Store  # noqa: E402

IMG_URL = "https://tiles.mapillary.com/maps/vtp/mly1_public/2/14/{x}/{y}"
SIGN_URL = "https://tiles.mapillary.com/maps/vtp/mly_map_feature_traffic_sign/2/14/{x}/{y}"
PHOTO_KM = 0.025
SIGN_KM = 0.035
RECENT = time.mktime((2022, 1, 1, 0, 0, 0, 0, 0, 0))


def fetch(client: httpx.Client, url: str, token: str) -> bytes:
    for attempt in range(4):
        r = client.get(url, params={"access_token": token})
        if r.status_code == 200:
            return r.content
        if r.status_code in (204, 404):
            return b""
        if r.status_code in (401, 403):
            sys.exit(f"Mapillary refused the token (HTTP {r.status_code}). Check MAPILLARY_TOKEN.")
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{url}: HTTP {r.status_code}")


def bucket(lat: float, lng: float) -> tuple[int, int]:
    return (int(lat / 0.0005), int(lng / 0.0005))


def samples(route: geo.Route, step: float = 0.05):
    k = 0.0
    while k <= route.km:
        yield k, route.position_at(k)
        k += step


def main() -> None:
    token = os.environ.get("MAPILLARY_TOKEN", "").strip()
    if not token:
        sys.exit("Set MAPILLARY_TOKEN (a free client token from mapillary.com/dashboard/developers).")
    if geo.DATASET != "osm":
        sys.exit("Needs the real road data: set ROADS_FILE to roads.json.gz (or roads-slim.json.gz).")
    os.environ["SIGN_CHECK"] = "0"  # the app's own background check stays off while we measure
    store = Store()
    client = httpx.Client(timeout=30, headers={"User-Agent": "HighwaySaathi coverage check"})
    tiles_done: dict[str, tuple[list, list]] = {}
    restrictions = [r for r in store.restrictions.values() if r.active]
    checker = SignCheck(store, token="")

    print(f"# Mapillary coverage on the demo routes\n\nMeasured {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}. "
          f"Photo = a Mapillary image within {PHOTO_KM * 1000:.0f} m of the route line; sign = a detected traffic sign within {SIGN_KM * 1000:.0f} m.\n")
    seen_routes = set()
    for tid in [t for t in ("T2", "T4") if t in store.trucks]:
        lt = store.trucks[tid]
        store.route_options(tid)
        routes = list(lt.options) or [lt.route]
        for i, rt in enumerate(routes):
            key = (round(rt.km, 1), tuple(rt.main_roads()))
            if key in seen_routes:
                continue
            seen_routes.add(key)
            name = f"{tid} {lt.origin.name if lt.origin else ''} → {lt.dest.name if lt.dest else ''}, option {i + 1} ({rt.km:.0f} km via {', '.join(rt.main_roads())})"
            tiles = SignCheck.route_tiles(rt)
            images, signs = [], []
            for t in tiles:
                if t not in tiles_done:
                    x, y = (int(v) for v in t.split("/"))
                    time.sleep(0.5)
                    img = mvt.decode(fetch(client, IMG_URL.format(x=x, y=y), token) or b"", 14, x, y, {"image"})
                    time.sleep(0.5)
                    sg = mvt.decode(fetch(client, SIGN_URL.format(x=x, y=y), token) or b"", 14, x, y, {"traffic_sign"})
                    tiles_done[t] = (img.get("image", []), sg.get("traffic_sign", []))
                images += tiles_done[t][0]
                signs += tiles_done[t][1]
            grid: dict[tuple[int, int], list[tuple[float, float, float]]] = collections.defaultdict(list)
            for f in images:
                lat, lng = f["parts"][0][0]
                grid[bucket(lat, lng)].append((lat, lng, float(f["props"].get("captured_at") or 0) / 1000))
            n = covered = recent = 0
            newest = 0.0
            for _, (lat, lng) in samples(rt):
                n += 1
                b = bucket(lat, lng)
                best = None
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for p in grid.get((b[0] + dx, b[1] + dy), ()):
                            if geo.haversine_km((lat, lng), (p[0], p[1])) <= PHOTO_KM:
                                best = max(best or 0.0, p[2])
                if best is not None:
                    covered += 1
                    newest = max(newest, best)
                    if best >= RECENT:
                        recent += 1
            classes = collections.Counter()
            relevant = []
            for f in signs:
                lat, lng = f["parts"][0][0]
                k = geo.km_along(rt, lat, lng, SIGN_KM)
                if k is None:
                    continue
                v = str(f["props"].get("value") or "")
                classes[v] += 1
                kind = classify(v)
                if kind:
                    s = Sign(str(f["props"].get("id") or f["id"]), v, kind, lat, lng, last_seen=float(f["props"].get("last_seen_at") or 0) / 1000)
                    relevant.append((k, s, checker.explained_by(s, restrictions)))
            print(f"## {name}\n")
            print(f"- Map tiles: {len(tiles)}; photos in those tiles: {len(images)}")
            print(f"- Route length with a photo within {PHOTO_KM * 1000:.0f} m: **{100 * covered / max(1, n):.0f}%** (since 2022: {100 * recent / max(1, n):.0f}%)"
                  + (f"; newest photo {time.strftime('%b %Y', time.gmtime(newest))}" if newest else ""))
            print(f"- Traffic signs detected on the route: **{sum(classes.values())}** of {len(classes)} types; truck-relevant: **{len(relevant)}**\n")
            if relevant:
                print("| km | sign type | last seen | explained by |\n|---:|---|---|---|")
                for k, s, ex in sorted(relevant, key=lambda x: x[0]):
                    when = time.strftime("%b %Y", time.gmtime(s.last_seen)) if s.last_seen else "?"
                    why = f"{ex.kind} {ex.value if ex.value is not None else ''} ({ex.source})" if ex else "**nothing: would show as unverified**"
                    warn = " (warning)" if is_warning(s.value) else ""
                    print(f"| {k:.1f} | `{s.value}`{warn} | {when} | {why} |")
                print()
            if classes:
                print("<details><summary>All sign types on this route</summary>\n")
                for v, c in classes.most_common():
                    print(f"- `{v}` × {c}")
                print("\n</details>\n")
    print(f"_Tile requests made: {2 * len(tiles_done)}._")


if __name__ == "__main__":
    main()
