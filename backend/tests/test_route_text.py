"""What the driver reads and hears about a route: a short list of main roads, and each
hazard once, however many times the map records it."""

from app import geo
from app.geo import Restriction
from app.store import Store


def test_road_key_merges_names_of_one_road():
    assert geo.road_key("Mahatma Gandhi Marg") == geo.road_key("Mahatma Gandhi Road")
    assert geo.road_key("NH48 Delhi-Gurugram Expressway", "NH48") == geo.road_key("NH48 Mahipalpur Flyover", "NH 48")
    assert geo.road_key("Outer Ring Road") != geo.road_key("Inner Ring Road")


def test_main_roads_is_short_distinct_and_in_driving_order():
    store = Store(":memory:")
    route = store.trucks["T2"].route
    main = route.main_roads()
    assert 1 <= len(main) <= 3
    assert len({geo.road_key(r) for r in main}) == len(main)
    order = route.roads
    assert all(r in order for r in main)
    assert route.as_dict()["main_roads"] == main
    assert len(route.main_roads(2)) <= 2


def _twins(store: Store, truck_id: str, value: float, gap_km: float = 0.05) -> list[Restriction]:
    """Two map items for one bridge, a few metres apart on the truck's route."""
    route = store.trucks[truck_id].route
    out = []
    for i, k in enumerate((route.km / 2, route.km / 2 + gap_km)):
        lat, lng = route.position_at(k)
        r = Restriction(f"O-twin{i}", "low_clearance", value, lat, lng, route.edge_at(k)[0], "twin", "osm", created_at=1.0)
        store.restrictions[r.id] = r
        out.append(r)
    return out


def test_one_bridge_mapped_twice_is_listed_once():
    store = Store(":memory:")
    a, b = _twins(store, "T2", 5.0)
    full = [r.id for r, _ in store.restrictions_on_route("T2")]
    assert a.id in full and b.id in full  # routing still sees both
    ahead = [x["id"] for x in store.truck_view("T2")["ahead"]]
    assert (a.id in ahead) != (b.id in ahead)


def test_a_driver_report_wins_over_the_map_item_it_duplicates():
    store = Store(":memory:")
    a, b = _twins(store, "T2", 5.0)
    b.source = "driver"
    kept = [r.id for r, _ in store.restrictions_on_route("T2", distinct=True)]
    assert b.id in kept and a.id not in kept


def test_different_limits_are_not_twins():
    store = Store(":memory:")
    a, b = _twins(store, "T2", 5.0)
    b.value = 4.5
    kept = [r.id for r, _ in store.restrictions_on_route("T2", distinct=True)]
    assert a.id in kept and b.id in kept


def test_twins_raise_one_alert_on_a_whole_trip():
    store = Store(":memory:", sim_factor=200)
    a, b = _twins(store, "T2", 5.0)  # T2 is 3.4 m: an "approach" heads-up, not a block
    store.start_trip("T2")
    for _ in range(6000):
        store.tick(0.5)
        if store.trucks["T2"].status == "arrived":
            break
    alerts = [x for x in store.trucks["T2"].alerts if x.restriction_id in (a.id, b.id)]
    assert len(alerts) == 1, alerts


def test_twins_that_block_count_as_one_warning():
    store = Store(":memory:", sim_factor=200)
    _twins(store, "T2", 3.0)  # lower than T2: blocks it
    lt = store.trucks["T2"]
    lt.status, lt.km = "driving", 0.0
    store.tick(0.1)
    assert lt.warnings == 1
    assert sum(1 for x in lt.alerts if x.type == "blocked") == 1


def test_next_road_skips_unnamed_links():
    store = Store(":memory:")
    nav = store.truck_view("T2")
    if nav["then"]:
        assert nav["then"]["road"] not in geo.Route.GENERIC
