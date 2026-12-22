#!/usr/bin/env python3
"""Make a road graph lighter for a small server by simplifying road shapes.

    python tools/slim_roads.py backend/data/roads.json.gz roads-slim.json.gz          # 5 m
    python tools/slim_roads.py in.json.gz out.json.gz --tolerance 3

OpenStreetMap draws a road with a shape point every few metres. The server keeps every
point in memory several times over (the road's shape, its distance profile and the
nearest-road index), and with both regions that does not fit in a 512 MB free instance.
This removes shape points that lie within ``--tolerance`` metres of the simplified line
(Douglas-Peucker), which drops about three in four of them at 5 m.

What does not change: the road network itself (every node, every road piece, which ends it
connects, its tags), each piece's length (``len`` was measured on the full shape when the
graph was built, so travel times and distances stay the same) and the restriction points.
A drawn route can be up to the tolerance away from the exact road centre line, which is
less than a lane-and-a-half at 5 m. Standard library only.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))


def simplify(pts: list[list[float]], tol_m: float) -> list[list[float]]:
    """Douglas-Peucker on [lat, lng] points in a local metric projection; keeps both ends."""
    if len(pts) < 3:
        return pts
    lat0 = math.radians(pts[0][0])
    kx, ky = 111_320.0 * math.cos(lat0), 110_540.0
    xy = [(p[1] * kx, p[0] * ky) for p in pts]
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        ax, ay = xy[i]
        dx, dy = xy[j][0] - ax, xy[j][1] - ay
        seg = dx * dx + dy * dy
        far, at = -1.0, -1
        for k in range(i + 1, j):
            px, py = xy[k][0] - ax, xy[k][1] - ay
            t = 0.0 if seg == 0 else max(0.0, min(1.0, (px * dx + py * dy) / seg))
            d = math.hypot(px - t * dx, py - t * dy)
            if d > far:
                far, at = d, k
        if far > tol_m:
            keep[at] = True
            stack += [(i, at), (at, j)]
    return [p for p, k in zip(pts, keep) if k]


def slim(graph: dict, tol_m: float) -> tuple[int, int]:
    nodes = graph["nodes"]
    before = after = 0
    for e in graph["edges"]:
        via = e.get("via")
        if not via:
            continue
        before += len(via)
        if "len" not in e or not e["len"]:
            # Keep the true length before the shape is simplified.
            from app.geo import haversine_km

            full = [tuple(nodes[e["a"]]), *map(tuple, via), tuple(nodes[e["b"]])]
            e["len"] = round(sum(haversine_km(full[i], full[i + 1]) for i in range(len(full) - 1)), 4)
        new = simplify([nodes[e["a"]], *via, nodes[e["b"]]], tol_m)[1:-1]
        after += len(new)
        if new:
            e["via"] = new
        else:
            del e["via"]
    graph.setdefault("meta", {})["simplified_m"] = tol_m
    return before, after


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--tolerance", type=float, default=5.0, help="metres (default 5)")
    args = ap.parse_args()
    with gzip.open(args.src, "rt", encoding="utf-8") as f:
        graph = json.load(f)
    before, after = slim(graph, args.tolerance)
    with gzip.open(args.out, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(graph, f, separators=(",", ":"))
    print(f"{args.out}: shape points {before:,} -> {after:,} at {args.tolerance:g} m "
          f"({os.path.getsize(args.out) / 1e6:.1f} MB, was {os.path.getsize(args.src) / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
