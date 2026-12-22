"""The real-road engine, run on a small made-up OpenStreetMap extract."""

import datetime

import pytest

from app import geo, roadnet
from app.geo import Restriction, Truck

from .osm_fixture import H, M, P, Q, elements, way


@pytest.fixture()
def osm():
    graph = roadnet.build_graph(elements(), {"source": "test"})
    roadnet.install(graph)
    yield graph
    geo.use_demo()


def truck(height=3.2, gvw=16.0, axle=7.0):
    return Truck("TX", "KA 00 XX 0000", "Test", height, gvw, 4.5, "kn", axle_t=axle, home="BLR")


def restrictions():
    return [dataclasses_replace(r) for r in geo.OSM_RESTRICTIONS]


def dataclasses_replace(r):
    import dataclasses

    return dataclasses.replace(r)


def test_builder_splits_ways_and_reads_tags(osm):
    by_road = {e["road"] for e in osm["edges"]}
    assert "NH44" in by_road and any("Detour" in r for r in by_road)
    low = [e for e in osm["edges"] if e.get("mh")]
    assert low and low[0]["mh"] == 3.5 and low[0].get("br") == 1
    assert any(e.get("toll") for e in osm["edges"])
    assert osm["points"] and osm["points"][0]["value"] == 3.0
    assert geo.DATASET == "osm"


def test_tag_parsing():
    assert roadnet.parse_metres("4.5 m") == 4.5
    assert roadnet.parse_metres("14'6\"") == pytest.approx(4.42, abs=0.01)
    assert roadnet.parse_metres("none") is None
    assert roadnet.parse_tonnes("7.5") == 7.5
    assert roadnet.parse_tonnes("12000 kg") == 12.0
    assert roadnet._condition_window({"hgv:conditional": "no @ (06:00-22:00)"}) == "06:00-22:00"


def test_osm_tags_become_restrictions(osm):
    kinds = {r.kind for r in geo.OSM_RESTRICTIONS}
    assert "low_clearance" in kinds
    assert all(r.source == "osm" for r in geo.OSM_RESTRICTIONS)


def test_nearest_road_snaps_points(osm):
    a = roadnet.nearest(12.9730, 77.5700, max_km=5)
    assert a is not None and a.dist_km < 5
    assert roadnet.nearest(20.0, 70.0, 5) is None


def test_short_truck_takes_the_direct_road_tall_truck_takes_the_detour(osm):
    o, d = roadnet.nearest(*P), roadnet.nearest(*H)
    rs = restrictions()
    short = roadnet.plan(o, d, truck(3.0), rs)
    tall = roadnet.plan(o, d, truck(3.8), rs)
    assert short and tall
    assert "Detour Road" not in short.roads
    assert "Detour Road" in tall.roads
    assert tall.km > short.km
    assert tall.toll_km > 0 and short.toll_km == 0


def test_a_driver_report_changes_the_route(osm):
    o, d = roadnet.nearest(*P), roadnet.nearest(*H)
    rs = restrictions()
    assert "Detour Road" not in roadnet.plan(o, d, truck(3.0), rs).roads
    lat, lng = geo.mid = ((Q[0] + M[0]) / 2, (Q[1] + M[1]) / 2)
    report = Restriction("D1", "road_closed", None, lat, lng, geo.nearest_edge(lat, lng), "closed", "driver", "T4", 0.0)
    assert "Detour Road" in roadnet.plan(o, d, truck(3.0), rs + [report]).roads
    report.disputes = 3  # drivers say it has reopened
    assert "Detour Road" not in roadnet.plan(o, d, truck(3.0), rs + [report]).roads


def test_a_wrong_osm_tag_can_be_disputed_by_drivers(osm):
    o, d = roadnet.nearest(*P), roadnet.nearest(*H)
    rs = restrictions()
    low = next(r for r in rs if r.kind == "low_clearance" and r.id.startswith("O-w2"))
    assert "Detour Road" in roadnet.plan(o, d, truck(3.8), rs).roads
    low.disputes = 2  # two drivers say the underpass is not there
    assert "Detour Road" not in roadnet.plan(o, d, truck(3.8), rs).roads


