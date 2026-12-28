"""Fuel: the trip estimate, gauge and refuel checks, full-to-full, photos, and the API."""

import asyncio
import base64
import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import elevation, fuel, fuelread, llm
from app.fuel import Profile, compare, estimate_route, learned, sample_gauge_jpeg
from app.geo import TRUCKS
from app.store import Store


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv("FUEL_ELEVATION", "0")  # no tile downloads in tests
    monkeypatch.setenv("FUEL_SAMPLES", "0")


def _store() -> Store:
    return Store(":memory:", sim_factor=400)


def _drive(store: Store, tid: str) -> None:
    store.start_trip(tid)
    for _ in range(20000):
        store.tick(0.5)
        if store.trucks[tid].status == "arrived":
            return
        if store.trucks[tid].status == "held":
            raise AssertionError("truck held by a restriction in the test network")
    raise AssertionError("trip did not finish")


def _jpeg_b64(frac: float, odo: float | None = None) -> str:
    return base64.b64encode(sample_gauge_jpeg(frac, odo)).decode()


def _photo_b64(seed: int) -> str:
    """A photo-like random image (each seed looks different)."""
    import random

    rnd = random.Random(seed)
    im = Image.new("RGB", (320, 240))
    px = im.load()
    blocks = [[(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(16)] for _ in range(12)]
    for y in range(240):
        for x in range(320):
            px[x, y] = blocks[y // 20][x // 20]
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85)
    return base64.b64encode(b.getvalue()).decode()


# ── the estimate ──────────────────────────────────────────────────────────


def test_estimate_scales_with_load_climb_and_road_type():
    store = _store()
    lt = store.trucks["T2"]
    t, prof = TRUCKS["T2"], Profile(160, 5.5, 5.2)
    full = estimate_route(lt.route, t, prof, "full", 90.0, 5.5)
    empty = estimate_route(lt.route, t, prof, "empty", 90.0, 5.5)
    # About 70 % of the loaded fuel when empty (road part only).
    assert 0.68 < empty["parts"]["road"] / full["parts"]["road"] < 0.72
    # At least the rated mileage's worth on open road, a little more for slow stretches.
    assert full["litres"] >= lt.route.km / 5.2 * 0.99
    assert full["low"] < full["litres"] < full["high"]
    assert full["fuel_inr"] == round(full["litres"] * 90)
    climb = estimate_route(lt.route, t, prof, "full", 90.0, 5.5, climb=(500.0, 0.0))
    # Lifting 16 t by 500 m: m g h / (35.8 MJ/l x 0.36) = about 6.1 l.
    assert climb["parts"]["climb"] == pytest.approx(16000 * 9.81 * 500 / (35.8e6 * 0.36), rel=0.01)
    down = estimate_route(lt.route, t, prof, "full", 90.0, 5.5, climb=(0.0, 3000.0))
    assert down["parts"]["descent_credit"] <= 0.15 * down["parts"]["road"] + 1e-6
    half_way = estimate_route(lt.route, t, prof, "full", 90.0, 5.5, from_km=lt.route.km / 2)
    assert half_way["km"] == pytest.approx(lt.route.km / 2, abs=0.2)
    assert any("rated 5.2 km/l" in w for w in full["why"])


def test_tolls_by_axle_class():
    assert fuel.axle_class(TRUCKS["T2"]) == "2"
    assert fuel.axle_class(TRUCKS["T1"]) == "multi"
    store = _store()
    lt = store.trucks["T1"]
    lt.route.toll_km = 40.0
    e = store.fuel.estimate("T1")
    assert e["toll_inr"] == round(40.0 * fuel.TOLL_INR_PER_KM["multi"] * e["km"] / lt.route.km)
    assert e["cost_inr"] == e["fuel_inr"] + e["toll_inr"]


def test_compare_verdicts():
    assert compare(100, 104, 12, 5)["verdict"] == "ok"
    assert compare(100, 111, 12, 5)["verdict"] == "watch"
    assert compare(100, 140, 12, 5)["verdict"] == "flag"
    # Small absolute numbers never flag: under 10 litres over.
    assert compare(20, 29, 1, 1)["verdict"] != "flag"
    assert compare(100, 60, 12, 5)["lower_than_expected"]


def test_learned_mileage_needs_three_fills_and_is_clamped():
    assert learned([1.1, 1.1])["factor"] == 1.0
    assert learned([1.05, 1.1, 1.08])["factor"] == pytest.approx(1.08)
    assert learned([1.6, 1.7, 1.5])["factor"] == 1.20
    assert learned([0.5, 0.6, 0.7])["factor"] == 0.85


def test_owner_settings_change_the_estimate():
    store = _store()
    base = store.fuel.estimate("T2")
    store.fuel.update_settings({"price_inr_l": 95.5, "trucks": {"T2": {"rated_kmpl": 4.0, "tank_l": 200}}})
    e = store.fuel.estimate("T2")
    assert e["price_inr_l"] == 95.5 and e["price_source"] == "owner"
    assert e["litres"] > base["litres"] * 1.25
    assert store.fuel.profile("T2").tank_l == 200
    with pytest.raises(ValueError):
        store.fuel.update_settings({"price_inr_l": 5})
    with pytest.raises(ValueError):
        store.fuel.update_settings({"trucks": {"T2": {"kerb_t": 99}}})


# ── elevation ─────────────────────────────────────────────────────────────


def test_climb_ignores_noise_and_counts_real_hills():
    import random

    rnd = random.Random(1)
    flat = [(i * 0.2, 250 + rnd.uniform(-3, 3)) for i in range(500)]
    up, down = elevation.climb_descent(flat)
    assert up < 15 and down < 15
    ghat = [(i * 0.2, 300 + min(i, 250) * 2.4) for i in range(400)]  # 600 m up over 50 km, then level
    up, down = elevation.climb_descent(ghat)
    assert 560 < up < 610 and down < 5


def test_terrarium_tiles_decode_and_sample(tmp_path, monkeypatch):
    # A tile where height = 100 m + 1 m per pixel to the right.
    im = Image.new("RGB", (256, 256))
    px = im.load()
    for y in range(256):
        for x in range(256):
            h = 100 + x + 32768
            px[x, y] = (int(h // 256), int(h % 256), 0)
    b = io.BytesIO()
    im.save(b, "PNG")
    grid = elevation._decode(b.getvalue())
    assert elevation._sample(grid, 10.5, 40.0) == pytest.approx(110.5, abs=0.01)
    pts = [(28.5, 77.0), (28.5, 77.05)]
    samples = elevation.resample(pts, [0.0, 4.9])
    assert samples[0][0] == 0 and samples[-1][0] == pytest.approx(4.9) and len(samples) == 25


def test_route_climb_is_used_once_known(monkeypatch):
    store = _store()
    route = store.trucks["T2"].route

    async def fake_profile(points, cum, budget_s=8.0):
        return [(k, 200 + k * 10) for k, _, _ in elevation.resample(points, cum)]

    monkeypatch.setattr(elevation, "profile", fake_profile)
    flat = store.fuel.estimate("T2")
    assert flat["climb_known"] is False
    assert asyncio.run(store.fuel.fill_climb(route))
    e = store.fuel.estimate("T2")
    assert e["climb_known"] and e["climb_m"] > 500 and e["litres"] > flat["litres"]


# ── photos ────────────────────────────────────────────────────────────────


def test_exif_camera_time_is_read_from_the_file_head():
    im = Image.new("RGB", (64, 48), (90, 90, 90))
    exif = Image.Exif()
    exif[0x8769] = {0x9003: "2026:12:27 21:30:00"}
    b = io.BytesIO()
    im.save(b, "JPEG", exif=exif)
    t = fuelread.exif_time(b.getvalue()[:4096])
    assert t == pytest.approx(time.mktime(time.strptime("2026-12-27 16:00:00", "%Y-%m-%d %H:%M:%S")) - time.timezone, abs=1)
    plain = io.BytesIO()
    im.save(plain, "JPEG")
    assert fuelread.exif_time(plain.getvalue()) is None
    assert fuelread.exif_time(b"not a jpeg") is None


def test_dhash_spots_a_resent_photo_but_not_a_new_one():
    a = Image.open(io.BytesIO(base64.b64decode(_photo_b64(1))))
    small = io.BytesIO()
    a.resize((200, 150)).save(small, "JPEG", quality=40)
    other = Image.open(io.BytesIO(base64.b64decode(_photo_b64(2))))
    assert fuelread.hamming(fuelread.dhash(a), fuelread.dhash(Image.open(small))) <= fuelread.SAME_PHOTO_BITS
    assert fuelread.hamming(fuelread.dhash(a), fuelread.dhash(other)) > 40


def test_model_readings_are_sanitised():
    g = fuelread.clean_gauge({"found": True, "fraction": 1.7, "eighths": 5, "confidence": "0.8", "odometer_km": -3})
    assert g["fraction"] == 0.625 and g["confidence"] == 0.8 and g["odometer_km"] is None
    assert fuelread.clean_gauge({"fraction": None})["found"] is False
    r = fuelread.clean_receipt({"found": True, "litres": "120.5", "rate_inr_l": 9000, "vehicle_no": "DL1LAB2290"})
    assert r["litres"] == 120.5 and r["rate_inr_l"] is None
    assert fuelread.plate_key("DL 1L AB 2290") == fuelread.plate_key(r["vehicle_no"])
    assert llm.json_object('```json\n{"fraction": 0.5}\n```') == {"fraction": 0.5}
    assert llm.json_object("no json here") is None


def test_without_a_model_the_photo_is_kept_and_the_driver_sets_the_level(monkeypatch):
    monkeypatch.setattr(llm, "PROVIDERS", [])
    store = _store()
    out = asyncio.run(store.fuel.add_photos("T2", "gauge", [{"data": _jpeg_b64(0.5)}]))
    assert out["reading"]["by"] == "none" and len(out["photos"]) == 1
    log = store.fuel.add_gauge("T2", 0.5, "spot", out["photos"])
    assert log["level_l"] == 80.0 and log["read_by"] == "none"
    assert store.fuel.photo(out["photos"][0])[:2] == b"\xff\xd8"
    with pytest.raises(ValueError):  # a photo goes on one entry only
        store.fuel.add_gauge("T2", 0.5, "spot", out["photos"])


def test_driver_changing_a_confident_reading_is_noted(monkeypatch):
    async def fake_read(prompt, images, budget_s=None):
        return {"found": True, "fraction": 0.25, "confidence": 0.9, "odometer_km": 96500}, "gemini:test", 900

    monkeypatch.setattr(llm, "vision_enabled", lambda: True)
    monkeypatch.setattr(llm, "read_images", fake_read)
    store = _store()
    out = asyncio.run(store.fuel.add_photos("T2", "gauge", [{"data": _photo_b64(5)}]))
    assert out["reading"]["fraction"] == 0.25 and out["reading"]["by"] == "gemini:test"
    log = store.fuel.add_gauge("T2", 0.75, "spot", out["photos"])
    assert log["odometer_km"] == 96500 and log["read_frac"] == 0.25
    assert any(f["code"] == "changed_reading" for f in log["flags"])
    assert any(a["code"] == "gauge_check" for a in store.fuel.alerts())


def test_the_same_photo_sent_twice_is_flagged(monkeypatch):
    monkeypatch.setattr(llm, "PROVIDERS", [])
    store = _store()
    p = _photo_b64(7)
    first = asyncio.run(store.fuel.add_photos("T2", "gauge", [{"data": p}]))
    store.fuel.add_gauge("T2", 0.5, "spot", first["photos"], now=time.time() - 86400)
    again = asyncio.run(store.fuel.add_photos("T2", "gauge", [{"data": p}]))
    assert any(n["code"] == "same_photo" for n in again["notes"])
    store.fuel.add_gauge("T2", 0.5, "spot", again["photos"])
    a = [x for x in store.fuel.alerts() if x["code"] == "gauge_check"][0]
    assert a["severity"] == "flag" and first["photos"][0] in a["detail"]["photos"]


# ── trips ─────────────────────────────────────────────────────────────────


def test_a_normal_trip_adds_up():
    store = _store()
    store.fuel.add_gauge("T2", 0.75, "before", load="full", now=time.time() - 120)
    _drive(store, "T2")
    rows = store.db.execute("SELECT * FROM fuel_trips WHERE truck_id='T2'").fetchall()
    assert len(rows) == 1 and rows[0]["verdict"] == "open"  # waiting for the photo at the end
    assert store.fuel.truck_status("T2")["need"] == "after"
    store.fuel.add_gauge("T2", 0.625, "after", now=time.time() + 300)  # 20 l used for ~70 km
    row = store.db.execute("SELECT * FROM fuel_trips WHERE truck_id='T2'").fetchone()
    assert row["method"] == "gauge" and row["verdict"] == "ok" and row["actual_l"] == 20.0
    assert not [a for a in store.fuel.alerts() if a["code"] == "trip_excess"]


def test_a_trip_that_burns_far_too_much_alerts_the_owner():
    store = _store()
    store.fuel.add_gauge("T2", 0.875, "before", now=time.time() - 120)
    _drive(store, "T2")
    store.fuel.add_gauge("T2", 0.5, "after", now=time.time() + 300)  # 60 l for ~70 km: about 4x
    alerts = [a for a in store.fuel.alerts() if a["code"] == "trip_excess"]
    assert len(alerts) == 1 and alerts[0]["severity"] == "flag"
    d = alerts[0]["detail"]
    assert d["actual_l"] == 60.0 and d["expected_l"] < 20 and "±" in d["explain"]
    assert any(e["kind"] == "fuel_alert" for e in store.recent_events(10))
    # The owner can mark it explained, and reopen it.
    done = store.fuel.decide(alerts[0]["id"], "explained", "AC on, idling at loading")
    assert done["status"] == "explained" and done["note"].startswith("AC")


def test_a_trip_without_a_fuel_photo_cannot_be_judged():
    store = _store()
    _drive(store, "T2")
    row = store.db.execute("SELECT verdict, detail FROM fuel_trips WHERE truck_id='T2'").fetchone()
    assert row["verdict"] == "unknown" and "no fuel photo before the trip" in row["detail"]


def test_fuel_lost_while_parked():
    store = _store()
    now = time.time()
    store.fuel.add_gauge("T1", 0.75, "after", odometer_km=1000, now=now - 8 * 3600)
    store.fuel.add_gauge("T1", 0.5, "spot", odometer_km=1000, now=now)
    a = [x for x in store.fuel.alerts() if x["code"] == "parked_drop"]
    assert a and a[0]["severity"] == "flag" and "siphoning" in a[0]["detail"]["explain"]
    # One eighth is within reading error: no alert.
    store.fuel.add_gauge("T3", 0.75, "after", now=now - 8 * 3600)
    store.fuel.add_gauge("T3", 0.625, "spot", now=now)
    assert not [x for x in store.fuel.alerts() if x["code"] == "parked_drop" and x["truck_id"] == "T3"]


# ── refuels ───────────────────────────────────────────────────────────────


def test_a_bill_for_more_than_the_tank_could_take():
    store = _store()
    now = time.time()
    store.fuel.add_gauge("T2", 0.5, "spot", now=now - 600)  # 80 l in a 160 l tank
    log = store.fuel.add_refuel("T2", 118.0, amount_inr=118 * 90, full_tank=True, now=now)
    codes = {f["code"] for f in log["flags"]}
    assert "over_capacity" in codes and "price" not in codes and "no_receipt" in codes
    store.fuel.add_gauge("T3", 0.5, "spot", now=now - 600)  # 110 l in a 220 l tank
    assert "over_capacity" not in {f["code"] for f in store.fuel.add_refuel("T3", 105.0, price_inr_l=90.0, now=now)["flags"]}


def test_bill_price_and_arithmetic_are_checked():
    store = _store()
    log = store.fuel.add_refuel("T2", 50.0, amount_inr=5600.0, price_inr_l=100.0)
    codes = {f["code"]: f for f in log["flags"]}
    assert codes["bill_math"]["severity"] == "flag"
    assert codes["price"]["severity"] == "flag"  # 11 % over the owner's ₹90
    mild = store.fuel.add_refuel("T2", 50.0, price_inr_l=95.0)
    assert {f["code"]: f.get("severity") for f in mild["flags"]}["price"] == "watch"


def test_bill_photo_that_disagrees_with_what_was_typed(monkeypatch):
    async def fake_read(prompt, images, budget_s=None):
        assert "pump bill" in prompt
        return {"found": True, "fuel": "diesel", "litres": 92.0, "rate_inr_l": 90.0, "amount_inr": 8280.0,
                "vehicle_no": "HR55AK4821", "confidence": 0.9}, "gemini:test", 1100

    monkeypatch.setattr(llm, "vision_enabled", lambda: True)
    monkeypatch.setattr(llm, "read_images", fake_read)
    store = _store()
    out = asyncio.run(store.fuel.add_photos("T2", "receipt", [{"data": _photo_b64(9)}]))
    assert out["reading"]["litres"] == 92.0
    log = store.fuel.add_refuel("T2", 120.0, price_inr_l=90.0, photos=out["photos"])
    codes = {f["code"] for f in log["flags"]}
    assert {"receipt_litres", "receipt_vehicle"} <= codes


def test_full_tank_to_full_tank_and_learning():
    store = _store()
    tid = "T2"
    now = time.time()
    # Baseline fill, a trip, then fill to full again with about what the trip should take.
    store.fuel.add_refuel(tid, 40.0, price_inr_l=90.0, full_tank=True, now=now - 3600)
    assert store.fuel.fill_to_fill(store.db.execute("SELECT id FROM fuel_logs").fetchone()["id"]) == {"baseline": True}
    _drive(store, tid)
    expected = store.db.execute("SELECT estimate FROM fuel_trips WHERE truck_id=?", (tid,)).fetchone()["estimate"]
    import json

    exp_l = json.loads(expected)["litres"]
    store.fuel.add_refuel(tid, round(exp_l * 1.04, 1), price_inr_l=90.0, full_tank=True)
    time.sleep(0.01)
    row = store.db.execute("SELECT * FROM fuel_trips WHERE method='fill_to_fill'").fetchone()
    assert row["verdict"] == "ok", row["detail"]
    # Bought twice what it should: flagged.
    _drive(store, tid)
    store.fuel.add_refuel(tid, round(exp_l * 2.2, 1), price_inr_l=90.0, full_tank=True)
    assert [a for a in store.fuel.alerts() if a["code"] == "fill_excess" and a["severity"] == "flag"]


def test_learning_from_fills_moves_the_estimate():
    store = _store()
    base = store.fuel.estimate("T2")["litres"]
    import json

    for i in range(3):
        store.db.execute(
            "INSERT INTO fuel_trips (trip_id, truck_id, started, method, verdict, detail) VALUES (?,?,?,?,?,?)",
            (f"fill-x{i}", "T2", time.time() - 1000 + i, "fill_to_fill", "ok", json.dumps({"actual_l": 110.0, "model_l": 100.0})),
        )
    store.db.commit()
    e = store.fuel.estimate("T2")
    assert e["calibration"] == pytest.approx(1.10) and e["litres"] == pytest.approx(base * 1.10, rel=0.01)
    assert any("learned from 3 full-tank fills" in w for w in e["why"])


# ── samples, reset and the API ────────────────────────────────────────────


def test_samples_are_labelled_and_survive_a_reset(monkeypatch):
    monkeypatch.setenv("FUEL_SAMPLES", "1")
    store = _store()
    codes = {a["code"] for a in store.fuel.alerts()}
    assert {"parked_drop", "refuel_check"} <= codes
    assert all(a["sample"] for a in store.fuel.alerts())
    store.fuel.add_gauge("T3", 0.5, "spot")
    store.reset_reports()
    assert store.db.execute("SELECT COUNT(*) FROM fuel_logs WHERE sample=0").fetchone()[0] == 0
    assert store.db.execute("SELECT COUNT(*) FROM fuel_logs WHERE sample=1").fetchone()[0] > 0
    assert store.recent_events(50) == [] or all(e["kind"] != "fuel_alert" for e in store.recent_events(50))


def test_api_end_to_end(monkeypatch):
    from app import main

    monkeypatch.setattr(llm, "PROVIDERS", [])
    c = TestClient(main.app)
    c.post("/api/reset")
    st = c.get("/api/fuel/trucks/T2").json()
    assert st["estimate"]["litres"] > 0 and st["tank_l"] > 0
    assert c.get("/api/fuel/trucks/T2/options").json()["options"]
    r = c.post("/api/fuel/photos", json={"truck": "T2", "purpose": "gauge", "images": [{"data": _photo_b64(11)}]})
    assert r.status_code == 200, r.text
    pid = r.json()["photos"][0]
    g = c.post("/api/fuel/gauge", json={"truck": "T2", "level_frac": 0.5, "stage": "before", "photos": [pid], "load": "half"})
    assert g.status_code == 200 and g.json()["level_label"] == "1/2"
    assert c.get("/api/fuel/trucks/T2").json()["load"] == "half"
    assert c.get(f"/api/fuel/photos/{pid}").headers["content-type"] == "image/jpeg"
    assert c.post("/api/fuel/refuel", json={"truck": "T2", "litres": 0}).status_code == 400
    assert c.post("/api/fuel/photos", json={"truck": "T2", "images": [{"data": "bm90IGFuIGltYWdl"}]}).status_code == 400
    f = c.get("/api/fuel/fleet").json()
    assert set(f["trucks"]) >= {"T1", "T2"} and "price" in f["settings"]
    assert c.post("/api/fuel/settings", json={"price_inr_l": 92.4}).json()["price"]["inr_l"] == 92.4
    assert c.get("/healthz").json()["fuel_photo_reader"] == "off"
    c.post("/api/reset")
