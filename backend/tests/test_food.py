"""Food stops along the route: reading OpenStreetMap tags, opening hours, places on a route and
which side they are on, the score, the meal-time pick, alerts, stops and ratings, what Saathi
says in four languages, the pages' API, and the build tool's output."""

from __future__ import annotations

import gzip
import json
import math
from datetime import datetime

import pytest

from app import geo
from app.copilot import CoPilot
from app.food import FoodGuide, Place, classify_osm, open_at, records_from_osm
from app.foodtalk import numbers, parse_rating
from app.store import Store


def offset(lat, lng, east_km=0.0, north_km=0.0):
    return lat + north_km / 110.57, lng + east_km / (111.32 * math.cos(math.radians(lat)))


def side_point(route, km, side="left", off_km=0.05):
    """A point ``off_km`` to the left or right of the route at ``km``."""
    a, b = route.position_at(max(0.0, km - 0.05)), route.position_at(min(route.km, km + 0.05))
    kx = 111.32 * math.cos(math.radians(a[0]))
    dx, dy = (b[1] - a[1]) * kx, (b[0] - a[0]) * 110.57
    n = math.hypot(dx, dy) or 1.0
    lx, ly = -dy / n, dx / n  # left of travel
    if side == "right":
        lx, ly = -lx, -ly
    lat, lng = route.position_at(km)
    return lat + ly * off_km / 110.57, lng + lx * off_km / kx


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def store_with_food(specs, truck="T2", clock=None):
    """A store whose food guide holds places put along ``truck``'s route: (id, km, side, kwargs)."""
    s = Store()
    r = s.trucks[truck].route
    places = []
    for pid, km, side, kw in specs:
        lat, lng = side_point(r, km, side, kw.pop("off_km", 0.05))
        places.append(Place(pid, kw.pop("name", pid), lat, lng, **kw))
    s.food = FoodGuide(s, places=places, clock=clock or Clock())
    return s


# ─── OpenStreetMap tags ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "tags,kind,price,diet",
    [
        ({"amenity": "restaurant", "name": "Sharma Dhaba"}, "dhaba", "cheap", ""),
        ({"amenity": "restaurant", "name": "शर्मा ढाबा"}, "dhaba", "cheap", ""),
        ({"shop": "yes", "name": "Haryana Dhaba"}, "dhaba", "cheap", ""),  # a dhaba mapped as a shop
        ({"amenity": "fast_food", "name": "McDonald's", "brand": "McDonald's"}, "fast_food", "costly", ""),
        ({"amenity": "restaurant", "name": "Haldiram's"}, "restaurant", "costly", ""),
        ({"amenity": "restaurant", "name": "Shree Vaishno Bhojnalaya"}, "restaurant", "cheap", "veg_only"),
        ({"amenity": "restaurant", "name": "Spice Garden", "diet:vegetarian": "only"}, "restaurant", "mid", "veg_only"),
        ({"amenity": "restaurant", "name": "Ali Chicken Corner"}, "restaurant", "mid", "nonveg"),
        ({"amenity": "cafe", "name": "Chai Sutta Bar"}, "tea", "cheap", ""),
        ({"amenity": "restaurant", "name": "Kamat Upahar", "cuisine": "indian;vegetarian"}, "restaurant", "mid", "veg_only"),
        ({"highway": "services"}, "services", "mid", ""),
    ],
)
def test_osm_tags_become_food_places(tags, kind, price, diet):
    rec = classify_osm(tags)
    assert rec["kind"] == kind and rec["price"] == price and rec["diet"] == diet


def test_things_that_are_not_places_to_eat_are_left_out():
    assert classify_osm({"amenity": "restaurant"}) is None  # no name: nowhere to send a driver
    assert classify_osm({"amenity": "fuel", "name": "HP"}) is None
    assert classify_osm({"shop": "clothes", "name": "Raymond"}) is None


