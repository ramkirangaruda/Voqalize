"""Real GPS: following a route from noisy phone fixes, and noticing a wrong turn."""

import math
import random

import pytest

from app import geo, livegps, roadnet
from app.store import Store

T0 = 1_800_000_000.0


def trace(route, start_km=0.0, speed=15.0, noise_m=6.0, seed=1, hz=1.0, end_km=None):
    """Fixes along a route, as a phone would report them: noisy position, speed and bearing."""
    rnd = random.Random(seed)
    end_km = route.km if end_km is None else end_km
    out, km, t = [], start_km, T0
    while km <= end_km:
        lat, lng = route.position_at(km)
        ahead = route.position_at(min(route.km, km + 0.02))
        brg = roadnet.bearing_deg((lat, lng), ahead) if ahead != (lat, lng) else None
        dlat = rnd.gauss(0, noise_m) / 110570.0
        dlng = rnd.gauss(0, noise_m) / (111320.0 * math.cos(math.radians(lat)))
        out.append({"lat": lat + dlat, "lng": lng + dlng, "t": int((T0 + len(out) / hz) * 1000), "acc": 8.0, "speed": speed, "bearing": brg})
        km += speed / hz / 1000.0
    return out


@pytest.fixture()
def world():
    geo.use_demo()
    store = Store(":memory:", sim_factor=1)
    lt = store.trucks["T2"]
    store.start_trip("T2")
    return store, lt


def feed(store, fixes, truck="T2"):
    results = []
    for f in fixes:
        results.append(store.ingest_fix(truck, f, now=f["t"] / 1000.0))
    return results


def test_follows_route_monotonically_and_arrives(world):
    store, lt = world
    route = lt.route
    kms = []
    for f in trace(route, speed=20.0):
        r = store.ingest_fix("T2", f, now=f["t"] / 1000.0)
        assert r["accepted"]
        kms.append(lt.km)
    assert all(b >= a for a, b in zip(kms, kms[1:])), "progress went backwards"
    assert lt.status == "arrived"
    assert lt.source == "gps"
    assert not any(a.type == "held" for a in lt.alerts)


def test_progress_is_close_to_truth(world):
    store, lt = world
    route = lt.route
    fixes = trace(route, speed=15.0, end_km=route.km * 0.6)
    feed(store, fixes)
    truth = (len(fixes) - 1) * 15.0 / 1000.0
    assert abs(lt.km - truth) < 0.08, (lt.km, truth)


def test_standing_still_does_not_creep(world):
    store, lt = world
    route = lt.route
    feed(store, trace(route, speed=15.0, end_km=2.0))
    km_before = lt.km
    rnd = random.Random(3)
    lat, lng = route.position_at(km_before)
    t = int(T0 * 1000) + 10_000_000
    for i in range(120):  # two minutes at a red light, with GPS wobble
        f = {"lat": lat + rnd.gauss(0, 7) / 110570.0, "lng": lng + rnd.gauss(0, 7) / 111320.0, "t": t + i * 1000, "acc": 10.0, "speed": 0.0, "bearing": None}
        store.ingest_fix("T2", f, now=f["t"] / 1000.0)
    assert lt.km - km_before < 0.03, "wobble was counted as driving"
    assert lt.gps.status in ("stopped", "on_route")


def test_glitch_and_low_accuracy_are_ignored(world):
    store, lt = world
    fixes = trace(lt.route, speed=15.0, end_km=1.5)
    feed(store, fixes[:40])
    km = lt.km
    bad = dict(fixes[40], lat=fixes[40]["lat"] + 0.02)  # 2 km sideways in one second
    assert store.ingest_fix("T2", bad, now=bad["t"] / 1000.0)["reason"] == "jump"
    poor = dict(fixes[41], acc=300.0)
    assert store.ingest_fix("T2", poor, now=poor["t"] / 1000.0)["reason"] == "low_accuracy"
    assert lt.km == km
    r = store.ingest_fix("T2", fixes[42], now=fixes[42]["t"] / 1000.0)
    assert r["accepted"] and lt.km > km


def test_signal_gap_then_catch_up(world):
    store, lt = world
    fixes = trace(lt.route, speed=15.0, end_km=2.5)
    feed(store, fixes[:60])
    km = lt.km
    later = dict(fixes[100], t=fixes[60]["t"] + 30_000)  # 30 s with no signal, ~0.45 km on
    r = store.ingest_fix("T2", later, now=later["t"] / 1000.0)
    assert r["accepted"] and not r["rerouted"]
    assert lt.km > km + 0.3