def test_start_and_end_part_way_along_a_road(osm):
    pts = [(12.99, 77.55), (12.90, 77.66)]
    o, d = roadnet.nearest(*pts[0]), roadnet.nearest(*pts[1])
    r = roadnet.plan(o, d, truck(3.0), restrictions())
    assert r is not None
    assert r.points[0] == pytest.approx((o.lat, o.lng), abs=1e-4)
    assert r.points[-1] == pytest.approx((d.lat, d.lng), abs=1e-4)
    assert r.cum_km[-1] == pytest.approx(sum(b - a for a, b in zip(r.cum_km, r.cum_km[1:])), rel=1e-6)


def test_same_road_both_directions(osm):
    a = roadnet.anchor_at("w1_0", 0.2)
    b = roadnet.anchor_at("w1_0", 0.8)
    fwd = roadnet.plan(a, b, truck(), [])
    back = roadnet.plan(b, a, truck(), [])
    assert fwd and back and fwd.km == pytest.approx(back.km, rel=1e-3)


def test_one_way_road_is_not_driven_backwards(osm):
    slip = next(e for e in geo.EDGES.values() if e.road == "Slip road")
    assert slip.oneway == 1
    a = roadnet.anchor_at(slip.id, 0.9)
    b = roadnet.anchor_at(slip.id, 0.1)
    r = roadnet.plan(a, b, truck(), [])
    assert r is None or r.km > 2 * slip.length_km * 0.5  # cannot just reverse along the slip road


def test_time_window_ban(osm):
    far = (12.62, 77.98)
    extra = [
        way(7, [5, 7], [H, (12.70, 77.90)], highway="primary", name="City Road", **{"hgv:conditional": "no @ (06:00-22:00)"}),
        way(8, [7, 8], [(12.70, 77.90), far], highway="primary", name="Beyond Road"),
    ]
    roadnet.install(roadnet.build_graph(elements(extra), {}))
    rs = restrictions()
    ban = next(r for r in rs if r.kind == "timed_ban")
    ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    day = datetime.datetime(2026, 12, 22, 10, 0, tzinfo=ist)
    night = datetime.datetime(2026, 12, 22, 23, 30, tzinfo=ist)
    assert ban.blocks(truck(), day) and not ban.blocks(truck(), night)
    o, d = roadnet.nearest(*P), roadnet.nearest(*far)
    assert roadnet.plan(o, d, truck(), rs, now=day) is None  # the only way in is banned by day
    assert "City Road" in roadnet.plan(o, d, truck(), rs, now=night).roads


def test_city_truck_hours_are_avoided_when_possible_and_reported_when_not(osm, tmp_path, monkeypatch):
    import json

    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"rules": [{
        "id": "TEST", "name": "Test city: trucks by day", "city": "Testville", "center": list(Q), "radius_km": 60,
        "window": "06:00-22:00", "min_gvw_t": 12, "hw": ["trunk"], "exempt_ref_prefix": [], "exempt_names": [],
        "note": "sample", "verified": False,
    }]}))
    monkeypatch.setenv("LOCAL_RULES", str(rules))
    geo.reset_caches()
    ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    day = datetime.datetime(2026, 12, 22, 10, 0, tzinfo=ist)
    night = datetime.datetime(2026, 12, 22, 23, 30, tzinfo=ist)
    o, d = roadnet.nearest(*P), roadnet.nearest(*H)
    rs = restrictions()
    by_day = roadnet.plan(o, d, truck(3.0, gvw=16), rs, now=day)
    by_night = roadnet.plan(o, d, truck(3.0, gvw=16), rs, now=night)
    light_day = roadnet.plan(o, d, truck(3.0, gvw=8), rs, now=day)  # under the weight the rule applies to
    assert "Detour Road" in by_day.roads and "Detour Road" not in by_night.roads
    assert by_day.zones and by_day.zones[0]["window"] == "06:00-22:00" and not by_day.zones[0]["verified"]
    assert not by_night.zones and not light_day.zones and "Detour Road" not in light_day.roads
