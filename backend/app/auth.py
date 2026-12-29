"""Who may call what. Every request to ``/api`` passes through ``AuthMiddleware``.

Two roles:

- **owner**: signs in on the fleet page with ``FLEET_KEY``. May do everything.
- **driver**: a phone the owner connected to **one truck** with a pairing code. May read and
  change that truck only, and take part in the shared hazard reports.

A signed-in browser or phone holds a random 256-bit token and sends it as ``Authorization:
Bearer``. The database keeps only a hash of it. Nothing is in a cookie, so another website
cannot make a signed-in browser act (no CSRF), and nothing is in a URL, so no token reaches a log.

**Closed by default.** ``DRIVER`` and ``PUBLIC`` below list what a driver and a stranger may call;
anything not listed is the owner's. A new endpoint nobody thought about is therefore private.
Handlers that take a truck in the *body* check it with ``own_truck`` or ``act_as``.

**No FLEET_KEY set.** Requests from this same computer (``http://localhost:8000``) count as the
owner, so local development needs no setup. Everyone else is refused with a message saying what
to set: a server on the internet without a key is closed, not open.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, HTTPException, Request
from loguru import logger
from pydantic import BaseModel, Field

MIN_KEY = 12
OWNER_DAYS = 7
DRIVER_DAYS = 90
CACHE_S = 600.0  # how long a checked token is trusted without asking the database again
# No 0/O, 1/I/L, or U: a code is read out over the phone and typed by hand.
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LEN = 8

PUBLIC = [
    ("GET", r"/api/auth/me"),
    ("POST", r"/api/auth/(login|pair|logout)"),
]
T = r"(?P<truck>[^/]+)"
DRIVER = [
    ("GET", r"/api/(state|stream|places|reports)"),
    ("POST", r"/api/(alert-metrics|spike/fix|chat)"),
    ("GET", rf"/api/trucks/{T}/(routes|food)"),
    ("POST", rf"/api/trucks/{T}/(destination|route|food/pref|fix|fixes|start|pause|stop)"),
    ("POST", r"/api/reports/[^/]+/vote"),
    ("POST", r"/api/signs/[^/]+/(confirm|dismiss)"),
    ("GET", r"/api/signs/[^/]+/photo"),
    ("POST", r"/api/food/places"),
    ("POST", r"/api/food/[^/]+/rate"),
    ("GET", r"/api/music/catalogue"),
    ("GET", rf"/api/music/{T}"),
    ("PUT", rf"/api/music/{T}/prefs"),
    ("POST", rf"/api/music/{T}/(prefs/say|feedback)"),
    ("GET", rf"/api/fuel/trucks/{T}(/options)?"),
    ("POST", r"/api/fuel/(photos|gauge|refuel)"),
    ("GET", rf"/api/identity/trucks/{T}"),
    ("POST", rf"/api/identity/trucks/{T}/(consent|enrol)"),
    ("POST", r"/api/identity/checks/[^/]+/(photos|snooze)"),
    ("GET", r"/api/voice/status"),
    ("POST", r"/api/voice/start"),
]

# (method, path, bucket, how many, in how many seconds): per signed-in session. These cost money,
# free quota, or a lot of work on a 0.1 CPU server.
LIMITS = [
    ("POST", r"/api/voice/start", "voice", 10, 600),
    ("POST", r"/api/chat", "chat", 60, 60),
    ("POST", r"/api/(fuel/photos|identity/checks/[^/]+/photos|identity/trucks/[^/]+/enrol|chalans|chalans/[^/]+/photos)", "photos", 30, 600),
    ("GET", r"/api/places", "places", 60, 60),
    ("POST", r"/api/trucks/[^/]+/(destination|route)", "route", 30, 60),
    ("POST", r"/api/(reports|signs|food)/.*", "reports", 40, 60),
]
SESSION_LIMIT = (2400, 60)  # everything else: pages poll, and tools replay GPS at 20 fixes a second
STRANGER_LIMIT = (240, 60)  # /api calls without a valid session, per address
FAIL_LIMIT = (20, 600)  # wrong keys and codes, per address (many phones can share one)

# Largest request body, by path. The first match wins; everything else gets BODY_DEFAULT.
BODY_LIMITS = [
    (r"/api/fuel/photos", 8_000_000),
    (r"/api/identity/(checks/[^/]+/photos|trucks/[^/]+/enrol)", 2_000_000),
    (r"/api/chalans(/[^/]+/photos)?", 3_500_000),
    (r"/api/trucks/[^/]+/fixes", 300_000),
]
BODY_DEFAULT = 32_000

SETUP_HELP = ("This server is locked until its owner sets FLEET_KEY (a password of at least "
              f"{MIN_KEY} characters) in the server's environment. See docs/SECURITY.md.")


@dataclass(frozen=True)
class Principal:
    role: str  # owner | driver
    truck: str | None = None
    sid: str = "local"
    local: bool = False  # the owner's own computer, with no FLEET_KEY set

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


_current: contextvars.ContextVar[Principal | None] = contextvars.ContextVar("principal", default=None)


def current() -> Principal:
    p = _current.get()
    if p is None:
        raise HTTPException(401, "sign in first")
    return p


def own_truck(truck_id: str | None) -> None:
    """Refuse a driver who names someone else's truck."""
    p = current()
    if not p.is_owner and truck_id != p.truck:
        raise HTTPException(403, "this phone is connected to another truck")


