"""Street-photo signs (Mapillary): reading tiles, finding signs on a route, comparing them with what
we know, confirming and dismissing them, the fetcher's manners, and what Saathi says."""

from __future__ import annotations

import math

import pytest

from app import geo, mvt
from app.copilot import CoPilot
from app.signs import SignCheck, classify
from app.store import Store


# ─── a fake Mapillary ────────────────────────────────────────────────────────


class FakeMapillary:
    """Serves traffic-sign tiles built from a list of signs, and feature/image details."""

    def __init__(self, signs=(), status=200, details=None):
        self.signs = list(signs)  # (id, lat, lng, class)
        self.status = status
        self.details = details or {}
        self.tile_calls: list[str] = []
        self.entity_calls: list[str] = []

    def tile(self, z, x, y):
        self.tile_calls.append(f"{x}/{y}")
        if self.status != 200:
            return self.status, b""
        here = []
        for i, (sid, lat, lng, value) in enumerate(self.signs):
            if mvt.lnglat_to_tile(lng, lat, z) == (x, y):
                here.append((i + 1, lat, lng, {"id": sid, "value": value, "first_seen_at": 1_600_000_000_000, "last_seen_at": 1_700_000_000_000}))
        if not here:
            return 200, b""
        return 200, mvt.encode_points(z, x, y, "traffic_sign", here)

    def entity(self, eid, fields):
        self.entity_calls.append(eid)
        if eid.startswith("img"):
            return 200, {"thumb_1024_url": f"https://example.invalid/{eid}.jpg"}
        d = self.details.get(eid, {})
        return 200, {"id": eid, **d, "images": {"data": [{"id": f"img{eid}"}]}}


def offset(lat, lng, east_km=0.0, north_km=0.0):
    return lat + north_km / 110.57, lng + east_km / (111.32 * math.cos(math.radians(lat)))


def store_with(fake, **kw):
    s = Store()
    sc = SignCheck(s, token="test", fetcher=fake, **kw)
    sc.MIN_GAP_S = 0.0
    sc.SCAN_S = float("inf")  # only the routes a test asks for (the worker would add every truck's)
    s.signs = sc
    return s


def run(sc: SignCheck, limit: int = 500) -> None:
    for _ in range(limit):
        if not sc.step():
            return
    raise AssertionError("worker never went idle")


def on_route(store, tid, km):
    r = store.trucks[tid].route
    return r.position_at(km)


# ─── tiles and classes ───────────────────────────────────────────────────────


def test_tile_round_trip_keeps_positions_and_properties():
    lat, lng = 28.4595, 77.0266
    x, y = mvt.lnglat_to_tile(lng, lat, 14)
    data = mvt.encode_points(14, x, y, "traffic_sign", [(7, lat, lng, {"id": "123", "value": "regulatory--height-limit--g1", "first_seen_at": 1700000000000})])
    feats = mvt.decode(data, 14, x, y)["traffic_sign"]
    assert len(feats) == 1
    (la, ln) = feats[0]["parts"][0][0]
    assert geo.haversine_km((lat, lng), (la, ln)) < 0.002  # within 2 m (tile pixel size at z14 is ~0.6 m)
    assert feats[0]["props"]["value"] == "regulatory--height-limit--g1"
    assert feats[0]["props"]["first_seen_at"] == 1700000000000


@pytest.mark.parametrize(
    "value,kind",
    [
        ("regulatory--height-limit--g1", "low_clearance"),
        ("warning--height-restriction--g2", "low_clearance"),
        ("complementary--height-limit--g2", "low_clearance"),
        ("regulatory--weight-limit--g3", "weight_limit"),
        ("regulatory--weight-limit-with-trucks--g1", "weight_limit"),
        ("regulatory--axle-limit--g1", "axle_limit"),
        ("regulatory--weight-limit-per-axle--g1", "axle_limit"),
        ("regulatory--no-heavy-goods-vehicles--g4", "no_entry"),
        ("regulatory--no-through-trucks--g1", "no_entry"),
        ("regulatory--end-of-no-heavy-goods-vehicles--g1", None),
        ("regulatory--maximum-speed-limit-40--g1", None),
        ("warning--low-ground-clearance--g1", None),
        ("", None),
    ],
)
def test_which_signs_matter_to_a_truck(value, kind):
    assert classify(value) == kind


# ─── finding signs on a route ────────────────────────────────────────────────