def test_truck_parking_tag_and_neighbours_upgrade_parking():
    els = [
        {"type": "node", "id": 1, "lat": 28.80, "lon": 77.10, "tags": {"amenity": "restaurant", "name": "A Dhaba", "hgv": "yes"}},
        {"type": "node", "id": 2, "lat": 28.81, "lon": 77.10, "tags": {"amenity": "restaurant", "name": "B Hotel"}},
        {"type": "node", "id": 3, "lat": 28.8105, "lon": 77.1003, "tags": {"amenity": "fuel", "name": "IOCL"}},
        {"type": "way", "id": 4, "center": {"lat": 28.82, "lon": 77.10}, "tags": {"amenity": "restaurant", "name": "C Restaurant"}},
        {"type": "way", "id": 5, "center": {"lat": 28.8206, "lon": 77.1004}, "tags": {"amenity": "parking", "hgv": "designated"}},
        {"type": "node", "id": 6, "lat": 28.83, "lon": 77.10, "tags": {"amenity": "restaurant", "name": "D Dhaba"}},
        {"type": "node", "id": 7, "lat": 28.84, "lon": 77.10, "tags": {"amenity": "restaurant", "name": "Town Cafe Restaurant"}},
        # The same dhaba mapped as a point and as its building: kept once.
        {"type": "way", "id": 8, "center": {"lat": 28.80004, "lon": 77.10003}, "tags": {"amenity": "restaurant", "name": "A Dhaba"}},
    ]
    rows = {r[1]: r for r in records_from_osm(els)}
    assert rows["A Dhaba"][7] == "mapped" and rows["A Dhaba"][0] == "n1"
    assert rows["B Hotel"][7] == "fuel"
    assert rows["C Restaurant"][7] == "near"
    assert rows["D Dhaba"][7] == "likely"  # a dhaba with nothing mapped: usually room for trucks
    assert rows["Town Cafe Restaurant"][7] == ""
    assert len(rows) == 5


# ─── opening hours ───────────────────────────────────────────────────────────

MON_13 = datetime(2026, 12, 28, 13, 0, tzinfo=geo.IST)  # a Monday
MON_01 = datetime(2026, 12, 28, 1, 0, tzinfo=geo.IST)
SUN_13 = datetime(2027, 1, 3, 13, 0, tzinfo=geo.IST)


@pytest.mark.parametrize(
    "spec,when,want",
    [
        ("24/7", MON_01, True),
        ("Mo-Su 06:00-23:00", MON_13, True),
        ("Mo-Su 06:00-23:00", MON_01, False),
        ("Mo-Sa 09:00-21:00; Su off", SUN_13, False),
        ("Mo-Sa 09:00-21:00; Su off", MON_13, True),
        ("11:00-15:00,19:00-23:30", MON_13, True),
        ("18:00-02:00", MON_01, True),  # Sunday night's opening runs past midnight
        ("Sa-Su 12:00-16:00", MON_13, False),
        ("Mo-Fr 12:00-16:00; PH off", MON_13, True),
        ("", MON_13, None),
        ("sunrise-sunset", MON_13, None),  # not understood: unknown, not a guess
    ],
)
def test_opening_hours(spec, when, want):
    assert open_at(spec, when) is want


# ─── places on a route ───────────────────────────────────────────────────────


def test_places_on_the_route_in_driving_order_with_their_side():
    s = store_with_food([
        ("far", 30.0, "left", {"name": "Far Dhaba", "kind": "dhaba", "off_km": 3.0}),
        ("b", 25.0, "right", {"name": "B Dhaba", "kind": "dhaba"}),
        ("a", 8.0, "left", {"name": "A Dhaba", "kind": "dhaba"}),
    ])
    stops = s.food.stops_on_route(s.trucks["T2"].route)
    assert [x.place.id for x in stops] == ["a", "b"]
    assert abs(stops[0].km - 8.0) < 0.1 and stops[0].side == "left" and stops[1].side == "right"
    assert stops[0].off_km < 0.07


