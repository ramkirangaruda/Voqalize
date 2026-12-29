import os
import sys

# Tests run on the small hand-drawn network unless a test installs its own road graph,
# whatever road data file happens to be in backend/data.
os.environ.setdefault("ROADS_FILE", "demo")
os.environ.setdefault("PLACES_ONLINE", "0")
os.environ.setdefault("FOOD_FILE", "none")  # food places only where a test puts them
os.environ["SAATHI_AUTH"] = "off"  # tests/test_auth.py turns sign-in on; everywhere else the caller is the owner
os.environ.setdefault("PLACES_CACHE", os.path.join(os.path.dirname(__file__), ".places_cache.json"))


# ── run the whole suite on PostgreSQL + PostGIS ─────────────────────────────
# TEST_DATABASE_URL=postgresql://user:pass@host/db pytest   (the database is wiped per test)
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _postgres_for_every_test(monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        yield
        return
    import psycopg

    with psycopg.connect(url, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS public CASCADE")
        c.execute("CREATE SCHEMA public")
    monkeypatch.setenv("SAATHI_FORCE_DB", url)
    main = sys.modules.get("app.main")
    if main and main.store.db.kind == "postgres":  # shared by the API tests; its tables went with the schema
        main.store.db.migrate()
        main.identity.seed()
    yield
