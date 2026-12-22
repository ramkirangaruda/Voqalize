"""Send a GPS trace to a running server, as a phone would. For tests and the demo video.

  python tools/replay_gps.py --server http://localhost:8000 --truck T2 --route --speed 20
  python tools/replay_gps.py --server http://localhost:8000 --truck T4 --gpx my_drive.gpx --rate 5

``--route`` drives the truck's own planned route (fetched from the server) with GPS noise.
``--gpx`` replays a recorded file (any GPX with <trkpt lat lon><time>). ``--rate`` plays it
faster than real time (5 = five times faster). The truck must have a trip started
(POST /api/trucks/T2/start, or the Start button) for progress to count.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import time
import urllib.request
from datetime import datetime


def call(url: str, data: dict | None = None):
    req = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def bearing(a, b) -> float:
    la1, la2, dl = math.radians(a[0]), math.radians(b[0]), math.radians(b[1] - a[1])
    y = math.sin(dl) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def hav(a, b) -> float:
    p = math.pi / 180
    h = math.sin((b[0] - a[0]) * p / 2) ** 2 + math.cos(a[0] * p) * math.cos(b[0] * p) * math.sin((b[1] - a[1]) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def from_route(points, speed: float, noise: float):
    """One fix per second along the route polyline at ``speed`` m/s."""
    rnd = random.Random(7)
    out, carry = [], 0.0
    for a, b in zip(points, points[1:]):
        seg = hav(a, b) * 1000
        brg = bearing(a, b)
        d = carry
        while d < seg:
            f = d / seg if seg else 0
            lat, lng = a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
            out.append({"lat": lat + rnd.gauss(0, noise) / 110570, "lng": lng + rnd.gauss(0, noise) / (111320 * math.cos(math.radians(lat))),
                        "acc": round(noise + 3, 1), "speed": speed, "bearing": brg})
            d += speed
        carry = d - seg
    return out


def from_gpx(path: str):
    text = open(path, encoding="utf-8").read()
    out, last_t = [], None
    for m in re.finditer(r'<trkpt[^>]*lat="([-\d.]+)"[^>]*lon="([-\d.]+)"[^>]*>(.*?)</trkpt>', text, re.S):
        lat, lng, body = float(m.group(1)), float(m.group(2)), m.group(3)
        t = re.search(r"<time>([^<]+)</time>", body)
        ts = datetime.fromisoformat(t.group(1).replace("Z", "+00:00")).timestamp() if t else (last_t or 0) + 1
        brg = bearing((out[-1]["lat"], out[-1]["lng"]), (lat, lng)) if out else None
        spd = hav((out[-1]["lat"], out[-1]["lng"]), (lat, lng)) * 1000 / max(0.5, ts - out[-1]["_t"]) if out else 0.0
        out.append({"lat": lat, "lng": lng, "acc": 8.0, "speed": spd, "bearing": brg, "_t": ts})
        last_t = ts
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--truck", default="T2")
    ap.add_argument("--route", action="store_true", help="drive the truck's own planned route")
    ap.add_argument("--gpx")
    ap.add_argument("--speed", type=float, default=15.0, help="m/s for --route (15 = 54 km/h)")
    ap.add_argument("--noise", type=float, default=6.0, help="metres of GPS noise for --route")
    ap.add_argument("--rate", type=float, default=1.0, help="play this many times faster than real time")
    a = ap.parse_args()
    base = a.server.rstrip("/")
    if a.gpx:
        fixes = from_gpx(a.gpx)
    else:
        me = call(f"{base}/api/state?truck={a.truck}")["me"]
        if not me.get("route"):
            raise SystemExit("this truck has no route yet; start a trip first")
        fixes = from_route(me["route"]["points"], a.speed, a.noise)
    print(f"{len(fixes)} fixes for {a.truck}, {a.rate}x speed")
    t0 = time.time()
    for i, f in enumerate(fixes):
        body = {k: v for k, v in f.items() if not k.startswith("_")}
        body["t"] = int(time.time() * 1000)
        r = call(f"{base}/api/trucks/{a.truck}/fix", body)
        if i % 20 == 0 or r.get("rerouted") or not r.get("accepted"):
            print(f"{i:5d}  {r.get('gps', '-'):10s} km {r.get('km', '-')}  left {r.get('remaining_km', '-')}  {'REROUTED ' if r.get('rerouted') else ''}{r.get('reason', '')}")
        time.sleep(max(0.0, (i + 1) / a.rate - (time.time() - t0)))


if __name__ == "__main__":
    main()
