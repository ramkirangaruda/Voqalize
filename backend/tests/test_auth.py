"""Sign-in and who may call what (app/auth.py), upload limits, and data at rest."""

import asyncio
import base64
import io
import re
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import auth as authmod
from app import main
from app.identity import Vault

KEY = "a-long-fleet-key-123"


def client(**kw) -> TestClient:
    return TestClient(main.app, **kw)


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def locked(monkeypatch):
    """Sign-in on, as on the hosted server."""
    monkeypatch.delenv("SAATHI_AUTH", raising=False)
    monkeypatch.setenv("FLEET_KEY", KEY)
    main.auth.limits.clear()
    main.auth._cache.clear()
    yield client()
    main.auth.limits.clear()


@pytest.fixture
def owner(locked):
    return bearer(locked.post("/api/auth/login", json={"key": KEY}).json()["token"])


def pair(c, owner, truck="T1", **kw) -> dict:
    code = c.post("/api/auth/codes", json={"truck_id": truck, **kw}, headers=owner).json()["code"]
    return bearer(c.post("/api/auth/pair", json={"code": code}).json()["token"])


def api_routes():
    """Every (method, path) the server has under /api, also inside included routers."""
    seen = set()

    def walk(routes, prefix=""):
        for r in routes:
            path = getattr(r, "path", None)
            if path and getattr(r, "methods", None):
                for m in r.methods - {"HEAD", "OPTIONS"}:
                    seen.add((m, prefix + path))
            inner = getattr(r, "original_router", None) or getattr(r, "router", None)
            if inner is not None and not getattr(r, "methods", None):
                walk(inner.routes, prefix)

    walk(main.app.routes)
    return sorted(x for x in seen if x[1].startswith("/api"))


def concrete(path: str, truck="T1") -> str:
    path = re.sub(r"\{(truck_id|tid)\}", truck, path)
    return re.sub(r"\{[^}]+\}", "1", path)


# ─── strangers ───────────────────────────────────────────────────────────────


def test_every_endpoint_refuses_a_stranger(locked):
    routes = api_routes()
    assert len(routes) > 70, "the route walk is broken"
    for method, path in routes:
        r = locked.request(method, concrete(path), json={} if method != "GET" else None)
        if path == "/api/auth/me":
            assert r.json() == {"role": None, "setup": False}
        elif path in ("/api/auth/login", "/api/auth/pair"):
            assert r.status_code == 422  # reachable, but {} is no key
        elif path == "/api/auth/logout":
            assert r.json() == {"ok": False}
        else:
            assert r.status_code == 401, (method, path, r.status_code)


def test_no_api_listing(locked):
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert locked.get(p).status_code == 404


def test_refusals_carry_cors_headers_for_the_app(locked):
    r = locked.get("/api/state", headers={"Origin": "https://localhost"})
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == "https://localhost"
    pre = locked.options("/api/state", headers={"Origin": "https://localhost", "Access-Control-Request-Method": "PUT",
                                                "Access-Control-Request-Headers": "authorization,content-type"})
    assert pre.status_code == 200 and "authorization" in pre.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-origin" not in locked.get("/api/state", headers={"Origin": "https://evil.example"}).headers


def test_wrong_keys_are_refused_and_counted(locked, owner):
    for _ in range(authmod.FAIL_LIMIT[0]):
        assert locked.post("/api/auth/login", json={"key": "guess"}).status_code == 401
    assert locked.post("/api/auth/login", json={"key": KEY}).status_code == 429
    assert locked.post("/api/auth/login", json={"key": KEY}, headers=bearer("made-up")).status_code == 429
    assert locked.get("/api/fleet", headers={"X-Fleet-Key": KEY}).status_code == 429
    assert locked.get("/api/fleet", headers=owner).status_code == 200  # who is signed in is not locked out


def test_fleet_key_header_for_tools(locked):
    assert locked.get("/api/fleet", headers={"X-Fleet-Key": KEY}).status_code == 200
    assert locked.get("/api/fleet", headers={"X-Fleet-Key": KEY + "x"}).status_code == 401