def test_stops_are_cached_per_route_and_redone_when_a_place_is_added():
    s = store_with_food([("a", 8.0, "left", {"kind": "dhaba"})])
    r = s.trucks["T2"].route
    first = s.food.stops_on_route(r)
    assert s.food.stops_on_route(r) is first
    lat, lng = side_point(r, 12.0)
    s.food.add_place("T2", lat, lng, "New Dhaba")
    assert len(s.food.stops_on_route(r)) == 2


# ─── the score ───────────────────────────────────────────────────────────────


def _view(s, pid, diet="any", at="13:00"):
    plan = s.food.plan(s.trucks["T2"].route, 0.0, "T2", at=at, diet=diet, limit=40)
    return next(v for v in plan["stops"] if v["id"] == pid)


def test_a_cheap_dhaba_with_truck_parking_beats_a_city_chain():
    s = store_with_food([
        ("dhaba", 10.0, "left", {"kind": "dhaba", "price": "cheap", "parking": "near"}),
        ("chain", 11.0, "left", {"kind": "fast_food", "price": "costly", "brand": "KFC"}),
    ])
    d, c = _view(s, "dhaba"), _view(s, "chain")
    assert d["good"] and not c["good"] and d["score"] - c["score"] > 30
    assert "truck parking next door" in d["why"] and "chain, costs more" in c["why"]


def test_drivers_words_change_the_score():
    s = store_with_food([("x", 10.0, "left", {"kind": "restaurant", "price": "mid"})])
    before = _view(s, "x")["score"]
    for tid, stars in (("T1", 5), ("T3", 5), ("T4", 4)):
        assert s.food.rate("x", tid, stars, 90, parking=True)["ok"]
    after = _view(s, "x")
    assert after["score"] > before + 25
    assert after["price_inr"] == 90 and after["stars"] == 4.7 and after["parking"] == "drivers_yes"
    # Drivers saying there is no room for a truck pulls it down hard.
    for tid in ("T1", "T2", "T3", "T4"):
        s.food.rate("x", tid, parking=False)
    assert _view(s, "x")["parking"] == "drivers_no"


def test_one_rating_cannot_make_a_place():
    s = store_with_food([("x", 10.0, "left", {"kind": "dhaba"}), ("y", 12.0, "left", {"kind": "dhaba"})])
    s.food.rate("x", "T1", 5)
    s.food.rate("y", "T1", 1)
    x, y = _view(s, "x"), _view(s, "y")
    assert 0 < x["score"] - _view(store_with_food([("x", 10.0, "left", {"kind": "dhaba"})]), "x")["score"] < 15
    assert y["score"] > 30  # one bad night is not the end of a dhaba


def test_veg_preference_and_closed_at_arrival():
    s = store_with_food([
        ("veg", 10.0, "left", {"kind": "restaurant", "diet": "veg_only", "price": "cheap"}),
        ("meat", 10.5, "left", {"kind": "restaurant", "diet": "nonveg", "price": "cheap"}),
        ("shut", 11.0, "left", {"kind": "dhaba", "hours": "Mo-Su 18:00-23:00"}),
    ])
    assert _view(s, "veg", "veg")["score"] - _view(s, "meat", "veg")["score"] >= 30
    assert _view(s, "meat", "nonveg")["score"] > _view(s, "veg", "nonveg")["score"]
    shut = _view(s, "shut", at="13:00")
    assert shut["open"] is False and "closed then" in shut["why"] and not shut["good"]
    assert _view(s, "shut", at="18:30")["open"] is True


def test_far_off_the_road_and_across_a_divided_road_cost_points():
    s = store_with_food([
        ("near", 10.0, "left", {"kind": "dhaba", "off_km": 0.03}),
        ("off", 10.0, "left", {"kind": "dhaba", "off_km": 0.28}),
    ])
    assert _view(s, "near")["score"] > _view(s, "off")["score"]
    st = s.food.stops_on_route(s.trucks["T2"].route)[0]
    st.across = True
    sc, why, _ = s.food.score(st)
    assert "across the divided road (U-turn)" in why


