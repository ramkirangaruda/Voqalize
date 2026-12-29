"""Stops near bars and liquor shops, advice followed or ignored, and the owner's alerts.

Most tests replay a GPS trace through the store exactly as a phone would send it: drive the
demo route, stand somewhere for a while with GPS wobble, drive on.
"""

import math
import random

import pytest

from app import geo, roadnet
from app.owner import clean, defaults
from app.pois import PoiIndex, categorize, from_overpass, tile_of
from app.store import Store
from app.watch import TruckWatch, step_stop

T0 = 1_800_000_000.0


# ─── helpers ──────────────────────────────────────────────────────────────────


class Phone:
    """A phone in a truck: one fix every ``hz`` seconds, with noise, on its own clock."""

    def __init__(self, store, truck="T2", seed=1, hz=1.0, noise_m=5.0):
        self.store, self.truck, self.rnd, self.hz, self.noise = store, truck, random.Random(seed), hz, noise_m
        self.t = T0
        self.results = []

    def _send(self, lat, lng, speed, bearing):
        dlat = self.rnd.gauss(0, self.noise) / 110570.0
        dlng = self.rnd.gauss(0, self.noise) / (111320.0 * math.cos(math.radians(lat)))
        f = {"lat": lat + dlat, "lng": lng + dlng, "t": int(self.t * 1000), "acc": 8.0, "speed": speed, "bearing": bearing}
        self.results.append(self.store.ingest_fix(self.truck, f, now=self.t))
        self.t += 1.0 / self.hz

    def drive(self, to_km, speed=15.0):
        lt = self.store.trucks[self.truck]
        route = lt.route
        km = lt.km
        while km < to_km:
            lat, lng = route.position_at(km)
            ahead = route.position_at(min(route.km, km + 0.02))
            brg = roadnet.bearing_deg((lat, lng), ahead) if ahead != (lat, lng) else None
            self._send(lat, lng, speed + self.rnd.gauss(0, 0.3), brg)
            km += speed / self.hz / 1000.0
            if lt.route is not route:  # rerouted: carry on along the new route
                return

    def stand(self, seconds, at=None):
        lt = self.store.trucks[self.truck]
        lat, lng = at or lt.route.position_at(lt.km)
        for _ in range(int(seconds * self.hz)):
            self._send(lat, lng, abs(self.rnd.gauss(0, 0.3)), None)


@pytest.fixture()
def world():
    geo.use_demo()
    store = Store(":memory:", sim_factor=1)
    store.start_trip("T2")
    return store, store.trucks["T2"]


def notices(store, kind=None):
    out = store.watch.owner.notices(0, 200)
    return [n for n in out if kind is None or n["kind"] == kind]


def km_nearest(route, lat, lng):
    return min((geo.haversine_km(route.position_at(k / 100), (lat, lng)), k / 100) for k in range(int(route.km * 100)))[1]


# ─── the stop detector on its own ─────────────────────────────────────────────


def _feed(tw, fixes, radius=50.0, min_dwell=300.0):
    ev = []
    for lat, lng, t, spd in fixes:
        ev += step_stop(tw, lat, lng, t, t, spd, 8.0, radius, min_dwell)
    return ev


def _wobble(lat, lng, t0, seconds, seed=2, sigma=6.0):
    rnd = random.Random(seed)
    return [(lat + rnd.gauss(0, sigma) / 110570, lng + rnd.gauss(0, sigma) / 106000, t0 + i, abs(rnd.gauss(0, 0.3))) for i in range(seconds)]


def _line(lat, lng, t0, seconds, speed=15.0):
    return [(lat + i * speed / 110570, lng, t0 + i, speed) for i in range(seconds)]


def test_a_six_minute_halt_is_one_stop_with_the_right_length():
    tw = TruckWatch()
    fixes = _line(28.70, 77.10, T0 - 60, 60) + _wobble(28.70 + 60 * 15 / 110570, 77.10, T0, 360) + _line(28.70 + 61 * 15 / 110570, 77.10, T0 + 360, 30)
    ev = _feed(tw, fixes)
    assert [k for k, _ in ev] == ["confirm", "end"]
    c = ev[-1][1]
    assert 340 <= c.duration() <= 365, c.duration()


def test_a_red_light_is_not_a_stop():
    tw = TruckWatch()
    ev = _feed(tw, _line(28.70, 77.10, T0 - 60, 60) + _wobble(28.70 + 60 * 15 / 110570, 77.10, T0, 90) + _line(28.701, 77.10, T0 + 90, 30))
    assert ev == []


