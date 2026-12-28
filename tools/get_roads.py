#!/usr/bin/env python3
"""Download the published road data for a hosted server into backend/data/roads.json.gz.

    python tools/get_roads.py              # uses ROADS_URL, else the repo's slim road file
    python tools/get_roads.py --force      # download again even if the file is already there

The "Build road data" GitHub workflow builds the roads from OpenStreetMap and attaches two
files to the release "road-data": roads.json.gz (full detail, about 575 MB in memory with
both regions) and roads-slim.json.gz (road shapes simplified to 5 m, about 340 MB, the
default here because it fits a 512 MB free instance). Hosts run this script while they
build, so the server starts with the real roads without the big file being committed.

It never fails the build: if the download does not work, the server still starts on the
small demo network and /healthz shows "roads": "demo". Standard library only.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_URL = "https://github.com/ramkirangaruda/voqalize/releases/download/road-data/roads-slim.json.gz"
DEFAULT_OUT = os.path.join(ROOT, "backend", "data", "roads.json.gz")
# The places to eat along those roads (app/food.py), built by the same workflow. Optional.
FOOD_URL = "https://github.com/ramkirangaruda/voqalize/releases/download/road-data/food.json.gz"
FOOD_OUT = os.path.join(ROOT, "backend", "data", "food.json.gz")


def check(path: str) -> str:
    """Raise if the file is not a road graph the app can load; return a one-line summary."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        g = json.load(f)
    if not g.get("nodes") or not g.get("edges"):
        raise ValueError("no nodes or edges in the file")
    meta = g.get("meta", {})
    return f"{len(g['edges'])} road pieces, regions {meta.get('regions')}, fetched {meta.get('fetched')}"


def check_food(path: str) -> str:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        d = json.load(f)
    if not isinstance(d.get("places"), list):
        raise ValueError("no places in the file")
    return f"{len(d['places'])} places to eat, fetched {d.get('meta', {}).get('fetched')}"


def get_food(force: bool) -> None:
    """Best effort: the server runs without it (food suggestions then use driver-added places only)."""
    url = os.environ.get("FOOD_URL") or FOOD_URL
    if url.strip().lower() in ("none", "off", "0"):
        return
    if os.path.exists(FOOD_OUT) and not force:
        try:
            print(f"get_roads: {FOOD_OUT} already there ({check_food(FOOD_OUT)}); keeping it.")
            return
        except Exception:  # noqa: BLE001
            pass
    try:
        summary = download(url, FOOD_OUT, check_fn=check_food, tries=2)
        print(f"get_roads: saved {FOOD_OUT}: {summary}")
    except Exception as exc:  # noqa: BLE001
        print(f"get_roads: no food places ({exc}); food suggestions will use driver-added places only.", file=sys.stderr)


def download(url: str, out: str, tries: int = 4, check_fn=None) -> str:
    os.makedirs(os.path.dirname(out), exist_ok=True)
    delay = 3
    for attempt in range(1, tries + 1):
        tmp = None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "highway-saathi-build"})
            with urllib.request.urlopen(req, timeout=120) as resp, tempfile.NamedTemporaryFile(
                dir=os.path.dirname(out), suffix=".part", delete=False
            ) as f:
                tmp = f.name
                shutil.copyfileobj(resp, f)
            summary = (check_fn or check)(tmp)
            os.chmod(tmp, 0o644)
            os.replace(tmp, out)
            return summary
        except Exception as exc:  # noqa: BLE001 - report and retry anything
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
            print(f"  attempt {attempt}/{tries} failed: {exc}", file=sys.stderr)
            if attempt == tries:
                raise
            time.sleep(delay)
            delay *= 2
    raise RuntimeError("unreachable")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("ROADS_URL") or DEFAULT_URL)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--force", action="store_true", help="download even if the file exists")
    args = ap.parse_args()

    get_food(args.force)
    if args.url.strip().lower() in ("none", "off", "demo", "0"):
        print("get_roads: ROADS_URL is off; the server will use the demo roads.")
        return 0
    if os.path.exists(args.out) and not args.force:
        try:
            print(f"get_roads: {args.out} already there ({check(args.out)}); keeping it.")
            return 0
        except Exception as exc:  # noqa: BLE001
            print(f"get_roads: existing file is unusable ({exc}); downloading again.")
    print(f"get_roads: downloading {args.url}")
    try:
        summary = download(args.url, args.out)
    except Exception as exc:  # noqa: BLE001
        print(
            f"get_roads: WARNING could not get road data ({exc}). The server will start on the demo roads.\n"
            "  Run the 'Build road data' workflow on GitHub (Actions tab), then redeploy.",
            file=sys.stderr,
        )
        return 0
    print(f"get_roads: saved {args.out} ({os.path.getsize(args.out) / 1e6:.1f} MB): {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
