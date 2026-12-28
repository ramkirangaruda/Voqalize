"""Driver photo checks: consent, enrolment, when a check may be shown, the decision, the owner's
review, retention, and the API. Face analysis is faked here (tests/test_faces.py runs the real
models); every other part is the real code."""

import base64
import random

import pytest

from app.identity import Config, IdentityCheck, Vault, decide
from app.store import Store

JPEG = b"\xff\xd8\xff\xe0"


def emb(*head: float) -> list[float]:
    """A 128-number embedding pointing mostly along the given first components."""
    v = list(head) + [0.0] * (128 - len(head))
    return v


SAME = emb(1.0, 0.05)
SAME2 = emb(0.95, 0.1, 0.05)
OTHER = emb(0.0, 1.0)
SORTA = emb(0.3, 0.95)  # cosine with SAME about 0.33: between "unsure" and "match"


def face(e, yaw=0.0, ok=True, reason=None, faces=1):
    return {"ok": ok, "reason": reason, "faces": faces, "landmarks": [[0, 0]] * 5, "yaw": yaw, "embedding": e, "model": "sface-int8"}


class FakeFaces:
    """Analysis keyed on the photo bytes: photo = JPEG + a name registered in ``book``."""

    enabled = True

    def __init__(self):
        self.book = {}
        self.calls = 0
        self.off = False

    def photo(self, name, result):
        self.book[name] = result
        return JPEG + name.encode()

    def analyze(self, photos):
        self.calls += 1
        if self.off:
            return None
        return [self.book[p[len(JPEG):].decode()] for p in photos]

    def status(self):
        return {"engine": "fake", "model": "sface-int8", "models_present": True, "error": None, "running": False}

    def close(self):
        pass


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def env(monkeypatch):
    monkeypatch.delenv("FACE_PHOTO_KEY", raising=False)
    monkeypatch.setattr("app.identity.IdentityCheck.faces_model", lambda self: "sface-int8")
    s = Store()
    f = FakeFaces()
    clock = Clock()
    idc = IdentityCheck(s, faces=f, cfg=Config(), rng=random.Random(7), clock=clock)
    return s, f, idc, clock


def enrolled(idc, f, tid="T2"):
    idc.consent(tid, True, "hi")
    out = idc.enrol(tid, [f.photo("e1", face(SAME)), f.photo("e2", face(SAME2, yaw=0.3)), f.photo("e3", face(SAME, yaw=-0.3))])
    assert out["ok"], out
    return out


def checks(idc, tid="T2"):
    return [dict(r) for r in idc.db.execute("SELECT * FROM id_checks WHERE truck_id=? ORDER BY created_at", (tid,)).fetchall()]


# ─── the decision ────────────────────────────────────────────────────────────


def test_decide_match_needs_the_same_face_and_a_head_turn():
    cfg = Config()
    r = decide([face(SAME), face(SAME2, yaw=0.3)], [SAME], cfg, attempts=1)
    assert r["status"] == "match" and r["turn_seen"] is True and r["score"] > 0.99


def test_decide_flat_photo_gets_one_retry_then_goes_to_the_owner():
    cfg = Config()
    frames = [face(SAME, yaw=0.02), face(SAME, yaw=0.05)]  # the nose did not move: a held-up photo?
    first = decide(frames, [SAME], cfg, attempts=1)
    assert first["retry"] and first["reason"] == "no_head_turn"
    last = decide(frames, [SAME], cfg, attempts=cfg.max_attempts)
    assert last["status"] == "unclear" and last["reason"] == "no_head_turn" and not last["retry"]


def test_decide_different_face_and_unsure_band():
    cfg = Config()
    assert decide([face(OTHER), face(OTHER, yaw=0.3)], [SAME], cfg, 1)["status"] == "mismatch"
    r = decide([face(SORTA), face(SORTA, yaw=0.3)], [SAME], cfg, 1)
    assert r["status"] == "unclear" and r["reason"] == "low_score" and cfg.unsure <= r["score"] < cfg.match