def test_signs_on_the_route_are_found_in_driving_order_and_others_are_not():
    s0 = Store()
    a = s0.trucks["T2"].route.position_at(8.0)
    b = s0.trucks["T2"].route.position_at(15.0)
    off = offset(*s0.trucks["T2"].route.position_at(10.0), east_km=0.3, north_km=0.3)
    fake = FakeMapillary([
        ("s2", *b, "regulatory--weight-limit--g1"),
        ("s1", *a, "regulatory--height-limit--g1"),
        ("off", *off, "regulatory--height-limit--g1"),
        ("speed", *a, "regulatory--maximum-speed-limit-40--g1"),
    ])
    s = store_with(fake)
    s.signs.want(s.trucks["T2"].route)
    assert s.signs.route_state(s.trucks["T2"].route) == "checking"
    run(s.signs)
    got = s.signs.unverified_on_route(s.trucks["T2"].route)
    assert [x.id for x, _ in got] == ["s1", "s2"]
    assert abs(got[0][1] - 8.0) < 0.05 and abs(got[1][1] - 15.0) < 0.05
    assert "speed" not in s.signs.signs  # irrelevant classes are not even kept
    assert s.signs.route_state(s.trucks["T2"].route) == "done"
    # Details (photo, facing) are fetched for signs on the route only.
    assert set(fake.entity_calls) == {"s1", "s2"}
    assert s.signs.signs["s1"].image_id == "imgs1"


def test_tiles_are_cached_and_not_fetched_twice():
    fake = FakeMapillary()
    s = store_with(fake)
    rt = s.trucks["T2"].route
    s.signs.want(rt)
    run(s.signs)
    n = len(fake.tile_calls)
    assert n == len(set(fake.tile_calls)) == len(SignCheck.route_tiles(rt))
    # A new check on the same database (a server restart) remembers the tiles.
    again = SignCheck(s, token="test", fetcher=fake)
    again.SCAN_S = float("inf")
    again.want(rt)
    run(again)
    assert len(fake.tile_calls) == n


def test_a_known_restriction_explains_a_sign_and_twins_count_once():
    s0 = Store()
    p = s0.trucks["T2"].route.position_at(12.0)
    twin = s0.trucks["T2"].route.position_at(12.04)
    fake = FakeMapillary([
        ("main", *p, "regulatory--height-limit--g1"),
        ("plate", *twin, "complementary--height-limit--g1"),
    ])
    s = store_with(fake)
    s.signs.want(s.trucks["T2"].route)
    run(s.signs)
    got = s.signs.unverified_on_route(s.trucks["T2"].route)
    assert [x.id for x, _ in got] == ["main"]
    # A driver reports the same underpass 150 m on: the sign is explained, no longer unverified.
    near = s.trucks["T2"].route.position_at(12.15)
    s.add_restriction("low_clearance", 4.5, *near, "underpass", "T3")
    assert s.signs.unverified_on_route(s.trucks["T2"].route) == []
    assert s.signs.explained_count(s.trucks["T2"].route) == 2


def test_a_sign_facing_the_other_carriageway_is_left_out():
    s0 = Store()
    rt = s0.trucks["T2"].route
    p = rt.position_at(9.0)
    b = SignCheck._bearing_at(rt, 9.0)
    fake = FakeMapillary(
        [("ours", *p, "regulatory--height-limit--g1"), ("theirs", *rt.position_at(14.0), "regulatory--height-limit--g1")],
        details={"ours": {"aligned_direction": (b + 180) % 360}, "theirs": {"aligned_direction": SignCheck._bearing_at(rt, 14.0)}},
    )
    s = store_with(fake)
    s.signs.want(s.trucks["T2"].route)
    run(s.signs)
    assert [x.id for x, _ in s.signs.unverified_on_route(s.trucks["T2"].route)] == ["ours"]


# ─── no token, errors, budgets ───────────────────────────────────────────────


def test_without_a_token_nothing_happens_and_pages_say_off(monkeypatch):
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    monkeypatch.delenv("MAPILLARY_ACCESS_TOKEN", raising=False)
    s = Store()
    assert not s.signs.enabled
    assert s.signs.step() is False
    v = s.truck_view("T2")
    assert v["signs_state"] == "off" and v["signs_ahead"] == []
    assert s.snapshot()["signs"] == []
    assert s.signs.status()["why_off"] == "no MAPILLARY_TOKEN set"


def test_sign_check_can_be_switched_off_with_a_token(monkeypatch):
    monkeypatch.setenv("SIGN_CHECK", "0")
    s = Store()
    sc = SignCheck(s, token="x", fetcher=FakeMapillary())
    assert not sc.enabled