def test_a_silent_phone_that_reappears_in_the_same_place_was_parked():
    tw = TruckWatch()
    lat, lng = 28.70, 77.10
    fixes = _wobble(lat, lng, T0, 30) + _wobble(lat, lng, T0 + 900, 5, seed=3)  # 15 minutes of no signal
    ev = _feed(tw, fixes)
    assert [k for k, _ in ev] == ["confirm"]
    assert tw.cand.duration() >= 900


def test_crawling_traffic_is_marked_as_a_crawl():
    from app.watch import is_crawl

    tw = TruckWatch()
    fixes = [(28.70 + i * 0.25 / 110570, 77.10, T0 + i, 0.25) for i in range(600)]  # 150 m in 10 minutes
    ev = _feed(tw, fixes)
    assert ev and ev[0][0] == "confirm"
    assert is_crawl(tw.cand, 50.0)


# ─── places ───────────────────────────────────────────────────────────────────


def test_categories_from_openstreetmap_tags_and_names():
    assert categorize({"shop": "alcohol", "name": "Sharma Wines"})[0] == "alcohol"
    assert categorize({"shop": "wine"})[0] == "alcohol"
    assert categorize({"amenity": "bar"})[0] == "alcohol"
    assert categorize({"amenity": "restaurant", "name": "Highway King Bar & Restaurant"})[:2] == ("alcohol", "bar and restaurant")
    assert categorize({"amenity": "restaurant", "name": "Sher-e-Punjab Dhaba"})[:2] == ("food", "dhaba")
    assert categorize({"amenity": "restaurant", "name": "Ramesh Restaurant", "bar": "yes"})[0] == "alcohol"
    assert categorize({"shop": "convenience", "name": "देशी शराब ठेका"})[0] == "alcohol"
    assert categorize({"office": "lawyer", "name": "District Bar Council"}) is None
    assert categorize({"amenity": "fuel", "name": "Indian Oil"})[0] == "fuel"
    assert categorize({"highway": "rest_area"})[0] == "rest"
    assert categorize({"amenity": "parking", "hgv": "designated"})[0] == "rest"
    assert categorize({"shop": "tyres"})[0] == "repair"
    assert categorize({"amenity": "place_of_worship", "name": "Shiv Mandir"}) is None


def test_overpass_answer_becomes_places_and_index_finds_them():
    body = {"elements": [
        {"type": "node", "id": 1, "lat": 12.90, "lon": 77.60, "tags": {"shop": "alcohol", "name": "MSIL Liquor"}},
        {"type": "way", "id": 2, "center": {"lat": 12.9003, "lon": 77.6002}, "tags": {"amenity": "fuel", "brand": "HP"}},
        {"type": "node", "id": 3, "lat": 12.95, "lon": 77.60, "tags": {"amenity": "bench"}},
    ]}
    pois = from_overpass(body)
    assert [(p.id, p.category) for p in pois] == [("n1", "alcohol"), ("w2", "fuel")]
    idx = PoiIndex()
    idx.add(pois, tile=tile_of(12.90, 77.60))
    near = idx.near(12.9001, 77.6001, 100)
    assert [p.id for p, _ in near] == ["n1", "w2"]
    inside = (12.91, 77.605)  # the middle of a square
    idx.add([], tile=tile_of(*inside))
    assert idx.covered(*inside, 10)
    assert not idx.covered(*inside, 2000)  # a wide circle reaches squares we have not fetched


# ─── replayed trips ───────────────────────────────────────────────────────────


def test_stop_next_to_a_liquor_shop_tells_the_owner_once_and_again_when_it_leaves(world):
    store, lt = world
    shop = next(p for p in store.watch.index.near(28.7983, 77.1385, 50))[0]
    assert shop.category == "alcohol"
    k = km_nearest(lt.route, shop.lat, shop.lng)
    ph = Phone(store)
    ph.drive(k)
    ph.stand(8 * 60)
    ph.drive(k + 1.5)
    stops = store.watch.stops_view("T2")
    assert len(stops) == 1
    s = stops[0]
    assert s["alcohol"]["name"] == shop.name and s["alcohol"]["dist_m"] <= 75
    assert s["status"] == "closed" and 7 * 60 <= s["duration_s"] <= 9 * 60
    assert not s["planned"]
    hi = notices(store, "stop_alcohol")
    assert len(hi) == 1 and hi[0]["severity"] == "high"
    assert "not proof" in hi[0]["body"] and shop.name in hi[0]["body"] and "Ramesh" in hi[0]["body"]
    end = notices(store, "stop_alcohol_end")
    assert len(end) == 1 and "8 min" in end[0]["body"]