# ─── the meal pick ───────────────────────────────────────────────────────────


def test_lunch_pick_is_the_best_place_reached_in_the_lunch_window():
    s = store_with_food([
        ("early", 3.0, "left", {"kind": "dhaba", "parking": "near"}),
        ("lunch", 30.0, "left", {"kind": "dhaba", "parking": "near"}),
        ("meh", 32.0, "left", {"kind": "restaurant"}),
    ])
    r = s.trucks["T2"].route
    # 12:10: the lunch window opens at 12:30 (or 20 minutes before); km 3 is reached at ~12:14.
    meal = s.food.plan(r, 0.0, "T2", at="12:10")["meal"]
    assert meal["meal"] == "lunch" and meal["id"] == "lunch"
    assert s.food.plan(r, 0.0, "T2", at="16:30")["meal"] is None  # no meal on a short afternoon trip


def test_tea_break_on_a_long_trip_with_no_meal(monkeypatch):
    s = store_with_food([("tea", 50.0, "left", {"kind": "tea", "name": "Chai Point", "price": "cheap", "parking": "fuel"})])
    r = s.trucks["T2"].route
    monkeypatch.setattr(FoodGuide, "hours_to", staticmethod(lambda route, a, b: (b - a) / 15.0))  # a slow 15 km/h trip: ~4.7 h
    meal = s.food.plan(r, 0.0, "T2", at="15:00")["meal"]
    assert meal["meal"] == "break" and meal["id"] == "tea"


def test_route_choices_carry_the_food_summary(monkeypatch):
    monkeypatch.setenv("FOOD_CLOCK", "12:15")
    s = store_with_food([("lunch", 25.0, "left", {"kind": "dhaba", "name": "Punjabi Dhaba", "parking": "near"})])
    opts = s.route_options("T2")["options"]
    f = opts[0]["food"]
    assert f["good"] >= 1 and f["meal"]["name"] == "Punjabi Dhaba" and f["meal"]["meal"] == "lunch"
    assert s.truck_view("T2")["food_next"]["id"] == "lunch"


# ─── alerts and speech ───────────────────────────────────────────────────────


def test_meal_suggestion_alert_once_then_a_reminder_when_close(monkeypatch):
    monkeypatch.setenv("FOOD_CLOCK", "12:15")
    s = store_with_food([("lunch", 40.0, "left", {"kind": "dhaba", "name": "Punjabi Dhaba", "parking": "near"})])
    s.start_trip("T2")
    lt = s.trucks["T2"]
    lt.km = 3.0
    s._alert_approach(lt)
    assert not [a for a in lt.alerts if a.type.startswith("food")]  # 37 km and 40-odd minutes away: not yet
    lt.km = 12.0
    s.food._picks.clear()
    s._alert_approach(lt)
    food = [a for a in lt.alerts if a.type.startswith("food")]
    assert [a.type for a in food] == ["food"] and food[0].restriction_id == "lunch"
    s._alert_approach(lt)
    assert len([a for a in lt.alerts if a.type.startswith("food")]) == 1
    cp = CoPilot(s, "driver", "T2", "en")
    r = cp.handle(f"[sensor] alert {food[0].seq}")
    assert r.intent == "food_alert"
    assert r.text.startswith("Lunch stop in 28 km") and "Punjabi Dhaba, on your left" in r.text and "Truck parking" in r.text
    lt.km = 38.8
    s.food.clock.t += 30  # the pick is cached for 20 s
    s._alert_approach(lt)
    near = [a for a in lt.alerts if a.type == "food_near"]
    assert len(near) == 1
    assert cp.handle(f"[sensor] alert {near[0].seq}").text == "Punjabi Dhaba in 1.2 km, on your left."