# ─── a driver's phone ────────────────────────────────────────────────────────


def test_driver_reaches_own_truck_only(locked, owner):
    d = pair(locked, owner, "T1")
    allowed = 0
    for method, path in api_routes():
        if path.startswith("/api/auth") or path == "/api/stream":
            continue
        listed = authmod._match(authmod.DRIVER, method, concrete(path))[0]
        body = {} if method != "GET" else None
        if listed is None:
            assert locked.request(method, concrete(path), json=body, headers=d).status_code == 403, (method, path)
        elif "{truck_id}" in path or "{tid}" in path:
            allowed += 1
            assert locked.request(method, concrete(path, "T2"), json=body, headers=d).status_code == 403, (method, path)
    assert allowed > 12


def test_driver_cannot_name_another_truck_in_the_query_or_body(locked, owner):
    d = pair(locked, owner, "T1")
    for q in ("/api/state?truck=T2", "/api/stream?truck=T2", "/api/reports?truck=T2", "/api/reports", "/api/places?q=x&truck=T2", "/api/state?truck=T1&truck=T2"):
        assert locked.get(q, headers=d).status_code == 403, q
    for path, body in [
        ("/api/chat", {"session": "s", "truck_id": "T2", "text": "hello"}),
        ("/api/voice/start", {"truck_id": "T2"}),
        ("/api/fuel/gauge", {"truck": "T2", "level_frac": 0.5}),
        ("/api/fuel/refuel", {"truck": "T2", "litres": 50}),
        ("/api/fuel/photos", {"truck": "T2", "images": []}),
        ("/api/food/places", {"truck_id": "T2", "name": "x"}),
    ]:
        assert locked.post(path, json=body, headers=d).status_code in (403, 503), path
        assert locked.post(path, json=body, headers=d).status_code != 200, path


def test_driver_sees_no_other_truck(locked, owner):
    d = pair(locked, owner, "T1")
    s = locked.get("/api/state?truck=T1", headers=d).json()
    assert list(s["trucks"]) == ["T1"] and s["me"]["id"] == "T1"
    assert len(locked.get("/api/state", headers=owner).json()["trucks"]) > 1


def test_driver_cannot_become_the_manager(locked, owner):
    d = pair(locked, owner, "T1")
    locked.post("/api/chat", json={"session": "x", "role": "manager", "truck_id": "T1", "greet": True}, headers=d)
    mine = [cp for k, (cp, _) in main._chats.items() if ":x:" in k]
    assert mine and all(cp.role == "driver" for cp in mine)


def test_voice_session_role_and_truck_come_from_the_sign_in(locked, owner, monkeypatch):
    monkeypatch.setenv("VOQALIZE_AGENT_ID", "a1")
    monkeypatch.setenv("VOQALIZE_SECRET_KEY", "sk_x")
    sent = []

    class Fake:
        def __init__(self, **_): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *_): ...

        async def post(self, url, json, headers):
            sent.append(json["init"])
            return type("R", (), {"status_code": 200, "json": staticmethod(lambda: {"ok": 1}), "text": ""})()

    monkeypatch.setattr(main.httpx, "AsyncClient", Fake)
    d = pair(locked, owner, "T1")
    assert locked.post("/api/voice/start", json={"role": "manager", "truck_id": "T1"}, headers=d).status_code == 200
    assert sent[-1]["role"] == "driver" and sent[-1]["truck_id"] == "T1"
    assert locked.post("/api/voice/start", json={"role": "manager", "truck_id": "T1"}, headers=owner).status_code == 200
    assert sent[-1]["role"] == "manager"
    codes = [locked.post("/api/voice/start", json={"truck_id": "T1"}, headers=d).status_code for _ in range(12)]
    assert codes[-1] == 429