def test_short_halt_near_a_bar_is_not_reported(world):
    store, lt = world
    k = km_nearest(lt.route, 28.7983, 77.1385)
    ph = Phone(store)
    ph.drive(k)
    ph.stand(3 * 60)  # under the 5-minute rule
    ph.drive(k + 1.0)
    assert store.watch.stops_view("T2") == [] and notices(store) == []


def test_owner_rules_change_what_counts(world):
    store, lt = world
    store.watch.owner.set_rules({"min_stop_min": 2, "notify_alcohol_end": False})
    k = km_nearest(lt.route, 28.7983, 77.1385)
    ph = Phone(store)
    ph.drive(k)
    ph.stand(3 * 60)
    ph.drive(k + 1.0)
    assert len(notices(store, "stop_alcohol")) == 1
    assert notices(store, "stop_alcohol_end") == []
    store.watch.owner.set_rules({"notify_alcohol": False})
    assert store.watch.rules["min_stop_min"] == 2  # earlier changes kept


def test_long_unplanned_stop_at_an_unknown_place(world):
    store, lt = world
    store.watch.owner.set_rules({"long_stop_min": 20})
    ph = Phone(store)
    ph.drive(20.0)
    ph.stand(25 * 60)
    n = notices(store, "stop_long")
    assert len(n) == 1 and n[0]["severity"] == "medium"
    assert "not looked up yet" in n[0]["body"] or "not on the map" in n[0]["body"]
    assert store.watch.stops_view("T2")[0]["category"] == "unknown"


def test_stopping_at_the_destination_is_planned(world):
    store, lt = world
    ph = Phone(store)
    ph.drive(lt.route.km)  # arrives
    assert lt.status == "arrived"
    assert notices(store) == []


def test_a_map_square_that_arrives_later_still_raises_the_alert(world):
    store, lt = world
    k = 25.0
    lat, lng = lt.route.position_at(k)
    tile = tile_of(lat, lng)
    ph = Phone(store)
    ph.drive(k)
    ph.stand(6 * 60)
    assert notices(store, "stop_alcohol") == []
    s = store.watch.stops_view("T2")[0]
    assert not s["places_known"]
    store.watch.fetcher._fetch = lambda t: {"elements": [
        {"type": "node", "id": 99, "lat": lat + 0.0003, "lon": lng, "tags": {"shop": "alcohol", "name": "Roadside Wines"}}]}
    assert store.watch.fetcher.fetch_now(tile)
    n = notices(store, "stop_alcohol")
    assert len(n) == 1 and "Roadside Wines" in n[0]["body"] and "map lookup" in n[0]["body"]
    s = store.watch.stops_view("T2")[0]
    assert s["places_known"] and s["alcohol"]["name"] == "Roadside Wines"
    # and the square is in the database for next time
    assert store.db.execute("SELECT COUNT(*) FROM pois WHERE tile=?", (tile,)).fetchone()[0] == 1


def test_rest_advice_ignored_is_reported(world):
    store, lt = world
    store.watch.owner.set_rules({"rest_after_h": 1.0, "rest_grace_min": 10})
    ph = Phone(store, hz=0.2)  # one fix every 5 s, like a phone saving battery
    ph.drive(68.0)  # about 75 minutes at 54 km/h: an hour, then the 10-minute grace
    advice = [a for a in store.watch.advice_view("T2") if a["kind"] == "rest"]
    assert len(advice) == 1 and advice[0]["status"] == "ignored", advice
    assert any(a.type == "advice" for a in lt.alerts), "the driver was not told"
    n = notices(store, "advice_ignored")
    assert len(n) == 1 and "break" in n[0]["title"]


def test_rest_advice_followed_at_the_suggested_place(world):
    store, lt = world
    store.watch.owner.set_rules({"rest_after_h": 1.0})
    ph = Phone(store, hz=0.2)
    lay_by = next(p for p, _ in store.watch.index.near(28.7976, 77.1009, 30))
    k_lay = km_nearest(lt.route, lay_by.lat, lay_by.lng)
    # Over an hour of driving by going slowly up to the lay-by (11.7 km at 11 km/h: a city crawl)
    ph.drive(k_lay - 1.0, speed=3.0)
    a = store.watch.open_advice("T2", "rest")
    assert a is not None and a.detail["suggest"] and a.detail["suggest"]["id"] == lay_by.id
    ph.drive(k_lay, speed=10.0)
    ph.stand(25 * 60, at=(lay_by.lat, lay_by.lng))
    assert a.status == "followed" and "suggested place" in a.outcome
    assert store.watch.tw("T2").drive_s < 60
    assert notices(store, "advice_ignored") == []
    assert store.watch.stops_view("T2")[0]["planned_reason"] == "rest stop Saathi suggested"


