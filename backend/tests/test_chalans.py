"""Chalans: reading the e-challan SMS, who was driving, the likely reason and the doubts, the
driver shifts, photos, the sample chalans and the HTTP endpoints."""

from __future__ import annotations

import base64
import json
import time
from datetime import datetime

import pytest

from app import chalans as ch
from app import geo
from app.geo import IST, Restriction
from app.store import Store

HOUR = 3600.0


@pytest.fixture()
def store():
    geo.use_demo()
    s = Store(":memory:", sim_factor=1)
    # Start from an empty log: the sample chalans have their own test.
    for c in s.chalans.list()["chalans"]:
        s.chalans.delete(c["id"])
    return s


def drive(store, truck="T2", t0=None, speed_ms=15.0, seconds=600, start_km=2.0, status="on_route"):
    """Breadcrumbs as a phone trip leaves them: one every 3 s along the truck's route.
    Returns (trip id, t0, the points)."""
    lt = store.trucks[truck]
    t0 = t0 or time.time() - 2 * HOUR
    trip = f"live-test{truck}"
    store.db.execute("INSERT INTO trips VALUES (?,?,?,?,?,?,?,?)",
                     (trip, truck, t0 - 60, t0 + seconds + 60, 10.0, 0, json.dumps(lt.route.roads), "done"))
    rows, pts = [], []
    for i in range(0, seconds, 3):
        km = start_km + speed_ms * i / 1000.0
        lat, lng = lt.route.position_at(km)
        rows.append((truck, trip, t0 + i, lat, lng, 8.0, speed_ms, None, km, status))
        pts.append((t0 + i, lat, lng))
    store.db.insert_many("gps_points", store._CRUMB_COLS, rows)
    return trip, t0, pts


# ─── reading the SMS ─────────────────────────────────────────────────────────


def test_reads_a_typical_echallan_sms():
    p = ch.parse_sms("Challan No. DL123456789012 has been issued against vehicle no. DL1LAB2290 for violation of "
                     "Over Speeding on 12/12/2026 at 14:32 at Mukarba Chowk. Fine amount Rs. 2,000. "
                     "Pay at https://echallan.parivahan.gov.in")
    assert p["truck_id"] == "T2" and p["plate"] == "DL 1L AB 2290"
    assert p["chalan_no"] == "DL123456789012"
    assert p["amount"] == 2000
    assert p["offence"] == "over_speed" and p["offence_text"] == "Over Speeding"
    assert p["place"] == "Mukarba Chowk"
    assert p["ts"] == datetime(2026, 12, 12, 14, 32, tzinfo=IST).timestamp()
    assert p["warnings"] == []


def test_other_wordings_and_hindi():
    p = ch.parse_sms("e-challan of Rs 500 for NO ENTRY issued to HR-55-AK-4821 dated 03-01-2027 09:15 PM.")
    assert p["truck_id"] == "T1" and p["offence"] == "no_entry" and p["amount"] == 500
    assert datetime.fromtimestamp(p["ts"], IST).hour == 21
    p = ch.parse_sms("वाहन TN09BX7712 का चालान ₹1,000 ओवरलोड 5 Jan 2027 10:05")
    assert p["truck_id"] == "T3" and p["offence"] == "overload" and p["amount"] == 1000
    assert datetime.fromtimestamp(p["ts"], IST).strftime("%d %m %H:%M") == "05 01 10:05"


def test_flags_a_payment_link_that_is_not_a_government_site():
    p = ch.parse_sms("Your vehicle DL1LAB2290 has a pending challan of Rs 500. Pay now: http://echallanparivahan.in/pay")
    assert any("echallanparivahan.in" in w and "not a government site" in w for w in p["warnings"])
    assert not ch.parse_sms("Pay on https://echallan.parivahan.gov.in/index/accused-challan DL1LAB2290")["warnings"]