def test_driver_cannot_answer_another_trucks_photo_check(locked, owner):
    idc = main.identity
    idc.consent("T2", True)
    try:
        cid = idc.check_now("T2")["check"]
        d = pair(locked, owner, "T1")
        frames = {"frames": [base64.b64encode(b"\xff\xd8\xff").decode()]}
        assert locked.post(f"/api/identity/checks/{cid}/photos", json=frames, headers=d).status_code == 403
        assert locked.post(f"/api/identity/checks/{cid}/snooze", headers=d).status_code == 403
        assert locked.get(f"/api/identity/checks/{cid}/photo", headers=d).status_code == 403
    finally:
        idc.consent("T2", False)


def test_votes_are_recorded_under_the_drivers_own_truck(locked, owner, monkeypatch):
    seen = []
    monkeypatch.setattr(main.store, "vote", lambda rid, truck, still: seen.append(truck))
    d = pair(locked, owner, "T1")
    locked.post("/api/reports/r1/vote", json={"truck_id": "T3", "still_there": False}, headers=d)
    assert seen == ["T1"]


# ─── codes and sessions ──────────────────────────────────────────────────────


def test_code_works_once_and_can_be_typed_loosely(locked, owner):
    code = locked.post("/api/auth/codes", json={"truck_id": "T2"}, headers=owner).json()["code"]
    got = locked.post("/api/auth/pair", json={"code": f" {code.lower().replace('-', ' ')} "}).json()
    assert got["role"] == "driver" and got["truck"] == "T2"
    assert locked.get("/api/auth/me", headers=bearer(got["token"])).json()["truck"] == "T2"
    assert locked.post("/api/auth/pair", json={"code": code}).status_code == 401


def test_expired_and_cancelled_codes(locked, owner):
    c1 = locked.post("/api/auth/codes", json={"truck_id": "T2"}, headers=owner).json()
    main.store.db.execute("UPDATE auth_codes SET expires_at=? WHERE id=?", (time.time() - 1, c1["id"]))
    main.store.db.commit()
    assert locked.post("/api/auth/pair", json={"code": c1["code"]}).status_code == 401
    c2 = locked.post("/api/auth/codes", json={"truck_id": "T2", "uses": 5}, headers=owner).json()
    assert locked.post(f"/api/auth/codes/{c2['id']}/revoke", headers=owner).json()["ok"]
    assert locked.post("/api/auth/pair", json={"code": c2["code"]}).status_code == 401


def test_owner_can_disconnect_a_phone_and_sign_out(locked, owner):
    d = pair(locked, owner, "T1")
    assert locked.get("/api/state?truck=T1", headers=d).status_code == 200
    devices = locked.get("/api/auth/devices", headers=owner).json()["devices"]
    sid = next(x["id"] for x in devices if x["role"] == "driver" and x["truck_id"] == "T1")
    assert locked.post(f"/api/auth/devices/{sid}/revoke", headers=owner).json()["ok"]
    assert locked.get("/api/state?truck=T1", headers=d).status_code == 401
    assert locked.post("/api/auth/logout", headers=owner).json()["ok"]
    assert locked.get("/api/fleet", headers=owner).status_code == 401


def test_a_new_fleet_key_signs_everyone_out(locked, owner, monkeypatch):
    d = pair(locked, owner, "T1")
    monkeypatch.setenv("FLEET_KEY", KEY + "-new")
    main.auth._cache.clear()  # a restart
    assert locked.get("/api/fleet", headers=owner).status_code == 401
    assert locked.get("/api/state?truck=T1", headers=d).status_code == 401


def test_only_hashes_are_stored(locked, owner):
    code = locked.post("/api/auth/codes", json={"truck_id": "T2"}, headers=owner).json()["code"]
    rows = [dict(r) for t in ("auth_sessions", "auth_codes") for r in main.store.db.execute(f"SELECT * FROM {t}").fetchall()]
    text = str(rows)
    assert owner["Authorization"].split()[1] not in text and code not in text and code.replace("-", "") not in text and KEY not in text


# ─── a server without a key ──────────────────────────────────────────────────