def test_rate_limit_answer_pauses_and_keeps_the_tile():
    fake = FakeMapillary(status=429)
    s = store_with(fake)
    s.signs.want(s.trucks["T2"].route)
    queued = len(s.signs._queue)
    assert s.signs.step() is True
    assert s.signs.status()["paused_for_s"] > 0
    assert "429" in s.signs.last_error
    assert len(s.signs._queue) == queued  # the tile goes back in the queue
    assert s.signs.step() is False  # and nothing more is asked while paused
    assert len(fake.tile_calls) == 1
    assert s.signs.route_state(s.trucks["T2"].route) == "paused"


def test_bad_token_pauses_for_an_hour():
    fake = FakeMapillary(status=401)
    s = store_with(fake)
    s.signs.want(s.trucks["T2"].route)
    s.signs.step()
    assert s.signs.status()["paused_for_s"] >= 3500


def test_daily_tile_budget_is_respected():
    fake = FakeMapillary()
    s = store_with(fake)
    s.signs.TILES_PER_DAY = 3
    s.signs.want(s.trucks["T2"].route)
    run(s.signs)
    assert len(fake.tile_calls) == 3
    assert s.signs.last_error == "daily tile budget used"


def test_requests_are_spaced_out():
    import time

    fake = FakeMapillary()
    s = store_with(fake)
    s.signs.MIN_GAP_S = 0.05
    s.signs.want(s.trucks["T2"].route)
    t0 = time.monotonic()
    for _ in range(5):
        s.signs.step()
    assert time.monotonic() - t0 >= 0.05 * 4 - 0.01


# ─── confirm, dismiss ────────────────────────────────────────────────────────


def _one_sign(value="regulatory--height-limit--g1", km=10.0):
    s0 = Store()
    p = s0.trucks["T2"].route.position_at(km)
    s = store_with(FakeMapillary([("sg", *p, value)]))
    s.signs.want(s.trucks["T2"].route)
    run(s.signs)
    return s


def test_confirming_makes_a_normal_restriction_that_routing_respects():
    s = _one_sign()
    out = s.signs.confirm("sg", "T3", 3.2)
    assert out["ok"] and out["created"]
    r = s.restrictions[out["restriction"]["id"]]
    assert r.kind == "low_clearance" and r.value == 3.2 and r.source == "driver"
    assert r.as_dict()["from_sign"] == "sg"
    assert "Mapillary" in r.note
    assert s.signs.signs["sg"].status == "confirmed"
    assert s.signs.unverified_on_route(s.trucks["T2"].route) == []
    # T2 is 3.4 m tall: the confirmed 3.2 m limit now blocks it.
    assert any(x.id == r.id for x, _ in s.blocking_ahead("T2"))
    # Saved: a restart keeps the decision.
    again = SignCheck(s, token="t", fetcher=FakeMapillary())
    assert again.signs["sg"].status == "confirmed" and again.signs["sg"].restriction_id == r.id


def test_confirm_without_value_then_fleet_adds_it():
    s = _one_sign()
    out = s.signs.confirm("sg", "T2", None)
    rid = out["restriction"]["id"]
    assert s.restrictions[rid].value is None
    out = s.signs.confirm("sg", "fleet", 4.0)
    assert out["ok"] and not out["created"]
    assert s.restrictions[rid].value == 4.0


def test_out_of_range_value_is_refused():
    s = _one_sign()
    out = s.signs.confirm("sg", "fleet", 42.0)
    assert not out["ok"] and out["reason"] == "bad_value"
    assert s.signs.signs["sg"].status == "unverified"


def test_dismiss_hides_it_and_reopen_brings_it_back():
    s = _one_sign()
    assert s.signs.dismiss("sg", "fleet", "no such sign")["ok"]
    assert s.signs.unverified_on_route(s.trucks["T2"].route) == []
    assert s.signs.reopen("sg", "fleet")["ok"]
    assert [x.id for x, _ in s.signs.unverified_on_route(s.trucks["T2"].route)] == ["sg"]


def test_no_trucks_sign_confirmed_blocks_everyone():
    s = _one_sign("regulatory--no-heavy-goods-vehicles--g1")
    out = s.signs.confirm("sg", "fleet")
    r = s.restrictions[out["restriction"]["id"]]
    assert r.kind == "no_entry" and r.blocks(geo.TRUCKS["T2"])


def test_demo_reset_undoes_decisions():
    s = _one_sign()
    s.signs.confirm("sg", "T2", 4.0)
    s.reset_reports()
    assert s.signs.signs["sg"].status == "unverified"
    assert [x.id for x, _ in s.signs.unverified_on_route(s.trucks["T2"].route)] == ["sg"]


