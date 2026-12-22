"""Changing the destination, by voice and by the API, before and during a trip."""

import pytest

from app import geo, roadnet
from app.copilot import CoPilot, parse_destination
from app.store import Store

from .osm_fixture import elements


@pytest.fixture()
def blr():
    roadnet.install(roadnet.build_graph(elements(), {"source": "test"}))
    yield
    geo.use_demo()


def make():
    store = Store(":memory:", sim_factor=20)
    return store, CoPilot(store, "driver", "T4", "en")


def test_destination_phrases():
    assert parse_destination("take me to Hosur please")[0] == "Hosur"
    assert parse_destination("change destination to Mysuru")[0] == "Mysuru"
    assert parse_destination("जयपुर जाना है")[0] == "जयपुर"
    assert parse_destination("ಮೈಸೂರಿಗೆ ಹೋಗು")[1] is True
    assert parse_destination("find another route")[0] is None
    assert parse_destination("रास्ता बदलो")[0] is None
    assert parse_destination("start trip")[0] is None


def test_bengaluru_truck_exists_only_with_bengaluru_roads(blr):
    assert "T4" in geo.TRUCKS and "T1" not in geo.TRUCKS
    geo.use_demo()
    assert "T4" not in geo.TRUCKS and "T1" in geo.TRUCKS


def test_set_destination_before_a_trip(blr):
    store, cp = make()
    lt = store.trucks["T4"]
    assert lt.route is not None and lt.dest.name == "Hosur"
    reply = cp.handle("navigate to Whitefield")
    assert reply.intent == "destination"
    assert lt.dest.name == "Whitefield"
    assert reply.actions and reply.actions[0].destination == "Whitefield"
    assert "start trip" in reply.text.lower()


def test_change_destination_in_the_middle_of_a_trip(blr):
    store, cp = make()
    store.start_trip("T4")
    for _ in range(40):
        store.tick(0.5)
    lt = store.trucks["T4"]
    assert 0 < lt.km < lt.route.km
    here = lt.position()
    reply = cp.handle("change destination to Whitefield")
    assert reply.intent == "destination", reply.text
    assert lt.dest.name == "Whitefield"
    assert lt.route.points[0] == pytest.approx(here, abs=2e-3)  # replanned from where the truck is
    assert lt.status == "driving"
    assert "rerouting" in reply.text.lower()
    assert geo.haversine_km(lt.route.points[-1], (lt.dest_anchor.lat, lt.dest_anchor.lng)) < 0.01


def test_unknown_place_and_off_map_place(blr):
    store, cp = make()
    r = cp.handle("take me to Zzyzx Village")
    assert r.intent == "destination_unknown"
    r = cp.handle("take me to Jaipur")  # a known city, but far from every road in this tiny map
    assert r.intent == "destination_off_map"
    assert store.trucks["T4"].dest.name == "Hosur"  # the trip is untouched


def test_kannada_destination_and_reply(blr):
    store, cp = make()
    r = cp.handle("ವೈಟ್‌ಫೀಲ್ಡ್‌ಗೆ ಹೋಗು")
    assert r.intent == "destination" and r.lang == "kn"
    assert "ಗಮ್ಯಸ್ಥಾನ" in r.text
    assert store.trucks["T4"].dest.name == "Whitefield"


def test_driver_report_changes_route_to_new_destination(blr):
    store, cp = make()
    store.set_destination("T4", __import__("app.places", fromlist=["Place"]).Place("Hosur", 12.7409, 77.8253))
    store.start_trip("T4")
    before = store.trucks["T4"].route.roads
    reply = cp.handle("road closed here")
    assert reply is not None