def test_without_a_key_only_this_computer_gets_in(monkeypatch):
    monkeypatch.delenv("SAATHI_AUTH", raising=False)
    monkeypatch.delenv("FLEET_KEY", raising=False)
    main.auth.limits.clear()
    here = client(base_url="http://localhost:8000", client=("127.0.0.1", 5000))
    assert here.get("/api/auth/me").json()["role"] == "owner"
    assert here.get("/api/fleet").status_code == 200
    # a tunnel on this computer, a DNS trick, another website in the same browser, another computer
    assert client(base_url="https://x.trycloudflare.com", client=("127.0.0.1", 1)).get("/api/fleet").status_code == 503
    assert here.get("/api/fleet", headers={"X-Forwarded-For": "9.9.9.9"}).status_code == 503
    assert here.post("/api/reset", headers={"Origin": "https://evil.example"}).status_code == 503
    assert client(base_url="http://localhost:8000", client=("192.168.1.7", 1)).get("/api/fleet").status_code == 503
    monkeypatch.setenv("RENDER", "true")
    assert here.get("/api/fleet").status_code == 503
    monkeypatch.setenv("SAATHI_AUTH", "off")  # never honoured on a host
    assert here.get("/api/fleet").status_code == 503


def test_a_short_key_keeps_the_server_locked(monkeypatch):
    monkeypatch.delenv("SAATHI_AUTH", raising=False)
    monkeypatch.setenv("FLEET_KEY", "short")
    main.auth.limits.clear()
    c = client()
    assert c.post("/api/auth/login", json={"key": "short"}).status_code == 503
    assert c.get("/api/fleet", headers={"X-Fleet-Key": "short"}).status_code in (401, 503)


def test_client_ip_ignores_what_the_caller_wrote(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    assert authmod.client_ip({"x-forwarded-for": "1.1.1.1, 2.2.2.2"}, "9.9.9.9") == "2.2.2.2"
    assert authmod.client_ip({"cf-connecting-ip": "1.1.1.1"}, "9.9.9.9") == "9.9.9.9"
    monkeypatch.setenv("RENDER", "true")
    assert authmod.client_ip({"cf-connecting-ip": "3.3.3.3", "x-forwarded-for": "1.1.1.1"}, "9.9.9.9") == "3.3.3.3"
    assert authmod.client_ip({"cf-connecting-ip": "2001:db8:1:2:3::4"}, "x") == "2001:db8:1:2::/64"


# ─── sizes, odd numbers, headers ─────────────────────────────────────────────


def test_large_bodies_are_refused():
    c = client()
    assert c.post("/api/chat", content=b"x" * 40_000).status_code == 413

    def chunks():  # no Content-Length
        for _ in range(10):
            yield b" " * 10_000

    assert c.post("/api/chat", content=chunks()).status_code in (400, 413)


def test_nan_and_infinity_are_refused():
    c = client()
    for body in ('{"lat": NaN, "lng": 77}', '{"lat": 28.6, "lng": 77, "speed": Infinity}'):
        assert c.post("/api/trucks/T1/fix", content=body, headers={"Content-Type": "application/json"}).status_code == 422


def test_security_headers():
    c = client()
    for path in ("/", "/fleet", "/driver", "/static/base.js", "/healthz", "/api/state"):
        h = c.get(path).headers
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert "script-src 'self' blob:;" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"]
    assert c.get("/api/state").headers["cache-control"] == "no-store"


def test_pages_have_no_inline_scripts():
    """The Content-Security-Policy blocks them, so one would silently not run."""
    for page in main.FRONTEND.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\bsrc=)", html), page
        assert not re.search(r"\son\w+\s*=", html), page
    for js in (main.FRONTEND / "static").glob("*.js"):
        assert not re.search(r"<[a-z][^>`]*\son(click|error|load|change|input)=", js.read_text(encoding="utf-8")), js


# ─── pictures and data at rest ───────────────────────────────────────────────