def test_where_to_eat_in_hindi_and_trip_start_mentions_lunch(monkeypatch):
    monkeypatch.setenv("FOOD_CLOCK", "12:15")
    s = store_with_food([
        ("lunch", 25.0, "right", {"kind": "dhaba", "name": "Punjabi Dhaba", "parking": "near"}),
        ("other", 10.0, "left", {"kind": "dhaba", "name": "Sharma Dhaba", "parking": "fuel"}),
    ])
    cp = CoPilot(s, "driver", "T2", "hi")
    r = cp.handle("भाई आगे अच्छा ढाबा कहाँ है")
    assert r.intent == "food_stops"
    assert r.text.startswith("दोपहर के खाने के लिए पच्चीस किलोमीटर पर") and "दाईं ओर" in r.text and "Sharma Dhaba" in r.text
    assert any(type(a).__name__ == "ShowFood" for a in r.actions)
    r = cp.handle("सफ़र शुरू करो")
    assert r.intent == "start" and "दोपहर के खाने के लिए" in r.text


@pytest.mark.parametrize("lang,line", [("en", "where can I eat"), ("ta", "எங்கே சாப்பிடலாம்"), ("kn", "ಊಟ ಎಲ್ಲಿ ಸಿಗುತ್ತದೆ"), ("hi", "khana kahan milega")])
def test_where_to_eat_in_every_language(monkeypatch, lang, line):
    monkeypatch.setenv("FOOD_CLOCK", "12:15")
    s = store_with_food([("lunch", 25.0, "left", {"kind": "dhaba", "name": "Punjabi Dhaba", "parking": "near"})])
    r = CoPilot(s, "driver", "T2", lang).handle(line)
    assert r.intent == "food_stops" and "Punjabi Dhaba" in r.text


def test_dhaba_distance_question_is_about_the_dhaba_not_the_trip(monkeypatch):
    monkeypatch.setenv("FOOD_CLOCK", "16:30")  # no meal now: the best stop ahead
    s = store_with_food([("x", 20.0, "left", {"kind": "dhaba", "name": "Sharma Dhaba", "parking": "near"})])
    r = CoPilot(s, "driver", "T2", "hi").handle("dhaba kitna door hai")
    assert r.intent == "food_stops" and "Sharma Dhaba" in r.text and r.text.startswith("चाय के लिए")


def test_no_food_data_says_so_and_how_to_add():
    s = Store()
    r = CoPilot(s, "driver", "T2", "en").handle("where can I eat?")
    assert r.intent == "food_none" and "good dhaba here" in r.text


def test_veg_driver_gets_the_pure_veg_place(monkeypatch):
    monkeypatch.setenv("FOOD_CLOCK", "12:15")
    s = store_with_food([
        ("meat", 22.0, "left", {"kind": "dhaba", "name": "Chicken Dhaba", "diet": "nonveg", "parking": "near"}),
        ("veg", 24.0, "left", {"kind": "dhaba", "name": "Vaishno Dhaba", "diet": "veg_only", "parking": "fuel"}),
    ])
    cp = CoPilot(s, "driver", "T2", "hi")
    assert "Chicken Dhaba" in cp.handle("dhaba kahan hai").text.split("।")[0]
    r = cp.handle("main shakahari hoon")
    assert r.intent == "food_pref" and s.food.pref("T2") == "veg"
    assert "Vaishno Dhaba" in cp.handle("dhaba kahan hai").text.split("।")[0]
    # A one-off question about veg does not change the preference.
    s.food.set_pref("T2", "any")
    assert "Vaishno Dhaba" in cp.handle("veg dhaba kahan hai").text.split("।")[0]
    assert s.food.pref("T2") == "any"


# ─── stops, ratings, new places ──────────────────────────────────────────────