def act_as(claimed: str | None) -> str | None:
    """The truck a report or vote is recorded under. A driver's is always their own, whatever the
    request says; the owner's is what they gave."""
    p = current()
    return claimed if p.is_owner else p.truck


# ─── settings ────────────────────────────────────────────────────────────────


def hosted() -> bool:
    return bool(os.environ.get("RENDER") or os.environ.get("RENDER_EXTERNAL_URL"))


def auth_off() -> bool:
    """``SAATHI_AUTH=off``: for the test suite. Never honoured on a hosted server."""
    return os.environ.get("SAATHI_AUTH", "").lower() == "off" and not hosted()


def fleet_key() -> str:
    return os.environ.get("FLEET_KEY", "").strip()


@functools.lru_cache(maxsize=8)
def _key_id(key: str) -> str:
    # Slow on purpose: this is stored, and must not help anyone guess the key.
    return hashlib.scrypt(key.encode(), salt=b"highway-saathi/fleet-key", n=2**14, r=8, p=1, dklen=24).hex()


def key_id() -> str:
    return _key_id(fleet_key())


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _code_hash(code: str) -> str:
    # A code is short, so its hash is keyed: the database alone cannot be searched for codes.
    secret = hashlib.sha256(b"codes:" + fleet_key().encode() + key_id().encode()).digest()
    return hmac.new(secret, code.encode(), hashlib.sha256).hexdigest()