# ─── alerts and what Saathi says ─────────────────────────────────────────────


def _approach(s, tid="T2", km_before=1.0):
    lt = s.trucks[tid]
    (sg, d), = s.signs.unverified_on_route(lt.route)
    s.start_trip(tid)
    lt.route = s.trucks[tid].route
    lt.km = max(0.0, d - km_before)
    s._alert_approach(lt)
    return [a for a in lt.alerts if a.type == "sign"]


def test_an_unverified_sign_alert_is_raised_once_near_it():
    s = _one_sign()
    alerts = _approach(s)
    assert len(alerts) == 1 and alerts[0].restriction_id == "sg"
    assert "unverified" in alerts[0].text
    s._alert_approach(s.trucks["T2"])
    assert len([a for a in s.trucks["T2"].alerts if a.type == "sign"]) == 1


def test_no_alert_when_far_away():
    s = _one_sign()
    assert _approach(s, km_before=5.0) == []


def test_saathi_says_unverified_and_takes_yes_with_number():
    s = _one_sign()
    (a,) = _approach(s)
    cp = CoPilot(s, "driver", "T2", "en")
    r = cp.handle(f"[sensor] alert {a.seq}")
    assert r.intent == "sign_alert"
    assert "Unverified" in r.text and "street photo" in r.text and "route stays the same" in r.text
    assert "height limit" in r.text
    # "ok" is an acknowledgement, not a confirmation.
    assert cp.handle("ok").intent != "sign_confirm"
    assert s.signs.signs["sg"].status == "unverified"
    r = cp.handle("yes it's there")
    assert r.intent == "sign_ask_value"
    r = cp.handle("4.2 metres")
    assert r.intent == "sign_confirm" and "4.2" in r.text
    assert s.signs.signs["sg"].status == "confirmed"
    rid = s.signs.signs["sg"].restriction_id
    assert s.restrictions[rid].value == 4.2


def test_saathi_hindi_yes_with_number_in_one_line_and_truck_does_not_fit():
    s = _one_sign()
    (a,) = _approach(s)
    cp = CoPilot(s, "driver", "T2", "hi")
    r = cp.handle(f"[sensor] alert {a.seq}")
    assert "अपुष्ट" in r.text
    r = cp.handle("हाँ, तीन मीटर लिखा है")
    assert r.intent == "sign_confirm"
    assert "नहीं निकलेगा" in r.text  # T2 is 3.4 m
    assert s.restrictions[s.signs.signs["sg"].restriction_id].value == 3.0


def test_saathi_no_sign_dismisses():
    s = _one_sign()
    (a,) = _approach(s)
    cp = CoPilot(s, "driver", "T2", "ta")
    cp.handle(f"[sensor] alert {a.seq}")
    r = cp.handle("பலகை இல்லை")
    assert r.intent == "sign_dismiss"
    assert s.signs.signs["sg"].status == "dismissed"


def test_kannada_dont_know_the_number_saves_without_it():
    s = _one_sign("regulatory--weight-limit--g1")
    (a,) = _approach(s)
    cp = CoPilot(s, "driver", "T2", "kn")
    r = cp.handle(f"[sensor] alert {a.seq}")
    assert "ಖಚಿತವಾಗಿಲ್ಲ" in r.text and "ತೂಕ ಮಿತಿ" in r.text
    assert cp.handle("ಹೌದು").intent == "sign_ask_value"
    r = cp.handle("ಗೊತ್ತಿಲ್ಲ")
    assert r.intent == "sign_confirm"
    assert s.restrictions[s.signs.signs["sg"].restriction_id].value is None


def test_whats_ahead_mentions_unverified_sign_and_does_not_say_road_clear():
    s = _one_sign(km=6.0)
    cp = CoPilot(s, "driver", "T2", "en")
    # Remove everything else on T2's route so only the sign is ahead.
    for r in list(s.restrictions.values()):
        r.disputes = r.confirms + 1
    r = cp.handle("what's ahead")
    assert "Unverified" in r.text and "Road looks clear" not in r.text


def test_trip_start_mentions_unverified_signs():
    s = _one_sign()
    r = CoPilot(s, "driver", "T2", "en").handle("start the trip")
    assert r.intent == "start"
    assert "1 unverified sign on this route" in r.text


def test_fleet_desk_hears_the_count():
    s = _one_sign()
    r = CoPilot(s, "manager", lang="en").handle("any unverified signs?")
    # T2 and T3 drive the same road here, so both routes carry the sign.
    assert r.intent == "signs" and "2 unverified signs" in r.text and "1 on T2's route" in r.text