def test_decide_swap_between_the_two_photos_is_flagged():
    r = decide([face(SAME), face(OTHER, yaw=0.3)], [SAME], Config(), 1)
    assert r["status"] == "unclear" and r["reason"] == "photos_differ"


def test_decide_bad_photo_asks_again_then_gives_up():
    cfg = Config()
    dark = [face(None, ok=False, reason="too_dark"), face(None, ok=False, reason="too_dark")]
    assert decide(dark, [SAME], cfg, 1) == {**decide(dark, [SAME], cfg, 1), "retry": True, "reason": "too_dark"}
    assert decide(dark, [SAME], cfg, cfg.max_attempts)["status"] == "no_face"


def test_decide_without_engine_or_enrolment_goes_to_a_person():
    assert decide(None, [SAME], Config(), 1)["status"] == "review"
    assert decide([face(SAME), face(SAME, yaw=0.3)], [], Config(), 1)["reason"] == "not_enrolled"


def test_decide_liveness_can_be_turned_off():
    cfg = Config(liveness=False)
    assert decide([face(SAME), face(SAME, yaw=0.0)], [SAME], cfg, 1)["status"] == "match"


# ─── consent and enrolment ───────────────────────────────────────────────────


def test_nothing_without_consent(env):
    s, f, idc, clock = env
    v = idc.driver_view("T2")
    assert v["consent"] is None and v["prompt"] is None
    assert idc.enrol("T2", [f.photo("e1", face(SAME))])["reason"] == "no_consent"
    assert f.calls == 0  # not even analysed
    s.start_trip("T2")
    idc.tick()
    assert checks(idc) == []
    assert idc.check_now("T2")["reason"] == "no_consent"


def test_enrolment_needs_two_clear_photos_of_one_person(env):
    s, f, idc, clock = env
    idc.consent("T2", True)
    bad = idc.enrol("T2", [f.photo("d1", face(None, ok=False, reason="too_dark")), f.photo("d2", face(None, ok=False, reason="too_dark")),
                           f.photo("ok", face(SAME))])
    assert not bad["ok"] and bad["reason"] == "too_dark"
    two = idc.enrol("T2", [f.photo("a", face(SAME)), f.photo("b", face(OTHER))])
    assert two == {"ok": False, "reason": "not_same_person"}
    assert enrolled(idc, f)["enrolment"] == "pending"
    assert idc.driver_view("T2")["enrolment"] == "pending"
    assert idc.approve("T2")["ok"] and idc.driver_view("T2")["enrolment"] == "approved"