def test_a_real_stop_is_logged_and_the_driver_is_asked_then_the_rating_is_saved_on_yes():
    clock = Clock()
    s = store_with_food([("x", 0.3, "left", {"kind": "dhaba", "name": "Sharma Dhaba", "off_km": 0.03})], clock=clock)
    s.start_trip("T2")
    lt = s.trucks["T2"]
    lt.km = 0.3
    s.pause("T2", True)
    s.tick(0.1)
    clock.t += 40  # 40 real seconds at 20x is 13 simulated minutes
    s.tick(0.1)
    assert not [a for a in lt.alerts if a.type == "food_rate"]
    s.pause("T2", False)
    s.tick(0.1)
    (ask,) = [a for a in lt.alerts if a.type == "food_rate"]
    v = s.food.visits("T2")[0]
    assert v["name"] == "Sharma Dhaba" and v["minutes"] == pytest.approx(13.3, abs=0.2) and not v["rated"]
    cp = CoPilot(s, "driver", "T2", "hi")
    r = cp.handle(f"[sensor] alert {ask.seq}")
    assert r.intent == "food_ask_rating" and r.text.startswith("Sharma Dhaba का खाना कैसा था?")
    r = cp.handle("चार स्टार, थाली अस्सी रुपये, पार्किंग भी है")
    assert r.intent == "food_confirm" and "पाँच में से चार" in r.text and "अस्सी रुपये" in r.text
    assert not s.food.ratings  # nothing saved before the yes
    r = cp.handle("हाँ")
    assert r.intent == "food_saved"
    rt = s.food.ratings["x"]
    assert rt.stars == [4] and rt.prices == [80] and rt.parking_yes == 1
    assert s.food.visits("T2")[0]["rated"]


def test_a_short_stop_is_not_a_meal():
    clock = Clock()
    s = store_with_food([("x", 0.3, "left", {"kind": "dhaba", "off_km": 0.03})], clock=clock)
    s.start_trip("T2")
    s.trucks["T2"].km = 0.3
    s.pause("T2", True)
    s.tick(0.1)
    clock.t += 10  # 3 simulated minutes: a red light, a quick word
    s.pause("T2", False)
    s.tick(0.1)
    assert not s.food.visits("T2")


def test_skip_and_no():
    s = store_with_food([("x", 0.3, "left", {"kind": "dhaba", "name": "Sharma Dhaba"})])
    cp = CoPilot(s, "driver", "T2", "en")
    cp.foodtalk.ask_rating("x")
    assert cp.handle("later").intent == "food_skip"
    cp.foodtalk.ask_rating("x")
    assert cp.handle("4 stars").intent == "food_confirm"
    assert cp.handle("no").intent == "food_cancel" and not s.food.ratings


def test_driver_adds_a_dhaba_the_map_does_not_have():
    s = store_with_food([])
    cp = CoPilot(s, "driver", "T2", "hi")
    r = cp.handle("यहाँ अच्छा ढाबा है, थाली सत्तर रुपये")
    assert r.intent == "food_confirm"
    assert cp.handle("हाँ").intent == "food_saved"
    (p,) = [p for p in s.food.places.values() if p.source == "driver"]
    assert s.food.ratings[p.id].prices == [70] and s.food.ratings[p.id].stars == [4]
    lat, lng = s.trucks["T2"].position()
    assert geo.haversine_km((lat, lng), (p.lat, p.lng)) < 0.01


def test_rate_the_place_here_without_being_asked():
    s = store_with_food([("x", 0.0, "left", {"kind": "dhaba", "name": "Sharma Dhaba", "off_km": 0.03})])
    cp = CoPilot(s, "driver", "T2", "en")
    r = cp.handle("the food here was good, 90 rupees")
    assert r.intent == "food_confirm" and r.text.startswith("Sharma Dhaba: 4 out of 5, meal 90 rupees")