def clean_code(code: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", code.upper())


# ─── limits ──────────────────────────────────────────────────────────────────


class Limiter:
    """Sliding windows in memory (one server process)."""

    def __init__(self) -> None:
        self._hits: dict[tuple, deque] = {}
        self._lock = threading.Lock()
        self._swept = 0.0

    def _window(self, key: tuple, per: float, now: float) -> deque:
        q = self._hits.setdefault(key, deque())
        while q and q[0] <= now - per:
            q.popleft()
        return q

    def allow(self, key: tuple, n: int, per: float) -> bool:
        """Count one; False when there were already ``n`` in the last ``per`` seconds."""
        now = time.monotonic()
        with self._lock:
            if now - self._swept > 60:
                self._swept = now
                for k in [k for k, q in self._hits.items() if not q or q[-1] < now - (86400 if k[0] == "voice-day" else 900)]:
                    del self._hits[k]
            q = self._window(key, per, now)
            if len(q) >= n:
                return False
            q.append(now)
            return True

    def full(self, key: tuple, n: int, per: float) -> bool:
        with self._lock:
            return key in self._hits and len(self._window(key, per, time.monotonic())) >= n

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


# ─── sessions and codes ──────────────────────────────────────────────────────


class Auth:
    def __init__(self, store) -> None:
        self.store = store
        self.limits = Limiter()
        self._cache: dict[str, tuple[Principal, float, float]] = {}  # hash -> (who, expires, checked at)
        self._lock = threading.Lock()
        if fleet_key() and len(fleet_key()) < MIN_KEY:
            logger.warning("auth: FLEET_KEY is shorter than {} characters; the server stays locked", MIN_KEY)
        elif not fleet_key() and hosted():
            logger.warning("auth: {}", SETUP_HELP)

    @property
    def db(self):
        return self.store.db

    @staticmethod
    def ready() -> bool:
        return len(fleet_key()) >= MIN_KEY

    def key_ok(self, key: str | None) -> bool:
        return bool(key) and self.ready() and hmac.compare_digest(key.strip().encode(), fleet_key().encode())

    def new_session(self, role: str, truck: str | None = None, label: str = "") -> dict:
        now = time.time()
        token, sid = secrets.token_urlsafe(32), f"s{uuid.uuid4().hex[:12]}"
        expires = now + (OWNER_DAYS if role == "owner" else DRIVER_DAYS) * 86400
        self.db.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now,))
        self.db.execute(
            "INSERT INTO auth_sessions (id, token_hash, role, truck_id, label, key_id, created_at, last_seen, expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, _hash(token), role, truck, label[:80], key_id(), now, now, expires))
        self.db.commit()
        return {"token": token, "role": role, "truck": truck, "expires_at": expires}

    def find(self, token: str) -> Principal | None:
        """The session a token belongs to. Asks the database at most every ten minutes per token."""
        h, now = _hash(token), time.time()
        with self._lock:
            hit = self._cache.get(h)
        if hit and now - hit[2] < CACHE_S:
            return hit[0] if hit[1] > now and self.ready() else None
        r = self.db.execute("SELECT id, role, truck_id, key_id, expires_at FROM auth_sessions WHERE token_hash=?", (h,)).fetchone()
        if r is None or r["expires_at"] <= now or not self.ready() or r["key_id"] != key_id():
            with self._lock:
                self._cache.pop(h, None)
            return None
        p = Principal(r["role"], r["truck_id"], r["id"])
        self.db.execute("UPDATE auth_sessions SET last_seen=? WHERE id=?", (now, r["id"]))
        self.db.commit()
        with self._lock:
            if len(self._cache) > 2000:
                self._cache.clear()
            self._cache[h] = (p, r["expires_at"], now)
        return p

    def alive(self, p: Principal) -> bool:
        """For open streams: is this session still signed in? Looks only in memory."""
        if p.sid in ("local", "key"):
            return True
        now = time.time()
        with self._lock:
            return any(q.sid == p.sid and exp > now for q, exp, _ in self._cache.values())

    def end(self, sid: str) -> bool:
        with self._lock:
            for h in [h for h, (p, _, _) in self._cache.items() if p.sid == sid]:
                del self._cache[h]
        n = self.db.execute("DELETE FROM auth_sessions WHERE id=?", (sid,)).rowcount
        self.db.commit()
        return n > 0

    def new_code(self, truck: str, uses: int, hours: float) -> dict:
        now = time.time()
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        cid = f"c{uuid.uuid4().hex[:12]}"
        self.db.execute("DELETE FROM auth_codes WHERE expires_at < ? OR uses_left <= 0", (now,))
        self.db.execute("INSERT INTO auth_codes (id, code_hash, truck_id, uses_left, key_id, created_at, expires_at) VALUES (?,?,?,?,?,?,?)",
                        (cid, _code_hash(code), truck, uses, key_id(), now, now + hours * 3600))
        self.db.commit()
        return {"id": cid, "code": f"{code[:4]}-{code[4:]}", "truck": truck, "uses": uses, "expires_at": now + hours * 3600}

    def pair(self, code: str, label: str = "") -> dict | None:
        h, now = _code_hash(clean_code(code)), time.time()
        # One statement, so two phones cannot both take the last use.
        n = self.db.execute("UPDATE auth_codes SET uses_left = uses_left - 1 WHERE code_hash=? AND uses_left > 0 AND expires_at > ? AND key_id=?",
                            (h, now, key_id())).rowcount
        self.db.commit()
        if n != 1:
            return None
        r = self.db.execute("SELECT truck_id FROM auth_codes WHERE code_hash=?", (h,)).fetchone()
        if r is None or r["truck_id"] not in self.store.trucks:
            return None
        return self.new_session("driver", r["truck_id"], label)

    def devices(self) -> dict:
        now = time.time()
        rows = self.db.execute("SELECT id, role, truck_id, label, created_at, last_seen, expires_at FROM auth_sessions "
                               "WHERE expires_at > ? AND key_id=? ORDER BY last_seen DESC LIMIT 200", (now, key_id())).fetchall()
        codes = self.db.execute("SELECT id, truck_id, uses_left, created_at, expires_at FROM auth_codes "
                                "WHERE expires_at > ? AND uses_left > 0 AND key_id=? ORDER BY created_at DESC LIMIT 100", (now, key_id())).fetchall()
        return {"devices": [dict(r) for r in rows], "codes": [dict(r) for r in codes]}

    def revoke_code(self, cid: str) -> bool:
        n = self.db.execute("DELETE FROM auth_codes WHERE id=?", (cid,)).rowcount
        self.db.commit()
        return n > 0

    # ─── who is asking ───────────────────────────────────────────────────

    def identify(self, headers: dict[str, str], ip: str, peer: str) -> tuple[Principal | None, bool]:
        """(who, whether a wrong key was sent). An unknown token is not counted as guessing: it has
        256 random bits, and a phone the owner disconnected keeps sending its old one."""
        if auth_off():
            return Principal("owner", local=True), False
        if not fleet_key():
            here = not hosted() and _from_this_computer(headers, peer)
            return (Principal("owner", local=True) if here else None), False
        scheme, _, token = headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            return self.find(token.strip()), False
        if key := headers.get("x-fleet-key"):  # command-line tools
            return (Principal("owner", sid="key"), False) if self.key_ok(key) else (None, True)
        return None, False


LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}