def test_flags_a_vehicle_that_is_not_in_the_fleet():
    p = ch.parse_sms("challan no KA9876543210 for Using mobile phone while driving, vehicle KA01AB1234, amount ₹1,500")
    assert p["truck_id"] is None and p["plate"] == "KA01AB1234" and p["offence"] == "phone"
    assert any("not one of your trucks" in w for w in p["warnings"])


def test_classify_prefers_the_longest_phrase():
    assert ch.classify("No parking zone") == "parking"
    assert ch.classify("NO ENTRY time 08-22") == "no_entry"
    assert ch.classify("seat belt not worn") == "seatbelt"
    assert ch.classify("something else") == ""


def test_speed_limits_for_goods_vehicles():
    E = geo.Edge
    assert ch.limit_for(E("x", "a", "b", "Mumbai Pune Expressway", 60, hw="motorway"))[0] == 80
    assert ch.limit_for(E("x", "a", "b", "NH48", 60, hw="trunk", oneway=1, ref="NH48"))[0] == 80
    assert ch.limit_for(E("x", "a", "b", "MG Road", 30, hw="secondary"))[0] == 60
    assert ch.limit_for(E("x", "a", "b", "NH44", 50))[0] == 80  # demo roads carry no class
    assert ch.limit_for(E("x", "a", "b", "Old Rohtak Road", 40, hw="primary", lanes=2))[0] == 60


# ─── who was driving ─────────────────────────────────────────────────────────


def test_assigned_driver_then_recorded_shifts(store):
    now = time.time()
    assert store.chalans.driver_at("T2", now) == {"name": "Ramesh Yadav", "source": "assigned", "since": None, "until": None}
    store.chalans.set_driver("T2", "Suresh Kumar", now - 10 * HOUR)
    store.chalans.set_driver("T2", "Ramesh Yadav", now - 2 * HOUR)
    assert store.chalans.driver_at("T2", now - 5 * HOUR)["name"] == "Suresh Kumar"
    assert store.chalans.driver_at("T2", now - 1 * HOUR)["name"] == "Ramesh Yadav"
    assert store.chalans.driver_at("T2", now - 20 * HOUR)["source"] == "assigned"
    # A shift recorded late, between two others, ends where the next one starts.
    store.chalans.set_driver("T2", "Ajay", now - 6 * HOUR)
    assert store.chalans.driver_at("T2", now - 5 * HOUR)["name"] == "Ajay"
    assert store.chalans.driver_at("T2", now - 8 * HOUR)["name"] == "Suresh Kumar"
    assert store.chalans.driver_at("T2", now - 1 * HOUR)["name"] == "Ramesh Yadav"
    with pytest.raises(ValueError):
        store.chalans.set_driver("T2", "  ")
    with pytest.raises(KeyError):
        store.chalans.set_driver("T9", "X")


def test_chalan_names_the_relief_driver_not_the_assigned_one(store):
    _, t0, _ = drive(store)
    store.chalans.set_driver("T2", "Suresh Kumar", t0 - HOUR)
    c = store.chalans.add({"truck_id": "T2", "ts": t0 + 300, "offence": "red_light", "amount": 1000})
    assert c["driver"] == "Suresh Kumar" and c["driver_source"] == "shift"
    assert c["analysis"]["summary"].startswith("Suresh Kumar (recorded shift) was driving T2")


# ─── why ─────────────────────────────────────────────────────────────────────


def test_speeding_backed_by_gps(store):
    _, t0, _ = drive(store, speed_ms=25.0)  # 90 km/h
    c = store.chalans.add({"truck_id": "T2", "ts": t0 + 300, "offence": "over_speed", "amount": 2000})
    a = c["analysis"]
    assert a["at"]["from"] == "gps" and a["at"]["speed_kmh"] == 90
    assert a["reason"]["code"] == "over_speed" and a["reason"]["supported"] is True
    assert any(f["code"] == "over_speed" and f["strength"] == "strong" for f in a["findings"])
    assert "90 km/h" in a["summary"]


