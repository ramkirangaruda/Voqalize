"""Turn-by-turn steps and route choices for the Maps-style driver screen."""

import pytest
from fastapi.testclient import TestClient

from app import geo, guidance, roadnet
from app.store import Store

# A small grid near Peenya, Bengaluru (so the Bengaluru truck T4 exists on it).
W = (13.0200, 77.5000)
J = (13.0200, 77.5100)  # junction: Tumkur Road goes on east, Factory Road goes north
E = (13.0200, 77.5200)
N = (13.0300, 77.5100)
N2 = (13.0400, 77.5100)  # Factory Road becomes Lake Road here, straight on
S = (13.0100, 77.5100)


def way(wid, nodes, coords, **tags):
    return {"type": "way", "id": wid, "nodes": nodes, "geometry": [{"lat": c[0], "lon": c[1]} for c in coords], "tags": tags}


def grid():
    return [
        way(1, [1, 2], [W, J], highway="primary", name="Tumkur Road"),
        way(2, [2, 3], [J, E], highway="primary", name="Tumkur Road"),
        way(3, [2, 4], [J, N], highway="secondary", name="Factory Road"),
        way(4, [4, 5], [N, N2], highway="secondary", name="Lake Road"),
        way(5, [2, 6], [J, S], highway="secondary", name="Mill Road"),
        # A second way from W to E, a little longer: the alternative route.
        way(6, [1, 7, 3], [W, (13.0260, 77.5100), E], highway="trunk", name="Ring Road"),
    ]


@pytest.fixture()
def peenya():
    roadnet.install(roadnet.build_graph(grid(), {"source": "test"}))
    yield
    geo.use_demo()


def route(a, b):
    truck = geo.TRUCKS["T4"]
    r = roadnet.plan(roadnet.nearest(*a), roadnet.nearest(*b), truck, [])
    assert r is not None
    return r


def test_angles():
    assert guidance.turn_angle(90, 0) == -90  # heading east, then north: a left turn
    assert guidance.turn_angle(90, 180) == 90
    assert guidance.turn_angle(350, 10) == 20
    assert guidance.modifier(-90) == "left"
    assert guidance.modifier(30) == "slight right"
    assert guidance.modifier(150) == "sharp right"
    assert guidance.modifier(178) == "uturn"
    assert guidance.modifier(5) == "straight"


def test_left_turn_at_a_junction(peenya):
    r = route((13.0200, 77.5020), (13.0280, 77.5100))
    s = r.steps()
    assert [x["type"] for x in s] == ["depart", "turn", "arrive"]
    assert s[0]["road"] == "Tumkur Road"
    assert s[1]["mod"] == "left" and s[1]["road"] == "Factory Road"
    assert abs(s[1]["at"][0] - J[0]) < 1e-3 and abs(s[1]["at"][1] - J[1]) < 1e-3
    assert s[-1]["km"] == pytest.approx(r.km, abs=0.01)


def test_right_turn_and_straight_through(peenya):
    r = route((13.0200, 77.5020), (13.0120, 77.5100))
    assert [(x["type"], x["mod"]) for x in r.steps()][1] == ("turn", "right")
    # Straight across the junction on the same road: nothing to do until arriving.
    r = route((13.0200, 77.5020), (13.0200, 77.5180))
    assert [x["type"] for x in r.steps()] == ["depart", "arrive"]


def test_new_name_straight_on_is_continue(peenya):
    r = route((13.0250, 77.5100), (13.0380, 77.5100))
    s = r.steps()
    assert [x["type"] for x in s] == ["depart", "continue", "arrive"]
    assert s[1]["road"] == "Lake Road" and s[1]["mod"] == "straight"


def test_steps_are_in_the_route_json_and_cached(peenya):
    r = route((13.0200, 77.5020), (13.0280, 77.5100))
    d = r.as_dict()
    assert d["steps"] == r.steps()
    assert r.steps() is r.steps()


def test_demo_routes_have_steps():
    store = Store(":memory:", sim_factor=20)
    for tid, lt in store.trucks.items():
        s = lt.route.steps()
        assert s[0]["type"] == "depart" and s[-1]["type"] == "arrive"
        assert all(a["km"] <= b["km"] for a, b in zip(s, s[1:]))


def test_route_options_choose_and_start(peenya):
    from app.places import Place

    store = Store(":memory:", sim_factor=20)
    lt = store.trucks["T4"]
    lt.origin, lt.origin_anchor = Place("West", *W), roadnet.nearest(*W)
    assert store.set_destination("T4", Place("East", *E))["ok"]
    out = store.route_options("T4")
    opts = out["options"]
    assert out["selected"] == 0 and len(opts) == 2
    assert opts[0]["extra_min"] == 0 and opts[1]["minutes"] >= opts[0]["minutes"]
    assert "Ring Road" in opts[0]["main_roads"] and opts[1]["main_roads"] == ["Tumkur Road"]  # the trunk road is faster
    pick = store.choose_route("T4", 1)
    assert pick["ok"] and pick["selected"] == 1
    km = lt.route.km
    assert store.route_options("T4")["selected"] == 1  # remembered, not planned again
    store.start_trip("T4")
    assert lt.route.km == pytest.approx(km)  # the chosen route is kept
    assert store.choose_route("T4", 0)["ok"] is False  # too late once driving


def test_demo_route_options():
    store = Store(":memory:", sim_factor=20)
    opts = store.route_options("T1")["options"]
    assert opts and opts[0]["extra_min"] == 0


def test_options_api():
    from app import main

    c = TestClient(main.app)
    c.post("/api/reset")
    r = c.get("/api/trucks/T2/routes").json()
    assert r["options"] and "points" in r["options"][0]
    assert c.post("/api/trucks/T2/route", json={"index": 9}).status_code == 409
    st = c.get("/api/state?truck=T2").json()
    assert st["me"]["route"]["steps"][0]["type"] == "depart"


def test_stop_navigation_keeps_destination():
    store = Store(":memory:", sim_factor=20)
    lt = store.trucks["T2"]
    dest = lt.dest.name
    store.start_trip("T2")
    lt.km = 5.0
    here = lt.position()
    assert store.stop_trip("T2")["ok"]
    assert lt.status == "idle" and lt.dest.name == dest and lt.km == 0.0
    assert lt.route is not None and geo.haversine_km(lt.route.points[0], here) < 0.5
    assert store.stop_trip("T2")["ok"] is False  # nothing to stop now
    store.start_trip("T2")
    assert lt.status == "driving"