def png_header(w: int, h: int) -> bytes:
    """A valid PNG that claims w x h pixels in a few hundred bytes."""
    import struct
    import zlib

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\0" * 1000)) + chunk(b"IEND", b"")


def test_a_picture_bomb_is_refused_before_it_is_decoded(monkeypatch):
    from app import fuelread

    monkeypatch.setattr(Image.Image, "load", lambda self: pytest.fail("decoded"))
    with pytest.raises(fuelread.BadImage, match="too large"):
        fuelread.normalise(png_header(13000, 13000))


def test_other_picture_formats_are_refused():
    from app import fuelread

    out = io.BytesIO()
    Image.new("RGB", (8, 8)).save(out, "TIFF")
    with pytest.raises(fuelread.BadImage):
        fuelread.normalise(out.getvalue())


def test_fuel_and_chalan_photos_and_embeddings_are_sealed(monkeypatch):
    from app import geo
    from app.identity import IdentityCheck
    from app.store import Store

    monkeypatch.setenv("FACE_PHOTO_KEY", "k" * 30)
    monkeypatch.setenv("GEMINI_API_KEY", "")
    s = Store()
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 30, 30)).save(out, "JPEG")
    jpeg = out.getvalue()
    pid = asyncio.run(s.fuel.add_photos("T1", "gauge", [{"data": base64.b64encode(jpeg).decode()}]))["photos"][0]
    assert s.db.execute("SELECT data FROM fuel_photos WHERE id=?", (pid,)).fetchone()["data"].startswith("f1:")
    assert s.fuel.photo(pid).startswith(b"\xff\xd8")
    s.db.execute("UPDATE fuel_photos SET data=? WHERE id=?", (base64.b64encode(jpeg).decode(), pid))  # an old row
    assert s.fuel.photo(pid) == jpeg
    cid = s.chalans.list()["chalans"][0]["id"] if s.chalans.list()["chalans"] else s.chalans.add({"truck_id": "T1", "ts": time.time() - 60})["id"]
    n = s.chalans.add_photo(cid, "data:image/jpeg;base64," + base64.b64encode(jpeg).decode())
    assert s.db.execute("SELECT data FROM chalan_photos WHERE id=?", (n,)).fetchone()["data"].startswith("f1:")
    assert s.chalans.photo(cid, n) == ("image/jpeg", jpeg)
    # a face embedding saved in the clear by an older version is sealed at the next start
    IdentityCheck(s)
    s.db.execute("INSERT INTO id_faces (truck_id, created_at, model, embedding, photo) VALUES ('T1', 1, 'm', '[0.5, 0.25]', '')")
    s.db.commit()
    idc = IdentityCheck(s)
    row = s.db.execute("SELECT embedding FROM id_faces WHERE truck_id='T1'").fetchone()["embedding"]
    assert row.startswith("f1:") and idc.vault.open_json(row) == [0.5, 0.25]
    assert Vault(None).open_json("[1.0]") == [1.0]
    assert geo.ALL_TRUCKS


def test_one_truck_cannot_vote_a_hazard_away():
    from app.store import Store

    s = Store()
    r = next(iter(s.restrictions.values()))
    was = (r.confirms, r.disputes)
    for _ in range(10):
        s.vote(r.id, "T1", False)
        s.vote(r.id, "T1", True)
    s.vote(r.id, "T1", False)
    assert (r.confirms, r.disputes) == (was[0], was[1] + 1)


def test_speech_stays_out_of_the_log(monkeypatch):
    from app.understand import _said

    assert _said("मेरा नाम रमेश है") == "(4 words)"


def test_neon_certificates_are_checked(monkeypatch):
    pytest.importorskip("psycopg")
    from app.db import _tls

    monkeypatch.delenv("DB_TLS_VERIFY", raising=False)
    assert _tls("postgresql://u:p@ep-x.ap-southeast-1.aws.neon.tech/db?sslmode=require")["sslmode"] == "verify-full"
    assert _tls("postgresql://u:p@localhost/db") == {}