def test_withdrawing_consent_deletes_the_enrolment(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    assert idc.enrol_photo("T2") == JPEG + b"e1"
    idc.consent("T2", False)
    assert idc.enrol_photo("T2") is None
    assert idc.driver_view("T2")["enrolment"] == "none"
    assert idc.db.execute("SELECT COUNT(*) FROM id_faces WHERE truck_id='T2'").fetchone()[0] == 0


# ─── when a check is shown ───────────────────────────────────────────────────


def test_trip_start_check_waits_until_the_truck_stops(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    s.start_trip("T2")  # simulated truck: driving means moving
    v = idc.driver_view("T2")
    assert v["prompt"] is None and v["waiting"] is True
    (c,) = checks(idc)
    assert c["reason"] == "trip_start" and c["status"] == "due"
    s.pause("T2", True)
    v = idc.driver_view("T2")
    assert v["prompt"]["id"] == c["id"] and v["prompt"]["challenge"] in ("left", "right")
    # Moving off mid-check closes it again; it is not a miss.
    s.pause("T2", False)
    assert idc.driver_view("T2")["prompt"] is None
    assert checks(idc)[0]["status"] == "due"


def test_real_gps_needs_a_full_stop_for_a_minute(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    s.start_trip("T2")
    lt = s.trucks["T2"]
    lt.source = "gps"
    lt.live = {"lat": 28.8, "lng": 77.1, "recv": clock.t, "speed": 12.0}
    assert idc.driver_view("T2")["motion"]["why"] == "moving"
    lt.live.update(speed=0.3, recv=clock.t)
    assert idc.driver_view("T2")["motion"]["why"] == "just_stopped"
    clock.t += 61
    lt.live["recv"] = clock.t
    assert idc.driver_view("T2")["prompt"] is not None
    lt.live["recv"] = clock.t - 40  # no fix for 40 s: could be moving through a tunnel
    assert idc.motion("T2", clock.t)["why"] == "gps_stale"


def test_random_check_after_the_first_one_is_one_to_three_hours_later(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    s.start_trip("T2")
    s.pause("T2", True)
    p = idc.driver_view("T2")["prompt"]
    idc.submit(p["id"], [f.photo("c1", face(SAME)), f.photo("c2", face(SAME2, yaw=0.3))])
    assert checks(idc)[0]["status"] == "match"
    idc.tick()
    nxt = checks(idc)[1]
    assert nxt["reason"] == "random" and nxt["status"] == "scheduled"
    assert 3600 <= nxt["due_at"] - clock.t <= 3 * 3600
    assert idc.driver_view("T2")["prompt"] is None  # not due yet: nothing shown
    clock.t = nxt["due_at"] + 1
    assert idc.driver_view("T2")["prompt"]["id"] == nxt["id"]


def test_unanswered_check_is_missed_and_reaches_the_owner(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    s.start_trip("T2")
    s.pause("T2", True)
    idc.driver_view("T2")
    clock.t += 301
    idc.tick()
    (c,) = [x for x in checks(idc) if x["reason"] == "trip_start"]
    assert c["status"] == "missed" and c["result_reason"] == "no_answer"
    fv = idc.fleet_view()
    assert [a["id"] for a in fv["alerts"]] == [c["id"]]


def test_trip_ending_drops_a_check_never_shown_but_counts_one_that_was(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    s.start_trip("T2")
    idc.tick()
    s.stop_trip("T2")
    idc.tick()
    assert checks(idc)[0]["status"] == "cancelled"
    s.start_trip("T2")
    s.pause("T2", True)
    idc.driver_view("T2")  # shown
    s.stop_trip("T2")
    idc.tick()
    assert checks(idc)[-1]["status"] == "missed" and checks(idc)[-1]["result_reason"] == "trip_ended"


def test_daily_cap(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    idc.cfg.max_per_day = 2
    idc.cfg.gap_min_s = idc.cfg.gap_max_s = 60
    s.start_trip("T2")
    s.pause("T2", True)
    for i in range(3):
        clock.t += 61
        p = idc.driver_view("T2")["prompt"]
        if p:
            idc.submit(p["id"], [f.photo("c1", face(SAME)), f.photo("c2", face(SAME2, yaw=0.3))])
    assert len([c for c in checks(idc) if c["status"] != "cancelled"]) == 2


def test_snooze_once(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    s.start_trip("T2")
    s.pause("T2", True)
    p = idc.driver_view("T2")["prompt"]
    assert p["can_snooze"]
    assert idc.snooze(p["id"])["ok"]
    assert idc.driver_view("T2")["prompt"] is None
    clock.t += 601
    p = idc.driver_view("T2")["prompt"]
    assert p and not p["can_snooze"]
    assert idc.snooze(p["id"])["reason"] == "no_more_snoozes"


# ─── results and the owner ───────────────────────────────────────────────────


def test_stranger_is_flagged_with_photos_and_the_owner_decides(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    idc.approve("T2")
    s.start_trip("T2")
    s.pause("T2", True)
    p = idc.driver_view("T2")["prompt"]
    out = idc.submit(p["id"], [f.photo("x1", face(OTHER)), f.photo("x2", face(OTHER, yaw=0.3))], {"speed_kmh": 0})
    assert out == {"ok": True, "retry": False, "done": True}  # the driver is not told the verdict
    fv = idc.fleet_view()
    (a,) = fv["alerts"]
    assert a["status"] == "mismatch" and a["photos"] == 2 and "NOT look like Ramesh" in a["text"]
    assert idc.check_photo(a["id"], 0) == JPEG + b"x1" and idc.check_photo(a["id"], 1) == JPEG + b"x2"
    assert idc.review(a["id"], "not_driver", note="called him; cousin was driving")["ok"]
    assert idc.fleet_view()["alerts"] == []
    kinds = [e["kind"] for e in s.recent_events(10)]
    assert "id_check" in kinds and "id_review" in kinds


def test_retry_keeps_the_check_open(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    s.start_trip("T2")
    s.pause("T2", True)
    p = idc.driver_view("T2")["prompt"]
    out = idc.submit(p["id"], [f.photo("d1", face(None, ok=False, reason="too_dark")), f.photo("d2", face(None, ok=False, reason="no_face"))])
    assert out["retry"] and out["reason"] == "too_dark"
    assert idc.driver_view("T2")["prompt"]["attempts"] == 1
    idc.submit(p["id"], [f.photo("c1", face(SAME)), f.photo("c2", face(SAME2, yaw=0.3))])
    assert checks(idc)[0]["status"] == "match"


def test_photos_from_a_moving_truck_are_refused(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    s.start_trip("T2")
    s.pause("T2", True)
    p = idc.driver_view("T2")["prompt"]
    s.pause("T2", False)
    assert idc.submit(p["id"], [f.photo("c1", face(SAME))])["reason"] == "moving"
    assert f.calls == 1  # only the enrolment was analysed


def test_engine_down_keeps_the_photo_for_the_owner(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    f.off = True
    r = idc.check_now("T2")
    assert r["ok"] and not r["waits_for_stop"]  # an idle truck is standing still
    p = idc.driver_view("T2")["prompt"]
    idc.submit(p["id"], [f.photo("c1", face(SAME)), f.photo("c2", face(SAME))])
    (a,) = idc.fleet_view()["alerts"]
    assert a["status"] == "review" and a["result_reason"] == "no_engine" and a["photos"] == 2


def test_owner_check_now_while_driving_waits_for_a_stop(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    s.start_trip("T2")
    p = idc.driver_view("T2")  # trip_start check created, truck moving
    r = idc.check_now("T2")
    assert r["ok"] and r.get("already")  # the due one is the check


def test_reset_enrolment(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    idc.reset("T2")
    assert idc.driver_view("T2")["enrolment"] == "none" and idc.enrol_photo("T2") is None


def test_retention_deletes_photos_on_time(env):
    s, f, idc, clock = env
    enrolled(idc, f)
    idc.check_now("T2")
    p = idc.driver_view("T2")["prompt"]
    idc.submit(p["id"], [f.photo("c1", face(SAME)), f.photo("c2", face(SAME2, yaw=0.3))])
    clock.t += 3600
    idc.check_now("T2")
    p2 = idc.driver_view("T2")["prompt"]
    idc.submit(p2["id"], [f.photo("x1", face(OTHER)), f.photo("x2", face(OTHER, yaw=0.3))])
    clock.t += 25 * 3600
    assert idc.purge() == 1  # the match is gone after a day, the flagged one is kept
    assert idc.check_photo(p["id"]) is None and idc.check_photo(p2["id"]) is not None
    clock.t += 30 * 86400
    assert idc.purge() == 1 and idc.check_photo(p2["id"]) is None
    assert idc.enrol_photo("T2") is not None  # enrolment stays until reset or withdrawn


def test_vault_encrypts(monkeypatch):
    v = Vault("a secret")
    sealed = v.seal(b"\xff\xd8photo")
    assert sealed.startswith("f1:") and base64.b64encode(b"\xff\xd8photo").decode() not in sealed
    assert v.open(sealed) == b"\xff\xd8photo"
    assert Vault("another").open(sealed) is None
    plain = Vault(None)
    assert plain.open(plain.seal(b"x")) == b"x" and not plain.encrypted


def test_enrolled_while_matching_was_off_is_embedded_later(env):
    s, f, idc, clock = env
    idc.consent("T2", True)
    f.off = True
    out = idc.enrol("T2", [f.photo("e1", face(SAME)), f.photo("e2", face(SAME2, yaw=0.3))])
    assert out["ok"] and out["matched"] is False
    f.off = False
    idc.check_now("T2")
    p = idc.driver_view("T2")["prompt"]
    idc.submit(p["id"], [f.photo("c1", face(SAME)), f.photo("c2", face(SAME2, yaw=0.3))])
    assert checks(idc)[-1]["status"] == "match"


# ─── the API ─────────────────────────────────────────────────────────────────


def test_api(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    f = FakeFaces()
    idc = main.identity
    monkeypatch.setattr(idc, "faces", f)
    monkeypatch.setattr("app.identity.IdentityCheck.faces_model", lambda self: "sface-int8")
    b = lambda name, r: base64.b64encode(f.photo(name, r)).decode()  # noqa: E731
    c = TestClient(main.app)
    assert c.get("/api/identity/trucks/T9").status_code == 404
    assert c.get("/api/identity/trucks/T1").json()["consent"] in (None, "given", "declined")
    assert c.post("/api/identity/trucks/T1/consent", json={"accepted": True, "lang": "hi"}).json()["consent"] == "given"
    out = c.post("/api/identity/trucks/T1/enrol", json={"photos": [b("e1", face(SAME)), b("e2", face(SAME2, yaw=0.3))]}).json()
    assert out["ok"]
    assert c.post("/api/identity/trucks/T1/enrol", json={"photos": [base64.b64encode(b"GIF89a").decode()]}).status_code == 400
    assert c.post("/api/identity/trucks/T1/check-now").json()["ok"]
    p = c.get("/api/identity/trucks/T1").json()["prompt"]
    assert p
    done = c.post(f"/api/identity/checks/{p['id']}/photos", json={"frames": [b("x1", face(OTHER)), b("x2", face(OTHER, yaw=0.3))], "speed_kmh": 0}).json()
    assert done["done"]
    fv = c.get("/api/identity/fleet").json()
    alert = next(a for a in fv["alerts"] if a["id"] == p["id"])
    assert alert["status"] == "mismatch"
    img = c.get(f"/api/identity/checks/{p['id']}/photo?frame=1")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg" and img.content == JPEG + b"x2"
    assert c.get("/api/identity/trucks/T1/enrol-photo").content == JPEG + b"e1"
    # With a fleet key, the owner's endpoints need it.
    monkeypatch.setenv("FLEET_KEY", "k123")
    assert c.get("/api/identity/fleet").status_code == 401
    assert c.get(f"/api/identity/checks/{p['id']}/photo").status_code == 401
    assert c.get("/api/identity/fleet", headers={"X-Fleet-Key": "k123"}).status_code == 200
    assert c.post(f"/api/identity/checks/{p['id']}/review", json={"decision": "driver"}, headers={"X-Fleet-Key": "k123"}).json()["ok"]
    assert c.post(f"/api/identity/checks/{p['id']}/review", json={"decision": "maybe"}, headers={"X-Fleet-Key": "k123"}).status_code == 422
    assert c.get("/healthz").json()["photo_checks"] == "on"
    c.post("/api/identity/trucks/T1/reset", headers={"X-Fleet-Key": "k123"})
    c.post("/api/identity/trucks/T1/consent", json={"accepted": False})
