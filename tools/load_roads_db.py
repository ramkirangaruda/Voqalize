"""Load the downloaded road file into PostgreSQL (PostGIS), so a hosted server needs no
big file in git.

  python tools/fetch_osm.py --regions blr           # once, on your computer: makes backend/data/roads.json.gz
  set DATABASE_URL=postgresql://user:pass@host/db   # your Neon connection string
  python tools/load_roads_db.py                     # copies the roads into the database

After this the server reads its roads from the database at start-up (when no roads file is
present and ROADS_FILE is not "demo"). Run it again after a new download to replace them.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

from app import db as dbmod  # noqa: E402
from app import roadnet  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend", "data", "roads.json.gz"))
    ap.add_argument("--set", default="default", help="name of the road set to write")
    a = ap.parse_args()
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        raise SystemExit("Set DATABASE_URL to your PostgreSQL connection string first.")
    if not os.path.exists(a.file):
        raise SystemExit(f"{a.file} not found. Run tools/fetch_osm.py first.")
    t0 = time.time()
    graph = roadnet.load_graph(a.file)
    print(f"read {len(graph['edges'])} roads, {len(graph['nodes'])} junctions from {a.file}")
    d = dbmod.connect(url)
    print(f"writing to the database (this can take a few minutes on a free database)...")
    counts = roadnet.save_graph_db(graph, d, a.set)
    print(f"done in {time.time() - t0:.0f} s: {counts}")


if __name__ == "__main__":
    main()