def test_speeding_chalan_the_gps_does_not_back(store):
    _, t0, _ = drive(store, speed_ms=11.0)  # 40 km/h
    a = store.chalans.add({"truck_id": "T2", "ts": t0 + 300, "offence": "over_speed"})["analysis"]
    assert a["reason"]["supported"] is False
    assert any(f["strength"] == "against" and "40 km/h" in f["text"] for f in a["findings"])


def test_no_offence_given_the_data_suggests_one(store):
    _, t0, _ = drive(store, speed_ms=27.0)
    a = store.chalans.add({"truck_id": "T2", "ts": t0 + 300})["analysis"]
    assert a["reason"]["code"] == "over_speed" and a["reason"]["source"] == "data"
    assert a["reason"]["text"].startswith("Probably over-speeding")


def test_ignored_warning_at_the_same_spot(store):
    _, t0, pts = drive(store, speed_ms=15.0)
    lat, lng = pts[100][1], pts[100][2]
    r, _ = store.add_restriction("no_entry", None, lat, lng, "No trucks (test)", "T1")
    store.db.execute("INSERT INTO events (ts, truck_id, kind, detail) VALUES (?,?,?,?)",
                     (t0 + 60, "T2", "restriction_alert", json.dumps({"restriction": r.id, "km_ahead": 2.4})))
    a = store.chalans.add({"truck_id": "T2", "ts": pts[100][0], "offence": "no_entry", "amount": 500})["analysis"]
    assert a["reason"]["supported"] is True
    assert "after a warning from Saathi" in a["reason"]["text"]
    warned = [f for f in a["findings"] if f["code"] == "ignored_warning"]
    assert warned and warned[0]["strength"] == "strong" and "same spot" in warned[0]["text"]
    assert any(rr["kind"] == "no_entry" and rr["applies"] for rr in a["rules"])
    s = store.chalans.list()["by_driver"][0]
    assert s["driver"] == "Ramesh Yadav" and s["after_warning"] == 1 and s["amount"] == 500


def test_truck_ban_hours_in_force(store):
    t0 = datetime.now(IST).replace(hour=10, minute=0, second=0, microsecond=0).timestamp()
    if t0 > time.time() - HOUR:
        t0 -= 86400
    _, t0, pts = drive(store, t0=t0)
    lat, lng = pts[50][1], pts[50][2]
    store.add_restriction("timed_ban", None, lat, lng, "Trucks banned by day (test)", "T1")
    for rr in store.restrictions.values():
        if rr.kind == "timed_ban":
            rr.window = "08:00-20:00"
    a = store.chalans.add({"truck_id": "T2", "ts": pts[50][0], "offence": "no_entry"})["analysis"]
    assert a["reason"]["supported"] is True
    assert any("08:00-20:00" in f["text"] for f in a["findings"] if f["code"] == "no_entry")


def test_gps_far_from_the_chalan_place_is_a_doubt(store):
    _, t0, _ = drive(store)
    far = geo.NODES["KUN"].lat + 0.5, geo.NODES["KUN"].lng
    c = store.chalans.add({"truck_id": "T2", "ts": t0 + 300, "offence": "red_light", "lat": far[0], "lng": far[1]})
    a = c["analysis"]
    assert a["at"]["km_from_chalan_place"] > 30
    assert any("from the place on the chalan" in d for d in a["doubts"])
    assert "Doubt:" in a["summary"]


def test_no_trip_and_no_gps(store):
    a = store.chalans.add({"truck_id": "T3", "ts": time.time() - 3 * 86400 - 1234, "offence": "parking"})["analysis"]
    assert a["trip"] is None and a["at"] is None
    assert any(f["code"] == "no_trip" for f in a["findings"])
    assert a["driver"]["name"] == "Murugan K"


def test_overload_cannot_be_checked_without_load_data(store):
    _, t0, _ = drive(store)
    a = store.chalans.add({"truck_id": "T2", "ts": t0 + 120, "offence": "overload"})["analysis"]
    assert a["reason"]["usually"] == "owner" and a["reason"]["supported"] is None
    assert any(f["strength"] == "unknown" and "load" in f["text"] for f in a["findings"])