def test_ratings_are_idempotent_checked_and_survive_a_restart(tmp_path, monkeypatch):
    if not __import__("os").environ.get("TEST_DATABASE_URL"):
        monkeypatch.setenv("COPILOT_DB", str(tmp_path / "f.db"))
    s = store_with_food([("x", 10.0, "left", {"kind": "dhaba"})])
    assert s.food.rate("x", "T1", 4, 100, client_ref="abc")["ok"]
    assert s.food.rate("x", "T1", 4, 100, client_ref="abc").get("duplicate")
    assert s.food.rate("x", "T1", 9)["reason"] == "bad_stars"
    assert s.food.rate("x", "T1", price_inr=5)["reason"] == "bad_price"
    assert s.food.rate("nope", "T1", 4)["reason"] == "unknown_place"
    assert s.food.ratings["x"].n == 1
    s.food.set_pref("T1", "veg")
    again = FoodGuide(s, places=list(s.food.places.values()))
    assert again.ratings["x"].stars == [4] and again.pref("T1") == "veg"


def test_demo_reset_clears_drivers_food_words():
    s = store_with_food([("x", 10.0, "left", {"kind": "dhaba"})])
    s.food.rate("x", "T1", 4)
    lat, lng = side_point(s.trucks["T2"].route, 20.0)
    s.food.add_place("T1", lat, lng, "Mine")
    s.reset_reports()
    assert not s.food.ratings and all(p.source == "osm" for p in s.food.places.values())


@pytest.mark.parametrize(
    "line,asked,want",
    [
        ("4 star, 80 rupees", False, {"stars": 4, "price": 80}),
        ("char star thali assi rupaye", False, {"stars": 4, "price": 80}),
        ("पाँच में से चार, खाना ₹120", False, {"stars": 4, "price": 120}),
        ("ek sau bees rupaye", False, {"price": 120}),
        ("bahut badhiya tha", False, {"stars": 5}),
        ("bekar tha, parking nahi", False, {"stars": 2, "parking": False}),
        ("3", True, {"stars": 3}),
        ("3 90", True, {"stars": 3, "price": 90}),
        ("நாலு ஸ்டார், நூறு ரூபாய்", False, {"stars": 4, "price": 100}),
        ("ಚೆನ್ನಾಗಿತ್ತು, ಎಂಬತ್ತು ರೂಪಾಯಿ", False, {"stars": 4, "price": 80}),
        ("4/5", False, {"stars": 4}),
        ("4000 rupees", False, {"price": None}),  # misheard
    ],
)
def test_parse_rating(line, asked, want):
    got = parse_rating(line, asked=asked)
    for k, v in want.items():
        assert got[k] == v, (line, got)


def test_numbers_with_hundreds():
    assert [v for v, _ in numbers("dedh sau rupaye")] == [150.0]
    assert [v for v, _ in numbers("sau rupaye")] == [100.0]


# ─── free speech (language model) ────────────────────────────────────────────


def test_model_rate_food_tool_reads_back_and_needs_a_yes(monkeypatch):
    import asyncio

    from app import llm, understand

    queue = [[("rate_food", {"stars": 5, "price_inr": 110, "parking": True, "confidence": 0.9})], [("answer_yes_no", {"answer": "yes", "confidence": 0.9})]]
    seen = []

    async def call_tools(system, user, tools, budget_s=None):
        seen.append((user, [t["function"]["name"] for t in tools]))
        return queue.pop(0), "fake", 5

    monkeypatch.setattr(llm, "call_tools", call_tools)
    monkeypatch.setattr(llm, "enabled", lambda: True)
    s = store_with_food([("x", 0.3, "left", {"kind": "dhaba", "name": "Sharma Dhaba"})])
    cp = CoPilot(s, "driver", "T2", "en")
    cp.foodtalk.ask_rating("x")
    r = asyncio.run(understand.respond(cp, "boss full paisa vasool, hundred ten only, lorry parking also there", "en"))
    assert r.intent == "food_confirm" and "rate_food" in seen[0][1] and "how the food was at Sharma Dhaba" in seen[0][0]
    r = asyncio.run(understand.respond(cp, "yes yes save it for others", "en"))
    assert r.intent == "food_saved" and s.food.ratings["x"].prices == [110]