def test_driver_says_sleepy_records_rest_advice(world):
    from app.copilot import CoPilot

    store, lt = world
    ph = Phone(store)
    ph.drive(2.0)
    cp = CoPilot(store, truck_id="T2", lang="en")
    reply = cp.handle("I am feeling very sleepy")
    assert "pull over" in reply.text.lower()
    a = store.watch.open_advice("T2", "rest")
    assert a is not None and a.reason == "driver_tired"
    assert a.detail["suggest"] is not None  # a sample fuel station, lay-by or dhaba ahead
    assert a.detail["suggest"]["category"] != "alcohol"


def test_speeding_ignored_then_followed(world):
    store, lt = world
    ph = Phone(store)
    ph.drive(3.0, speed=26.0)  # 94 km/h on NH44 where trucks may do 80
    sp = [a for a in store.watch.advice_view("T2") if a["kind"] == "speed"]
    assert sp and sp[-1]["status"] == "ignored"
    assert any(a.type == "advice" for a in lt.alerts)
    assert len(notices(store, "advice_ignored")) == 1
    # the next time, the driver slows down within the grace time
    tw = store.watch.tw("T2")
    tw.last_speed_advice = -1e12
    ph.drive(lt.km + 2.0, speed=26.0)  # ignored again: saved, but not pushed twice in half an hour
    assert [a["status"] for a in store.watch.advice_view("T2")][:2] == ["ignored", "ignored"]
    assert len(notices(store, "advice_ignored")) == 1
    tw.last_speed_advice = -1e12
    ph.drive(lt.km + 0.5, speed=26.0)
    ph.drive(lt.km + 0.5, speed=19.0)
    last = store.watch.advice_view("T2")[0]
    assert last["kind"] == "speed" and last["status"] == "followed"


def test_simulated_trucks_do_not_get_speed_advice(world):
    store, lt = world
    store.start_trip("T1")
    for _ in range(200):
        store.tick(1.0)
    assert not [a for a in store.watch.advice_view("T1") if a["kind"] == "speed"]


def test_driving_past_a_restriction_after_a_reroute_is_ignored_advice(world):
    store, lt = world
    ph = Phone(store)
    ph.drive(1.0)
    # A restriction the truck was told to avoid, on a road it then drives anyway.
    r = next(iter(store.restrictions.values()))
    route = lt.route
    lat, lng = route.position_at(3.0)
    r.lat, r.lng = lat, lng
    store.watch.restriction_ahead(lt, r)
    ph.drive(3.5)
    a = next(a for a in store.watch.advice_view("T2") if a["kind"] == "avoid")
    on_route = any(x.id == r.id for x, _ in store.restrictions_on_route("T2", ahead_only=False))
    assert a["status"] == ("expired" if on_route else "ignored")


def test_leaving_the_route_is_recorded_but_not_sent_by_default(world):
    store, lt = world
    ph = Phone(store)
    ph.drive(1.0)
    lat, lng = lt.route.position_at(1.0)
    store.watch.left_route(lt, lat, lng)
    a = store.watch.advice_view("T2")[0]
    assert a["kind"] == "route" and a["status"] == "ignored"
    assert notices(store, "advice_ignored") == []
    store.watch.owner.set_rules({"notify_ignored_route": True})
    store.watch.tw("T2").last_route_left = -1e12
    store.watch.left_route(lt, lat, lng)
    n = notices(store, "advice_ignored")
    assert len(n) == 1 and "good reasons" in n[0]["body"]


def test_paused_simulated_truck_makes_a_stop():
    geo.use_demo()
    store = Store(":memory:", sim_factor=20)
    store.watch.owner.set_rules({"long_stop_min": 10})
    store.start_trip("T2")
    for _ in range(20):
        store.tick(0.5)
    store.pause("T2", True)
    for _ in range(80):  # 40 s real = 800 s simulated
        store.tick(0.5)
    stops = store.watch.stops_view("T2")
    assert len(stops) == 1 and stops[0]["source"] == "sim"
    assert len(notices(store, "stop_long")) == 1


