import os

# Tests run on the small hand-drawn network unless a test installs its own road graph,
# whatever road data file happens to be in backend/data.
os.environ.setdefault("ROADS_FILE", "demo")
os.environ.setdefault("PLACES_ONLINE", "0")
os.environ.setdefault("PLACES_CACHE", os.path.join(os.path.dirname(__file__), ".places_cache.json"))
