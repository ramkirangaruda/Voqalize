"""Alert delivery: pushed the moment it is raised, and measured."""

from fastapi.testclient import TestClient

from app import main
from app.store import Store


def test_hook_fires_when_alert_raised():
    store = Store(":memory:", sim_factor=200)
    seen = []
    store.alert_hook = lambda tid, a: seen.append((tid, a))
    store.start_trip("T2")
    for _ in range(4000):
        store.tick(0.5)
        if seen:
            break
    assert seen, "no alert was raised on a whole trip"
    tid, a = seen[0]
    assert tid == "T2" and a["seq"] >= 1 and a["type"] in ("approach", "blocked", "held", "arrived")
    view = store.truck_view("T2", after_alert=0)
    assert all("age_ms" in x for x in view["alerts"])


def test_a_broken_listener_does_not_stop_the_simulation():
    store = Store(":memory:", sim_factor=200)

    def boom(*_):
        raise RuntimeError("listener died")

    store.alert_hook = boom
    store.start_trip("T2")
    for _ in range(4000):
        store.tick(0.5)  # must not raise


def test_metrics_and_stats():
    c = TestClient(main.app)
    c.post("/api/reset")
    for i, (ch, path, age, q, rep) in enumerate([("sse", "voice", 120, 0, 900), ("sse", "voice", 150, 800, 1100), ("poll", "text", 600, 0, 300)]):
        r = c.post("/api/alert-metrics", json={"seq": i + 1, "type": "approach", "channel": ch, "path": path, "age_ms": age, "queue_ms": q, "reply_ms": rep})
        assert r.status_code == 200
    c.post("/api/alert-metrics", json={"seq": 9, "type": "blocked", "channel": "sse", "path": "skipped", "age_ms": 70000, "ok": False, "note": "stale"})
    s = c.get("/api/alert-stats").json()
    assert s["alerts"] == 4 and s["spoken"] == 3 and s["failed"] == 1 and s["skipped_stale"] == 1
    assert s["raised_to_first_words_ms"]["p50"] == 1020  # totals are 1020, 2050 and 900
    assert s["by_channel"] == {"sse": 3, "poll": 1}
    c.post("/api/reset")
    assert c.get("/api/alert-stats").json()["alerts"] == 0