def test_vehicle_not_in_the_fleet(store):
    c = store.chalans.add({"plate": "MH 12 AB 1234", "ts": time.time() - HOUR, "offence_text": "red light jump"})
    assert c["truck_id"] is None and c["offence"] == "red_light"
    assert "not one of your trucks" in c["analysis"]["summary"]


def test_sms_fields_fill_in_and_typed_fields_win(store):
    _, t0, _ = drive(store, speed_ms=25.0)
    when = datetime.fromtimestamp(t0 + 300, IST).strftime("%d/%m/%Y %H:%M:%S")
    sms = f"Challan No. DL555555555555 issued against DL1LAB2290 for Over Speeding on {when}. Rs 2000. Pay: http://bit.ly/x1"
    c = store.chalans.add({"sms": sms, "amount": 1500})
    assert c["truck_id"] == "T2" and c["amount"] == 1500 and c["chalan_no"] == "DL555555555555" and c["source"] == "sms"
    assert c["analysis"]["reason"]["supported"] is True
    assert any("bit.ly" in d for d in c["analysis"]["doubts"])


def test_bad_input(store):
    with pytest.raises(ValueError):
        store.chalans.add({"truck_id": "T2"})
    with pytest.raises(ValueError):
        store.chalans.add({"ts": time.time()})
    with pytest.raises(ValueError):
        store.chalans.add({"truck_id": "T2", "ts": time.time() + 5 * 86400})
    with pytest.raises(KeyError):
        store.chalans.add({"truck_id": "T9", "ts": time.time()})


def test_millisecond_times_from_a_browser(store):
    ts = time.time() - HOUR
    assert abs(store.chalans.add({"truck_id": "T1", "ts": ts * 1000})["ts"] - ts) < 0.01


def test_check_again_keeps_the_gps_picture_after_gps_is_pruned(store):
    _, t0, _ = drive(store, speed_ms=25.0)
    c = store.chalans.add({"truck_id": "T2", "ts": t0 + 300, "offence": "over_speed"})
    store.db.execute("DELETE FROM gps_points")
    again = store.chalans.reanalyse(c["id"])
    assert again["analysis"]["at"]["speed_kmh"] == 90
    # A shift recorded later is picked up when there is nothing to lose.
    c2 = store.chalans.add({"truck_id": "T3", "ts": t0, "offence": "parking"})
    store.chalans.set_driver("T3", "Selvam", t0 - HOUR)
    assert store.chalans.reanalyse(c2["id"])["driver"] == "Selvam"


def test_updates_photos_and_delete(store):
    c = store.chalans.add({"truck_id": "T1", "ts": time.time() - HOUR, "offence": "documents", "amount": 5000})
    assert c["analysis"]["reason"]["usually"] == "owner"
    assert store.chalans.update(c["id"], {"charged_to": "owner", "paid": True, "status": "reviewed"})["paid"] is True
    with pytest.raises(ValueError):
        store.chalans.update(c["id"], {"charged_to": "cleaner"})
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 1000
    pid = store.chalans.add_photo(c["id"], "data:image/jpeg;base64," + base64.b64encode(jpeg).decode())
    assert store.chalans.photo(c["id"], pid) == ("image/jpeg", jpeg)
    assert store.chalans.get(c["id"])["photos"] == [pid]
    with pytest.raises(ValueError):
        store.chalans.add_photo(c["id"], "data:text/html;base64,PGI+")
    with pytest.raises(ValueError):
        store.chalans.add_photo(c["id"], "data:image/png;base64," + base64.b64encode(b"0" * (ch.PHOTO_MAX_BYTES + 1)).decode())
    assert store.chalans.delete(c["id"]) and store.chalans.get(c["id"]) is None
    assert store.chalans.photo(c["id"], pid) is None