def test_pages_get_sign_pins_and_route_option_counts():
    s = _one_sign()
    snap = s.snapshot()
    assert [p["id"] for p in snap["signs"]] == ["sg"]
    assert snap["signs"][0]["status"] == "unverified" and snap["signs"][0]["photo"].endswith("pKey=imgsg&focus=photo")
    v = s.truck_view("T2")
    assert v["signs_state"] == "done"
    assert [x["id"] for x in v["signs_ahead"]] == ["sg"]
    opts = s.route_options("T2")
    assert opts["options"][0]["unverified"] == 1


def test_photo_link_is_looked_up_and_cached():
    s = _one_sign()
    fake = s.signs.fetcher
    n = len(fake.entity_calls)
    assert s.signs.photo_url("sg") == "https://example.invalid/imgsg.jpg"
    assert s.signs.photo_url("sg") == "https://example.invalid/imgsg.jpg"
    assert len(fake.entity_calls) == n + 1


# ─── the web API ─────────────────────────────────────────────────────────────


def test_api_endpoints(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    s0 = main.store
    p = s0.trucks["T2"].route.position_at(10.0)
    sc = SignCheck(s0, token="t", fetcher=FakeMapillary([("api1", *p, "regulatory--weight-limit--g2")]))
    sc.MIN_GAP_S = 0.0
    monkeypatch.setattr(s0, "signs", sc)
    sc.want(s0.trucks["T2"].route)
    run(sc)
    c = TestClient(main.app)
    st = c.get("/api/state?truck=T2").json()
    assert any(x["id"] == "api1" for x in st["signs"])
    again = c.get(f"/api/state?truck=T2&rv={st['rv']}").json()
    assert again["signs"] is None and again["restrictions"] is None
    lst = c.get("/api/signs").json()
    item = next(x for x in lst["signs"] if x["id"] == "api1")
    assert {"truck": "T2", "km": 10.0, "current": True} in item["on"]
    assert lst["trucks"]["T2"]["count"] >= 1
    assert c.get("/api/signs/status").json()["enabled"] is True
    assert c.post("/api/signs/nope/confirm", json={"by": "fleet"}).status_code == 404
    out = c.post("/api/signs/api1/confirm", json={"by": "fleet", "value": 12}).json()
    assert out["ok"] and out["restriction"]["value"] == 12
    st2 = c.get(f"/api/state?truck=T2&rv={st['rv']}").json()
    assert st2["signs"] is not None  # pins changed, so the page gets them again
    r = c.get("/api/signs/api1/photo", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].endswith("imgapi1.jpg")
    assert c.get("/healthz").json()["sign_check"] == "on"
    s0.reset_reports()


def test_whats_ahead_says_a_nearer_sign_first():
    s = _one_sign(km=3.0)
    lt = s.trucks["T2"]
    # A known report further on.
    far = lt.route.position_at(20.0)
    s.add_restriction("pothole", None, *far, "potholes", "T3")
    r = CoPilot(s, "driver", "T2", "en").handle("what's ahead")
    assert r.text.startswith("Unverified: a street photo shows a height limit sign in 3")


def test_confirmed_sign_says_where_it_came_from_in_the_ahead_list():
    s = _one_sign()
    s.signs.confirm("sg", "T2", 4.5)
    item = next(x for x in s.truck_view("T2")["ahead"] if x["from_sign"])
    assert item["from_sign"] == "sg" and item["value"] == 4.5


def test_free_speech_answer_to_the_sign_question_goes_to_the_sign(monkeypatch):
    """With the language model on, "yes" and a number said any way still reach the sign code."""
    import asyncio

    from app import llm, understand

    queue = [[("answer_yes_no", {"answer": "yes", "confidence": 0.9})], [("give_value", {"value": 4.2, "confidence": 0.9})]]
    seen = []

    async def call_tools(system, user, tools, budget_s=None):
        seen.append(user)
        return queue.pop(0), "fake", 5

    monkeypatch.setattr(llm, "call_tools", call_tools)
    monkeypatch.setattr(llm, "enabled", lambda: True)
    s = _one_sign()
    (a,) = _approach(s)
    cp = CoPilot(s, "driver", "T2", "en")
    cp.handle(f"[sensor] alert {a.seq}")
    r = asyncio.run(understand.respond(cp, "yeah yeah boss the board is standing there", "en"))
    assert r.intent == "sign_ask_value" and "sign seen in a street photo is really there" in seen[0]
    r = asyncio.run(understand.respond(cp, "it says four point two I think", "en"))
    assert r.intent == "sign_confirm" and s.signs.signs["sg"].status == "confirmed"