def test_rules_are_clamped_and_kept():
    r = clean({"min_stop_min": 0.1, "alcohol_radius_m": 9999, "notify_alcohol": "no", "nonsense": 4})
    assert r["min_stop_min"] == 1.0 and r["alcohol_radius_m"] == 300.0 and r["notify_alcohol"] is False
    assert "nonsense" not in r
    assert defaults()["rest_after_h"] == 4.5


def test_reset_clears_stops_and_notices(world):
    store, lt = world
    store.watch.owner.notify("T2", "stop_long", "medium", "t", "b")
    store.reset_reports()
    assert notices(store) == [] and store.watch.stops_view() == []


def test_phone_push_sends_plain_headers(monkeypatch, world):
    store, _ = world
    sent = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b""

    def fake_urlopen(req, timeout=0):
        sent.append(req)
        return Resp()

    import app.owner as owner

    monkeypatch.setattr(owner.urllib.request, "urlopen", fake_urlopen)
    desk = store.watch.owner
    desk.push_url = "https://ntfy.example/topic"
    monkeypatch.setenv("OWNER_PUSH_DETAILS", "1")
    desk._push_phone({"severity": "high", "kind": "stop_alcohol", "title": "T2 रुका near a bar", "body": "रमेश stopped"})
    assert sent and sent[0].get_header("Priority") == "high" and sent[0].get_header("Title").isascii()
    assert sent[0].data.decode() == "रमेश stopped"
    # ntfy is a public service: by default the driver and the reason stay on the fleet desk.
    monkeypatch.delenv("OWNER_PUSH_DETAILS")
    desk._push_phone({"severity": "high", "kind": "stop_alcohol", "truck_id": "T2", "title": "T2 रुका near a bar", "body": "रमेश stopped"})
    assert sent[1].get_header("Title") == "Highway Saathi: T2" and "रमेश" not in sent[1].data.decode()


def test_owner_endpoints():
    from fastapi.testclient import TestClient

    from app import main
    from app.owner import OWNER_CHANNEL

    c = TestClient(main.app)
    c.post("/api/reset")
    r = c.get("/api/owner/rules").json()
    assert r["rules"]["min_stop_min"] == 5.0 and r["spec"]["min_stop_min"]["max"] == 60.0
    r = c.put("/api/owner/rules", json={"min_stop_min": 7, "alcohol_radius_m": 1}).json()
    assert r["rules"]["min_stop_min"] == 7.0 and r["rules"]["alcohol_radius_m"] == 20.0
    n = main.store.watch.owner.notify("T2", "stop_alcohol", "high", "T2 stopped near a bar", "body", "P1")
    got = c.get("/api/owner/notices").json()["notices"]
    assert got[0]["seq"] == n["seq"] and got[0]["title"] == "T2 stopped near a bar"
    assert c.get(f"/api/owner/notices?after={n['seq']}").json()["notices"] == []
    # pushed to fleet pages through the same live channel the driver alerts use
    assert [a["seq"] for a in main.live.recent_alerts(OWNER_CHANNEL, 0)][-1] == n["seq"]
    assert c.get("/api/owner/stops").json() == {"stops": []}
    assert c.post("/api/owner/stops/nope/review", json={"verdict": "ok"}).status_code == 404
    assert c.get("/api/owner/summary").json()["trucks"] == {}
    st = c.get("/api/owner/status").json()
    assert "places" in st and st["places"]["online"] is False  # tests run offline
    c.put("/api/owner/rules", json={"min_stop_min": 5, "alcohol_radius_m": 75})
    c.post("/api/reset")


def test_fleet_desk_can_ask_about_stops(world):
    from app.copilot import CoPilot

    store, lt = world
    desk = CoPilot(store, role="manager", lang="en")
    assert "no truck stopped near a bar" in desk.handle("Did any driver stop near a bar?").text
    k = km_nearest(lt.route, 28.7983, 77.1385)
    ph = Phone(store)
    ph.drive(k)
    ph.stand(7 * 60)
    ph.drive(k + 1.0)
    reply = desk.handle("which trucks stopped near a liquor shop?")
    assert reply.intent == "stops" and "1 stop near" in reply.text and "0 pieces" in reply.text and "Ramesh" in reply.text and "not proof" in reply.text
    hi = CoPilot(store, role="manager", lang="hi").handle("कौन शराब की दुकान के पास रुका?")
    assert hi.intent == "stops" and "सबूत" in hi.text
    # an explanation from the owner sticks to the stop
    sid = store.watch.stops_view("T2")[0]["id"]
    store.watch.review(sid, "explained", "unloading at the shop next door")
    assert store.watch.stops_view("T2")[0]["review"] == "explained"