def test_a_new_chalan_shows_in_recent_activity(store):
    store.chalans.add({"truck_id": "T2", "ts": time.time() - HOUR, "offence": "lane", "amount": 500})
    ev = store.recent_events(5)
    assert ev[0]["kind"] == "chalan" and ev[0]["detail"]["driver"] == "Ramesh Yadav"
    assert store.chalans.list()["new"] == 1


def test_simulated_trips_leave_a_history_too():
    geo.use_demo()
    s = Store(":memory:", sim_factor=20)
    s.start_trip("T2")
    s.CRUMB_EVERY_S = 0.0
    for _ in range(5):
        s.tick(1.0)
    s.flush()
    rows = s.db.execute("SELECT status, speed FROM gps_points WHERE truck_id='T2'").fetchall()
    assert rows and all(r["status"] == "sim" for r in rows) and rows[0]["speed"] > 0


# ─── sample chalans ──────────────────────────────────────────────────────────


def test_sample_chalans_once_and_never_in_the_gps_history():
    geo.use_demo()
    s = Store(":memory:", sim_factor=1)
    items = s.chalans.list()["chalans"]
    assert {c["source"] for c in items} == {"sample"} and len(items) == 2
    speeding = next(c for c in items if c["offence"] == "over_speed")
    assert speeding["analysis"]["reason"]["supported"] is True and speeding["analysis"]["at"]["simulated"]
    assert s.db.execute("SELECT COUNT(*) FROM gps_points").fetchone()[0] == 0
    assert s.chalans.list()["new"] == 0  # samples are not news
    for c in items:
        s.chalans.delete(c["id"])
    s.chalans.seed_samples()
    assert s.chalans.list()["chalans"] == []


# ─── HTTP ────────────────────────────────────────────────────────────────────


def test_api_round_trip():
    from fastapi.testclient import TestClient

    from app import main

    c = TestClient(main.app)
    ts = time.time() - 2 * HOUR
    when = datetime.fromtimestamp(ts, IST).strftime("%d/%m/%Y %H:%M")
    p = c.post("/api/chalans/parse", json={"text": f"Challan for No Parking against HR55AK4821 on {when}, Rs 500"}).json()
    assert p["truck_id"] == "T1" and p["offence"] == "parking"
    png = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()
    r = c.post("/api/chalans", json={"truck_id": "T1", "ts": ts, "offence": "parking", "amount": 500, "photo": png})
    assert r.status_code == 200, r.text
    made = r.json()
    assert made["driver"] == "Gurpreet Singh" and len(made["photos"]) == 1
    img = c.get(f"/api/chalans/{made['id']}/photos/{made['photos'][0]}")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert c.post(f"/api/chalans/{made['id']}", json={"charged_to": "driver"}).json()["charged_to"] == "driver"
    assert c.post(f"/api/chalans/{made['id']}", json={"charged_to": "nobody"}).status_code == 400
    assert c.post("/api/chalans", json={"truck_id": "T1"}).status_code == 400
    assert c.post("/api/chalans", json={"truck_id": "T9", "ts": ts}).status_code == 404
    assert any(x["id"] == made["id"] for x in c.get("/api/chalans?truck=T1").json()["chalans"])
    assert c.post("/api/trucks/T1/driver", json={"driver": "Harjeet"}).json()["name"] == "Harjeet"
    d = {t["truck_id"]: t for t in c.get("/api/drivers").json()["trucks"]}
    assert d["T1"]["current"]["name"] == "Harjeet" and d["T1"]["assigned"] == "Gurpreet Singh"
    assert c.post(f"/api/chalans/{made['id']}/reanalyse").json()["driver"] == "Gurpreet Singh"  # the chalan was before
    assert c.post(f"/api/chalans/{made['id']}/delete").json()["ok"]
    assert c.get(f"/api/chalans/{made['id']}").status_code == 404
    c.post("/api/trucks/T1/driver", json={"driver": "Gurpreet Singh"})