def _name(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _from_this_computer(headers: dict[str, str], peer: str) -> bool:
    """A browser or tool on the machine the server runs on, addressing it as localhost. A tunnel or
    proxy on this machine also connects from 127.0.0.1, but carries the public name or a
    forwarding header; another website open in the same browser carries its own Origin."""
    try:
        if not ipaddress.ip_address(peer).is_loopback:
            return False
    except ValueError:
        return False
    if any(h in headers for h in ("x-forwarded-for", "x-forwarded-host", "forwarded", "cf-connecting-ip", "x-real-ip")):
        return False
    if _name("//" + headers.get("host", "")) not in LOCAL_NAMES:
        return False
    return "origin" not in headers or _name(headers["origin"]) in LOCAL_NAMES


def client_ip(headers: dict[str, str], peer: str) -> str:
    """The address to count attempts by. Only the part the nearest proxy wrote is believed: a caller
    can put anything at the front of X-Forwarded-For."""
    ip = peer
    if hosted() and headers.get("cf-connecting-ip"):
        ip = headers["cf-connecting-ip"]  # Render is behind Cloudflare, which overwrites this
    elif headers.get("x-forwarded-for"):
        ip = headers["x-forwarded-for"].split(",")[-1]
    try:
        a = ipaddress.ip_address(ip.strip())
    except ValueError:
        return peer
    # One IPv6 customer holds a whole /64.
    return str(ipaddress.ip_network(f"{a}/64", strict=False)) if a.version == 6 else str(a)


def _match(rules: list, method: str, path: str):
    for rule in rules:
        if rule[0] == method and (m := re.fullmatch(rule[1], path)):
            return rule, m
    return None, None


# ─── response headers ────────────────────────────────────────────────────────

CSP = "; ".join([
    "default-src 'self'",
    # blob: is for the voice client's audio worklet and MapLibre's worker, which they build themselves.
    "script-src 'self' blob:",
    "worker-src 'self' blob:",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob: https:",  # map tiles, Mapillary photos
    # The voice call goes to whatever address Voqalize hands out, so any https/wss host.
    "connect-src 'self' https: wss: data: blob:",
    "media-src 'self' blob: mediastream:",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])


def security_headers(path: str) -> list[tuple[str, str]]:
    out = [
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "strict-origin-when-cross-origin"),  # OpenStreetMap's tiles need the origin
        ("Permissions-Policy", "camera=(self), microphone=(self), geolocation=(self), payment=(), usb=()"),
        ("Content-Security-Policy", CSP),
    ]
    if hosted():
        out.append(("Strict-Transport-Security", "max-age=31536000"))
    if path.startswith("/api"):
        out.append(("Cache-Control", "no-store"))
    return out