# ─── fleet desk and pages ────────────────────────────────────────────────────


def test_fleet_desk_hears_where_drivers_ate(monkeypatch):
    clock = Clock()
    s = store_with_food([("x", 0.3, "left", {"kind": "dhaba", "name": "Sharma Dhaba", "off_km": 0.03})], clock=clock)
    s.start_trip("T2")
    s.trucks["T2"].km = 0.3
    s.pause("T2", True)
    s.tick(0.1)
    clock.t += 60
    s.pause("T2", False)
    s.tick(0.1)
    r = CoPilot(s, "manager", "T2", "en").handle("where did the drivers eat?")
    assert r.intent == "food_summary" and r.text.startswith("Last food stop: T2 at Sharma Dhaba, 20 minutes.")


def test_api(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setenv("FOOD_CLOCK", "12:15")
    s0 = main.store
    r = s0.trucks["T2"].route
    lat, lng = side_point(r, 25.0)
    monkeypatch.setattr(s0, "food", FoodGuide(s0, places=[Place("api1", "API Dhaba", lat, lng, "dhaba", parking="near")]))
    c = TestClient(main.app)
    d = c.get("/api/trucks/T2/food").json()
    assert d["meal"]["id"] == "api1" and d["stops"][0]["name"] == "API Dhaba" and d["status"]["places"] == 1
    assert c.get("/api/trucks/T2/food?at=16:30").json()["meal"] is None
    f = c.get("/api/food").json()
    assert f["trucks"]["T2"]["meal"]["id"] == "api1"
    assert c.post("/api/food/api1/rate", json={"truck_id": "T2", "stars": 5, "price_inr": 90, "parking": True}).json()["ok"]
    assert c.post("/api/food/api1/rate", json={"truck_id": "T2"}).status_code == 422
    assert c.post("/api/food/nope/rate", json={"truck_id": "T2", "stars": 3}).status_code == 404
    assert c.post("/api/food/api1/rate", json={"truck_id": "T2", "stars": 7}).status_code == 422
    assert c.get("/api/food").json()["rated"][0]["stars"] == 5
    out = c.post("/api/food/places", json={"truck_id": "T2", "name": "Tap Dhaba", "stars": 4}).json()
    assert out["created"] and out["place"]["stars"] == 4
    assert c.post("/api/trucks/T2/food/pref", json={"diet": "veg"}).json()["diet"] == "veg"
    assert c.post("/api/trucks/T2/food/pref", json={"diet": "fish"}).status_code == 422
    assert c.get("/api/trucks/T2/routes").json()["options"][0]["food"]["meal"]["id"] == "api1"
    assert c.get("/healthz").json()["food_places"] == 2
    s0.reset_reports()


def test_the_data_file_loads(tmp_path):
    rows = records_from_osm([
        {"type": "node", "id": 11, "lat": 28.8, "lon": 77.1, "tags": {"amenity": "restaurant", "name": "File Dhaba", "name:hi": "फ़ाइल ढाबा", "opening_hours": "24/7"}},
    ])
    p = tmp_path / "food.json.gz"
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump({"meta": {"fetched": "2026-12-28", "regions": ["ncr"]}, "places": rows}, f)
    s = Store()
    g = FoodGuide(s, path=str(p))
    pl = g.places["osm:n11"]
    assert g.file_state == "loaded" and pl.kind == "dhaba" and pl.names["hi"] == "फ़ाइल ढाबा" and pl.hours == "24/7"
    assert g.status()["fetched"] == "2026-12-28"
    assert FoodGuide(s, path=str(tmp_path / "missing.json.gz")).file_state == "missing"
