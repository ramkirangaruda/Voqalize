"""The database layer: migrations, rows, and (on PostgreSQL) PostGIS."""

import os

import pytest

from app import db as dbmod
from app import geo, roadnet
from app.store import Store

from .osm_fixture import elements

PG = bool(os.environ.get("TEST_DATABASE_URL"))


def test_migrations_apply_once_and_rows_read_both_ways():
    d = dbmod.connect(":memory:") if not PG else dbmod.connect(os.environ["TEST_DATABASE_URL"])
    versions = {r["version"] for r in d.execute("SELECT version FROM schema_migrations").fetchall()}
    assert {"0001_core", "0003_roads"} <= versions
    assert d.migrate() == []  # nothing left to apply
    d.execute("INSERT INTO events (ts, truck_id, kind, detail) VALUES (?,?,?,?)", (1.5, "T1", "x", "has 100% in it"))
    # A literal % in the SQL (LIKE patterns) must work with and without parameters.
    assert d.execute("SELECT COUNT(*) FROM events WHERE detail LIKE '%100%%'").fetchone()[0] == 1
    assert d.execute("SELECT COUNT(*) FROM events WHERE detail LIKE '%100%' AND kind = ?", ("x",)).fetchone()[0] == 1
    row = d.execute("SELECT ts, kind FROM events WHERE kind = ?", ("x",)).fetchone()
    assert row["ts"] == 1.5 and row[1] == "x"
    assert d.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1


def test_coordinates_keep_full_precision():
    d = dbmod.connect(os.environ["TEST_DATABASE_URL"]) if PG else dbmod.connect(":memory:")
    d.execute("INSERT INTO gps_points (truck_id, ts, lat, lng) VALUES (?,?,?,?)", ("T1", 1.0, 12.971598765432, 77.594562345678))
    r = d.execute("SELECT lat, lng FROM gps_points").fetchone()
    assert r["lat"] == 12.971598765432 and r["lng"] == 77.594562345678


def test_road_graph_round_trips_through_the_database():
    graph = roadnet.build_graph(elements(), {"source": "test"})
    d = dbmod.connect(os.environ["TEST_DATABASE_URL"]) if PG else dbmod.connect(":memory:")
    counts = roadnet.save_graph_db(graph, d, "t")
    assert counts["edges"] == len(graph["edges"])
    back = roadnet.load_graph_db(d, "t")
    assert back["edges"] == sorted(graph["edges"], key=lambda e: e["id"])
    assert back["nodes"] == graph["nodes"]
    assert back["meta"] == graph["meta"]
    assert roadnet.load_graph_db(d, "missing") is None
    # And it is a usable network.
    roadnet.install(back)
    try:
        assert roadnet.nearest(*next(iter(graph["nodes"].values())), max_km=0.5) is not None
    finally:
        geo.use_demo()


@pytest.mark.skipif(not PG, reason="needs PostgreSQL with PostGIS (set TEST_DATABASE_URL)")
def test_store_uses_postgres_and_postgis_answers_spatial_questions():
    store = Store(":memory:")  # SAATHI_FORCE_DB points it at PostgreSQL during these tests
    assert store.db.kind == "postgres"
    ext = store.db.execute("SELECT extname FROM pg_extension WHERE extname = 'postgis'").fetchone()
    assert ext is not None
    # Reports within 300 m of a point, in SQL.
    r = next(iter(store.restrictions.values()))
    near = store.db.execute(
        "SELECT COUNT(*) FROM restrictions WHERE ST_DWithin(geom::geography, ST_SetSRID(ST_MakePoint(?, ?), 4326)::geography, 300)",
        (r.lng, r.lat),
    ).fetchone()[0]
    assert near >= 1
    # Road edges got real geometry.
    graph = roadnet.build_graph(elements(), {"source": "test"})
    roadnet.save_graph_db(graph, store.db, "g")
    n = store.db.execute("SELECT COUNT(*) FROM road_edges WHERE set_id = 'g' AND geom IS NOT NULL AND ST_Length(geom::geography) > 0").fetchone()[0]
    assert n == len(graph["edges"])
    store.db.execute("SELECT 1")