class _TooBig(Exception):
    pass


class AuthMiddleware:
    """Plain ASGI, so streams are not buffered and the principal reaches the handler."""

    def __init__(self, app, auth: Auth) -> None:
        self.app, self.auth = app, auth

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        started = False

        async def reply(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                have = {k.lower() for k, _ in message["headers"]}
                message = {**message, "headers": [*message["headers"], *(
                    (k.encode(), v.encode()) for k, v in security_headers(path) if k.lower().encode() not in have)]}
            await send(message)

        async def refuse(status: int, detail: str, **extra) -> None:
            body = json.dumps({"detail": detail, **extra}).encode()
            head = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
            if status == 429:
                head.append((b"retry-after", b"60"))
            await reply({"type": "http.response.start", "status": status, "headers": head})
            await send({"type": "http.response.body", "body": body})

        who: Principal | None = None
        if path == "/api" or path.startswith("/api/"):
            peer = (scope.get("client") or ("", 0))[0]
            ip = client_ip(headers, peer)
            limits = self.auth.limits
            if not self._known(headers):
                # Someone guessing keys behind the same address must not lock out a signed-in phone,
                # so this looks only at requests without a token (make_router checks the sign-ins).
                if "authorization" not in headers and limits.full(("fail", ip), *FAIL_LIMIT):
                    return await refuse(429, "too many wrong attempts; wait ten minutes")
                if limits.full(("stranger", ip), *STRANGER_LIMIT):
                    return await refuse(429, "too many requests")
            try:
                who, wrong = await asyncio.to_thread(self.auth.identify, headers, ip, peer)
            except Exception:
                logger.exception("auth: could not check a session")
                return await refuse(503, "cannot check sign-in right now; try again")
            if wrong:
                limits.allow(("fail", ip), *FAIL_LIMIT)
            public = _match(PUBLIC, method, path)[0]
            if who is None:
                limits.allow(("stranger", ip), *STRANGER_LIMIT)
                if not public:
                    if not self.auth.ready():
                        return await refuse(503, SETUP_HELP, setup=True)
                    return await refuse(401, "sign in first")
            else:
                if not who.local and (bad := self._over(who, ip, method, path)):
                    return await refuse(429, bad)
                if not who.is_owner and not public:
                    rule, m = _match(DRIVER, method, path)
                    if rule is None:
                        return await refuse(403, "only the fleet owner can do this")
                    named = [m.group("truck")] if "truck" in m.groupdict() else []
                    named += parse_qs(scope["query_string"].decode("latin-1"), keep_blank_values=True).get("truck", [])
                    if any(t != who.truck for t in named):
                        return await refuse(403, "this phone is connected to another truck")

        limit = next((n for rx, n in BODY_LIMITS if re.fullmatch(rx, path)), BODY_DEFAULT)
        if headers.get("content-length", "0").isdigit() and int(headers.get("content-length", "0")) > limit:
            return await refuse(413, "request too large")
        got = 0

        async def bounded():
            nonlocal got
            message = await receive()
            if message["type"] == "http.request":
                got += len(message.get("body", b""))
                if got > limit:  # no Content-Length, or a false one
                    raise _TooBig
            return message

        reset = _current.set(who)
        try:
            await self.app(scope, bounded, reply)
        except _TooBig:
            if not started:
                await refuse(413, "request too large")
        finally:
            _current.reset(reset)

    def _known(self, headers: dict[str, str]) -> bool:
        """A signed-in phone behind the same address as someone guessing is not locked out."""
        token = headers.get("authorization", "").partition(" ")[2].strip()
        with self.auth._lock:
            return bool(token) and _hash(token) in self.auth._cache

    def _over(self, who: Principal, ip: str, method: str, path: str) -> str | None:
        sid = who.sid if who.sid != "key" else f"key:{ip}"
        rule, _ = _match(LIMITS, method, path)
        if rule and not self.auth.limits.allow((rule[2], sid), rule[3], rule[4]):
            return "too many of these at once; wait a moment"
        return None if self.auth.limits.allow(("all", sid), *SESSION_LIMIT) else "too many requests"


# ─── endpoints ───────────────────────────────────────────────────────────────


class LoginBody(BaseModel):
    key: str = Field(min_length=1, max_length=200)


class PairBody(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    label: str = Field(default="", max_length=80)


class CodeBody(BaseModel):
    truck_id: str = Field(max_length=16)
    uses: int = Field(default=1, ge=1, le=50)
    hours: float = Field(default=24, ge=0.1, le=24 * 21, allow_inf_nan=False)


def make_router(auth: Auth) -> APIRouter:
    r = APIRouter(prefix="/api/auth")

    def attempt(request: Request) -> tuple:
        if not auth.ready():
            raise HTTPException(503, SETUP_HELP)
        headers = {k.lower(): v for k, v in request.headers.items()}
        who = ("fail", client_ip(headers, request.client.host if request.client else ""))
        if auth.limits.full(who, *FAIL_LIMIT):
            raise HTTPException(429, "too many wrong attempts; wait ten minutes")
        return who

    def signed_in(kind: str, who: tuple, out: dict | None) -> dict:
        if out is None:
            auth.limits.allow(who, *FAIL_LIMIT)
            logger.warning("auth: wrong {} from {}", kind, who[1])
            raise HTTPException(401, f"wrong or expired {kind}")
        return out

    @r.get("/me")
    def me() -> dict:
        p = _current.get()
        if p is None:
            return {"role": None, "setup": not auth.ready()}
        return {"role": p.role, "truck": p.truck, "local": p.local}

    @r.post("/login")
    def login(body: LoginBody, request: Request) -> dict:
        who = attempt(request)
        return signed_in("key", who, auth.new_session("owner", label="Fleet desk") if auth.key_ok(body.key) else None)

    @r.post("/pair")
    def pair(body: PairBody, request: Request) -> dict:
        who = attempt(request)
        return signed_in("code", who, auth.pair(body.code, body.label))

    @r.post("/logout")
    def logout() -> dict:
        p = _current.get()
        return {"ok": bool(p and auth.end(p.sid))}

    # Owner only (not in PUBLIC or DRIVER above).

    @r.post("/codes")
    def new_code(body: CodeBody) -> dict:
        if body.truck_id not in auth.store.trucks:
            raise HTTPException(404, "unknown truck")
        if not auth.ready():
            raise HTTPException(409, "set FLEET_KEY first: without it only this computer can use the server")
        return auth.new_code(body.truck_id, body.uses, body.hours)

    @r.get("/devices")
    def devices() -> dict:
        p = current()
        return {**(auth.devices() if auth.ready() else {"devices": [], "codes": []}), "me": p.sid, "trucks": sorted(auth.store.trucks), "ready": auth.ready()}

    @r.post("/devices/{sid}/revoke")
    def revoke(sid: str) -> dict:
        if not auth.end(sid):
            raise HTTPException(404, "not signed in")
        return {"ok": True}

    @r.post("/codes/{cid}/revoke")
    def revoke_code(cid: str) -> dict:
        if not auth.revoke_code(cid):
            raise HTTPException(404, "no such code")
        return {"ok": True}

    return r
