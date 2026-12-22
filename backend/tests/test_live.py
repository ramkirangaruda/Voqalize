"""Live state (memory and Redis) and the write budget on the database."""

import asyncio
import os
import time

import pytest

from app import geo, live as livemod
from app.store import Store

from .test_livegps import T0, trace

REDIS = os.environ.get("TEST_REDIS_URL")
BACKENDS = ["memory"] + (["redis"] if REDIS else [])


@pytest.fixture(params=BACKENDS)
def lv(request):
    if request.param == "redis":
        import redis

        redis.Redis.from_url(REDIS).flushdb()
        return livemod.RedisLive(REDIS)
    return livemod.Live()


def test_positions_expire_and_trips_round_trip(lv):
    lv.set_position("T1", {"lat": 12.9, "lng": 77.6, "ts": 1.0, "acc": 5, "speed": 3, "bearing": 10}, force=True)
    assert lv.position("T1")["lat"] == 12.9
    assert "T1" in lv.positions()
    lv.save_trip("T1", {"status": "driving", "x": 1}, force=True)
    assert lv.load_trip("T1") == {"status": "driving", "x": 1}
    lv.clear_trip("T1")
    assert lv.load_trip("T1") is None


def test_position_writes_are_throttled(lv):
    lv.set_position("T1", {"lat": 1.0, "lng": 1.0}, force=True)
    lv.set_position("T1", {"lat": 2.0, "lng": 2.0})  # within 5 s: skipped
    assert lv.position("T1")["lat"] == 1.0


def test_alerts_reach_a_subscriber_and_the_catch_up_log(lv):
    async def run():
        lv.bind_loop(asyncio.get_running_loop())
        got = []

        async def reader():
            async for a in lv.stream("T1"):
                if a:
                    got.append(a)
                    return

        task = asyncio.ensure_future(reader())
        await asyncio.sleep(0.3)  # subscribed
        lv.publish_alert("T1", {"seq": 7, "type": "approach", "ts": time.time(), "text": "x"})
        await asyncio.wait_for(task, 3)
        return got

    got = asyncio.run(run())
    assert got and got[0]["seq"] == 7
    assert [a["seq"] for a in lv.recent_alerts("T1", after=0)] == [7]
    assert lv.recent_alerts("T1", after=7) == []


def test_gps_history_is_batched_not_one_row_per_fix():
    geo.use_demo()
    store = Store(":memory:", sim_factor=1)
    store.start_trip("T2")
    writes = []
    real = store.db.insert_many
    store.db.insert_many = lambda *a, **k: (writes.append(len(a[2])), real(*a, **k))[1]
    fixes = trace(store.trucks["T2"].route, speed=15.0, end_km=3.0)  # ~200 fixes, one per second
    for f in fixes:
        store.ingest_fix("T2", f, now=f["t"] / 1000.0)
    assert len(fixes) > 150
    in_db = store.db.execute("SELECT COUNT(*) FROM gps_points").fetchone()[0]
    store.flush()
    total = store.db.execute("SELECT COUNT(*) FROM gps_points").fetchone()[0]
    assert total <= len(fixes) / 3 + 2, "history should be a sample, not every fix"
    assert total >= 1
    assert len(writes) <= 3, f"{len(writes)} database writes for {len(fixes)} fixes"


def test_trip_survives_a_server_restart():
    geo.use_demo()
    lv = livemod.Live()
    a = Store(":memory:", sim_factor=1)
    a.attach_live(lv)
    a.start_trip("T2")
    fixes = trace(a.trucks["T2"].route, speed=15.0, end_km=4.0)
    for f in fixes:
        a.ingest_fix("T2", f, now=f["t"] / 1000.0)
    a._persist(a.trucks["T2"], force=True)
    dest = a.trucks["T2"].dest.name
    # A new server process: fresh Store, same live state.
    b = Store(":memory:", sim_factor=1)
    b.attach_live(lv)
    t = b.trucks["T2"]
    assert t.status == "driving" and t.source == "gps"
    assert t.dest.name == dest
    assert t.route is not None and t.route.km < a.trucks["T2"].route.km  # planned from where it was