def _branch_after_junction(route):
    """A road that leaves the route at its first junction: (junction km, edge id, points outward)."""
    first_edge, _, k_end = route.spans[0]
    junction = route.position_at(k_end)
    used = {sp[0] for sp in route.spans}
    for eid, e in geo.EDGES.items():
        if eid in used:
            continue
        pts = e.points(geo.NODES)
        for pl in (pts, list(reversed(pts))):
            if geo.haversine_km(pl[0], junction) < 0.02:
                return k_end, eid, pl
    raise AssertionError("no branch at the first junction in this network")


def test_wrong_turn_triggers_reroute_from_there(world):
    store, lt = world
    old_route = lt.route
    k_junction, branch, pl = _branch_after_junction(old_route)
    # Drive the planned road up to the junction, then turn onto the other road.
    fixes = trace(old_route, speed=15.0, end_km=k_junction)
    n_before = len(fixes)
    rnd = random.Random(5)
    out = pl
    km_out, t, k = 0.0, fixes[-1]["t"], 0
    side = []
    while km_out < 3.0:
        km_out += 0.015
        t += 1000
        pos = None
        acc = 0.0
        for a, b in zip(out, out[1:]):
            seg = geo.haversine_km(a, b)
            if acc + seg >= km_out:
                f = (km_out - acc) / seg
                pos = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
                brg = roadnet.bearing_deg(a, b)
                break
            acc += seg
        if pos is None:
            break
        side.append({"lat": pos[0] + rnd.gauss(0, 6) / 110570.0, "lng": pos[1] + rnd.gauss(0, 6) / 111320.0, "t": t, "acc": 8.0, "speed": 15.0, "bearing": brg})
    rerouted_after = None
    for i, f in enumerate(fixes + side):
        r = store.ingest_fix("T2", f, now=f["t"] / 1000.0)
        if r["rerouted"]:
            rerouted_after = i - n_before
            break
    assert rerouted_after is not None, "the driver took another road and nothing happened"
    assert rerouted_after <= 14, f"noticed only {rerouted_after} fixes (about {rerouted_after * 15} m) after the turn"
    assert lt.route is not old_route
    assert lt.last_reroute["reason"] == "off_route"
    # The new route begins on the road the truck is now on and still ends at the destination.
    assert lt.route.spans[0][0] == branch
    assert geo.haversine_km(lt.route.points[-1], (lt.dest_anchor.lat, lt.dest_anchor.lng)) < 0.12


def test_no_reroute_for_noise_on_the_route(world):
    store, lt = world
    rr = [r["rerouted"] for r in feed(store, trace(lt.route, speed=15.0, noise_m=15.0, seed=9))]
    assert not any(rr)


def test_simulator_never_moves_a_gps_truck(world):
    store, lt = world
    feed(store, trace(lt.route, speed=15.0, end_km=1.0))
    km = lt.km
    for _ in range(50):
        store.tick(0.5)
    assert lt.km == km


def test_alerts_raised_from_real_position(world):
    store, lt = world
    feed(store, trace(lt.route, speed=25.0))
    kinds = {a.type for a in lt.alerts}
    assert "approach" in kinds or "blocked" in kinds
    assert "arrived" in kinds


def test_idle_truck_plans_from_where_it_is(world):
    geo.use_demo()
    store = Store(":memory:", sim_factor=1)
    lt = store.trucks["T3"]
    route = store.plan("T3")
    lat, lng = route.position_at(route.km * 0.3)
    store.ingest_fix("T3", {"lat": lat, "lng": lng, "t": int(T0 * 1000), "acc": 8.0, "speed": 0.0, "bearing": None}, now=T0)
    assert lt.origin.name == "Current location"
    assert geo.haversine_km(lt.route.points[0], (lat, lng)) < 0.05
    assert lt.route.km < route.km


def test_api_accepts_fixes_and_reports_gps_state():
    from fastapi.testclient import TestClient

    from app import main

    geo.use_demo()
    c = TestClient(main.app)
    c.post("/api/reset")
    st = c.get("/api/state?truck=T3").json()["me"]
    assert st["gps"]["status"] == "simulated"
    lat, lng = st["lat"], st["lng"]
    r = c.post("/api/trucks/T3/fix", json={"lat": lat, "lng": lng, "t": int(T0 * 1000), "acc": 9, "speed": 0})
    assert r.status_code == 200 and r.json()["accepted"]
    me = c.get("/api/state?truck=T3").json()["me"]
    assert me["gps"]["source"] == "gps" and me["gps"]["fixes"] == 1
    assert c.post("/api/trucks/T3/fix", json={"lat": 95, "lng": 0}).status_code == 422
    batch = [{"lat": lat, "lng": lng, "t": int(T0 * 1000) + 1000 * i, "acc": 9, "speed": 0} for i in range(1, 6)]
    r = c.post("/api/trucks/T3/fixes", json=batch).json()
    assert r["received"] == 5 and r["accepted"] == 5
