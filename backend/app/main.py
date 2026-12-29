"""The web app: pages, JSON API, the simulation loop, and the Voqalize brain.

Run it with ``uvicorn app.main:app`` from ``backend/``. Environment:

- ``VOQALIZE_AGENT_ID`` and ``VOQALIZE_SECRET_KEY``: let ``/api/voice/start`` mint
  voice sessions with ``sessions.connect``. Without them the pages run in text mode.
- ``VOQALIZE_CORTEX_URL`` and ``VOQALIZE_AGENT_SECRET``: run the brain over the
  Cortex relay from this same process (no public ``wss://`` route needed).
- Otherwise the brain is served inbound at ``/brain`` for an agent whose
  ``brain_url`` points here (``wss://<host>/brain``).
- ``GEMINI_API_KEY`` / ``GROQ_API_KEY`` (free plans, no card) or ``LLM_API_KEY``: a
  language model reads each noisy line and picks the co-pilot's tool; the keyword rules
  answer when it is slow or out of quota (see llm.py and understand.py).
- ``COPILOT_DB``: SQLite file for restrictions, events and trips (default in memory).
- ``SIM_FACTOR``: simulated seconds per real second (default 20).
- ``MAPILLARY_TOKEN``: a free Mapillary client token (``MLY|...``). Turns on the street-photo
  sign check (app/signs.py). Without it that check is off and nothing else changes.
  ``SIGN_CHECK=0`` turns it off even with a token.
- ``FLEET_KEY``: the owner's password (at least 12 characters). Everything under ``/api`` needs a
  sign-in made from it (app/auth.py, docs/SECURITY.md). Without it only this computer
  (``http://localhost``) can use the server.
- ``FACE_PHOTO_KEY``: encrypts photos and face data at rest (app/identity.py).
  ``FACE_CHECKS=0`` turns photo checks off; ``FACE_ENGINE=process|inline|off`` (app/faces.py).
- ``FOOD_FILE``: the food places file (default ``backend/data/food.json.gz``, built by
  ``tools/build_food.py``; ``none`` for driver-added places only). ``FOOD_CLOCK=13:00`` pins
  the time of day for meal suggestions (for a demo); ``FOOD_MIN_STOP_S`` is how long a stop
  must last to count as a meal or tea stop (default 600).
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import hashlib
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Body, FastAPI, HTTPException, Query, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pydantic import BaseModel as _BaseModel, ConfigDict, Field
from starlette.websockets import WebSocketDisconnect

from voqalize.sdk import SessionRejected, run_session, serve

from . import auth as authmod
from . import geo, keepawake, places
from . import live as livemod
from .actions import action_json
from .auth import act_as, own_truck
from . import chalan_api, fuel_api, llm, music, owner_api, understand
from .brain import CoPilotBrain
from .copilot import CoPilot
from .identity import IdentityCheck
from .identity_api import make_router as identity_router
from .retrieval import retrieve
from .store import Store

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
CONNECT_URL = os.environ.get("VOQALIZE_CONNECT_URL", "https://signal.voqalize.com/api/v1/sessions.connect")
VERSION = "0.10.0"

store = Store(sim_factor=float(os.environ.get("SIM_FACTOR", "20")))


class BaseModel(_BaseModel):
    """Request bodies: no NaN or infinity (they break distances and cannot be sent back as JSON),
    and no text longer than any screen here sends."""

    model_config = ConfigDict(allow_inf_nan=False, str_max_length=2000)


MAX_CHATS = 300
# Text-mode conversations, by the page's session id. Small and short-lived.
_chats: dict[str, tuple[CoPilot, float]] = {}


# ─── alert delivery: push to the page, and measure how long it takes ────────
live = livemod.connect()  # Redis when REDIS_URL is set, else this process's memory
store.attach_live(live)
# Driver photo checks: random selfies compared with the assigned driver's enrolment photo.
identity = IdentityCheck(store)
# One record per alert the page acted on: where each millisecond went.
_alert_metrics: collections.deque = collections.deque(maxlen=500)


async def _sim_loop() -> None:
    last = time.monotonic()
    while True:
        await asyncio.sleep(0.25)
        now = time.monotonic()
        store.tick(now - last)
        last = now


async def _identity_loop() -> None:
    """Plans, starts and expires photo checks even when no page is open (the polls do it too)."""
    while True:
        await asyncio.sleep(20)
        try:
            await asyncio.to_thread(identity.tick)
        except Exception:
            logger.exception("identity: tick failed")


async def _cortex() -> None:
    url = os.environ["VOQALIZE_CORTEX_URL"]
    key = os.environ["VOQALIZE_AGENT_SECRET"]
    while True:
        try:
            logger.info("brain: dialing Cortex at {}", url)
            await serve(lambda: CoPilotBrain(store), version=VERSION, cortex_url=url, api_key=key)
            logger.warning("brain: Cortex closed the connection permanently")
            return
        except Exception:
            logger.exception("brain: Cortex connection failed, retrying in 5 s")
            await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    live.bind_loop(asyncio.get_running_loop())
    tasks = [asyncio.create_task(_sim_loop()), asyncio.create_task(_identity_loop())]
    store.signs.start()  # a background thread; returns at once (and does nothing without a token)
    store.watch.start()  # looks up places near stops (OpenStreetMap), in a background thread
    if os.environ.get("VOQALIZE_CORTEX_URL") and os.environ.get("VOQALIZE_AGENT_SECRET"):
        tasks.append(asyncio.create_task(_cortex()))
    if ping_url := keepawake.target():
        tasks.append(asyncio.create_task(keepawake.run(ping_url)))
    yield
    store.flush()  # GPS history still in the buffer
    store.signs.stop()
    store.watch.stop()
    identity.faces.close()
    for t in tasks:
        t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await t


# No /docs or /openapi.json: a public list of every endpoint helps only an attacker.
app = FastAPI(title="Highway Saathi", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
auth = authmod.Auth(store)
app.include_router(authmod.make_router(auth))


@app.exception_handler(RequestValidationError)
async def bad_request(_request, exc: RequestValidationError) -> JSONResponse:
    """What was wrong, without sending the input back (it may be a photo, a key, or a NaN that
    cannot be written as JSON)."""
    return JSONResponse({"detail": [{k: e[k] for k in ("loc", "msg", "type")} for e in exc.errors()]}, status_code=422)


# Added first, so it runs inside CORS and compression: a refusal still carries CORS headers.
app.add_middleware(authmod.AuthMiddleware, auth=auth)
# Stops near bars and liquor shops, advice the driver did not follow: the owner's alerts.
app.include_router(owner_api.setup(store, live, auth))
app.include_router(identity_router(identity))

# The Android app serves its pages from https://localhost inside the WebView and calls this
# server from there, so those origins must be allowed. Nothing else is.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^(https?|capacitor)://localhost(:\d+)?$",
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Authorization", "Content-Type"],
)
# The 1 s state poll is about 100 KB of JSON with real roads; compressed it is about 20 KB.
# Free hosts meter bandwidth (Render: 5 GB a month), so this matters. Server-sent events
# (text/event-stream) are never compressed, so alert push is not delayed.
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)
# Traffic chalans and driver shifts (app/chalans.py): /api/chalans..., /api/drivers.
app.include_router(chalan_api.make_router(store))


@app.middleware("http")
async def revalidate_assets(request, call_next):
    """Pages and scripts change with every release. Without an explicit policy a browser
    may reuse a stale copy from its heuristic cache and mix old scripts with new ones
    (a module that imports a name the cached file lacks fails and the page stays blank).
    ``no-cache`` makes it revalidate each time; unchanged files still cost only a 304."""
    resp = await call_next(request)
    path = request.url.path
    if path in ("/", "/driver", "/fleet") or path.startswith("/static"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


# ─── pages ────────────────────────────────────────────────────────────────


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")


@app.get("/driver")
async def driver_page() -> FileResponse:
    return FileResponse(FRONTEND / "driver.html")


@app.get("/fleet")
async def fleet_page() -> FileResponse:
    return FileResponse(FRONTEND / "fleet.html")


# Fuel photos, refuels, trip fuel estimates and owner alerts (app/fuel.py).
app.include_router(fuel_api.bind(store))
app.mount("/static", StaticFiles(directory=FRONTEND / "static"), name="static")


# ─── read API ─────────────────────────────────────────────────────────────


@app.get("/api/graph")
async def graph() -> dict:
    return {**geo.graph_geojson(), "start": geo.START, "end": geo.END}


@app.get("/api/state")
async def state(truck: str | None = None, after: int = 0, rv: str | None = None) -> dict:
    me = authmod.current()
    snap = store.snapshot()
    if not me.is_owner:  # a driver sees the shared hazards, not where the other trucks are
        snap["trucks"] = {k: v for k, v in snap["trucks"].items() if k == me.truck}
    # The pins rarely change: a page that echoes back the version it holds gets them only when they differ.
    pins = {"r": snap["restrictions"], "s": snap["signs"]}
    version = hashlib.md5(json.dumps(pins, sort_keys=True, default=str).encode()).hexdigest()[:12]
    out = {
        "trucks": snap["trucks"],
        "restrictions": None if rv == version else snap["restrictions"],
        "signs": None if rv == version else snap["signs"],
        "rv": version,
        "sim_factor": snap["sim_factor"],
        "dataset": snap["dataset"],
        "osm_pins": snap["osm_pins"],
    }
    if truck:
        if truck not in store.trucks:
            raise HTTPException(404, "unknown truck")
        out["me"] = store.truck_view(truck, after_alert=after)
    return out


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.get("/api/stream")
async def stream(truck: str, after: int = 0) -> StreamingResponse:
    """Server-sent events: each alert is pushed the moment it is raised.

    The page keeps polling /api/state as a backup, and de-duplicates by alert number,
    so a dropped stream costs at most a second, never an alert.
    """
    _truck(truck)
    me = authmod.current()

    async def gen():
        yield "retry: 1000\n\n"
        seen = after
        events = live.stream(truck)  # subscribe first, so nothing falls between backlog and live
        pending = asyncio.ensure_future(events.__anext__())
        # Anything raised while the page was reconnecting (only recent ones matter).
        for a in await asyncio.to_thread(live.recent_alerts, truck, after):
            seen = max(seen, a["seq"])
            yield _sse("alert", {**a, "age_ms": int((time.time() - a["ts"]) * 1000)})
        try:
            while True:
                a = await pending
                if not auth.alive(me):  # signed out, or disconnected by the owner
                    return
                pending = asyncio.ensure_future(events.__anext__())
                if a is None:
                    yield ": keep-alive\n\n"
                elif a["seq"] > seen:
                    seen = a["seq"]
                    yield _sse("alert", {**a, "age_ms": int((time.time() - a["ts"]) * 1000)})
        finally:
            pending.cancel()
            await events.aclose()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/live")
async def live_positions() -> dict:
    """Where every truck that is reporting a real GPS position is right now."""
    return {"store": live.kind, "trucks": await asyncio.to_thread(live.positions)}


class AlertMetric(BaseModel):
    seq: int
    type: str
    channel: str = Field(max_length=16)  # sse | poll
    path: str = Field(max_length=16)  # voice | text | local | skipped
    age_ms: int  # alert raised -> page was told (server clock)
    queue_ms: int = 0  # page was told -> page asked the co-pilot (waiting for a quiet moment)
    reply_ms: int | None = None  # asked the co-pilot -> first words came back
    ok: bool = True
    note: str = Field(default="", max_length=300)


@app.post("/api/alert-metrics")
async def alert_metrics(m: AlertMetric) -> dict:
    row = m.model_dump()
    row["total_ms"] = m.age_ms + m.queue_ms + (m.reply_ms or 0)
    row["at"] = time.time()
    _alert_metrics.append(row)
    return {"ok": True}


def _pct(vals: list[int], p: float) -> int | None:
    if not vals:
        return None
    vals = sorted(vals)
    return vals[min(len(vals) - 1, int(round(p * (len(vals) - 1))))]


@app.get("/api/alert-stats")
async def alert_stats() -> dict:
    rows = list(_alert_metrics)
    done = [r for r in rows if r["ok"] and r["reply_ms"] is not None]

    def summary(sel: list[dict], key: str) -> dict:
        v = [r[key] for r in sel if r.get(key) is not None]
        return {"n": len(v), "p50": _pct(v, 0.5), "p95": _pct(v, 0.95), "max": max(v) if v else None}

    return {
        "alerts": len(rows),
        "spoken": len(done),
        "failed": sum(1 for r in rows if not r["ok"]),
        "skipped_stale": sum(1 for r in rows if r["path"] == "skipped"),
        "raised_to_page_ms": summary(rows, "age_ms"),
        "waiting_for_quiet_ms": summary(rows, "queue_ms"),
        "ask_to_first_words_ms": summary(done, "reply_ms"),
        "raised_to_first_words_ms": summary(done, "total_ms"),
        "by_channel": {c: sum(1 for r in rows if r["channel"] == c) for c in ("sse", "poll")},
        "by_path": {p: sum(1 for r in rows if r["path"] == p) for p in ("voice", "text", "local", "skipped")},
        "note": "Clocks: age_ms uses the server clock; the other stages use the page clock. Network time between them is not counted.",
    }


# ─── phone test: do real GPS fixes reach the server, and how fast? ──────────
_spike_fixes: collections.deque = collections.deque(maxlen=2000)


class SpikeFix(BaseModel):
    lat: float
    lng: float
    acc: float | None = None
    speed: float | None = None
    bearing: float | None = None
    t: int | None = None  # when the phone's GPS made the fix (ms since 1970, phone clock)
    sent: int | None = None  # when the app sent it (phone clock)


@app.post("/api/spike/fix")
async def spike_fix(f: SpikeFix) -> dict:
    row = f.model_dump()
    row["got"] = int(time.time() * 1000)
    _spike_fixes.append(row)
    return {"ok": True}


@app.get("/api/spike/fixes")
async def spike_fixes(limit: int = 50) -> dict:
    rows = list(_spike_fixes)
    gaps = [b["got"] - a["got"] for a, b in zip(rows, rows[1:])]
    # Phone and server clocks differ, so only gaps between arrivals are trustworthy here.
    return {
        "count": len(rows),
        "longest_gap_between_arrivals_ms": max(gaps) if gaps else None,
        "last": rows[-max(1, min(limit, 500)):],
    }


_fleet_cache: dict[int, tuple[float, dict]] = {}
FLEET_CACHE_S = 30.0


@app.get("/api/fleet")
def fleet(days: int = 7) -> dict:
    """The fleet dashboard numbers. The page asks every 2 s; the database is asked at most every
    30 s (a free serverless database sleeps when idle, and a forgotten tab must not keep it up)."""
    days = max(1, min(days, 90))
    hit = _fleet_cache.get(days)
    if hit and time.time() - hit[0] < FLEET_CACHE_S:
        return hit[1]
    out = {**store.fleet_stats(days), "events": store.recent_events(25)}
    _fleet_cache[days] = (time.time(), out)
    return out


# ─── destinations ─────────────────────────────────────────────────────────


@app.get("/api/places")
def places_search(q: str = "", lang: str = "en", truck: str | None = None, limit: int = 6) -> dict:
    """Search for a destination by name. Built-in places first, then OpenStreetMap."""
    near = None
    if truck and truck in store.trucks:
        near = store.trucks[truck].position()
    if not q.strip():
        return {"places": [p.as_dict(lang) for p in places.suggest(near, max(1, min(limit, 10)))], "suggested": True}
    found = places.search(q.strip()[:120], lang, max(1, min(limit, 10)), near)
    return {"places": [p.as_dict(lang) for p in found]}


class DestinationBody(BaseModel):
    q: str | None = Field(default=None, max_length=120)  # a name to look up, or
    name: str | None = Field(default=None, max_length=120)  # a place the page already has
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    lang: str = Field(default="en", max_length=8)


@app.post("/api/trucks/{truck_id}/destination")
def set_destination(truck_id: str, body: DestinationBody) -> dict:
    """Send a truck to a new destination, before a trip, during one, or after arriving."""
    _truck(truck_id)
    if body.lat is not None and body.lng is not None:
        place = places.Place(body.name or "Chosen place", body.lat, body.lng)
    elif body.q:
        place = places.best(body.q.strip(), body.lang, store.trucks[truck_id].position())
        if place is None:
            raise HTTPException(404, "no such place")
    else:
        raise HTTPException(422, "give a place name (q) or coordinates")
    result = store.set_destination(truck_id, place)
    return {"result": result, "truck": store.truck_view(truck_id, after_alert=10**9)}


@app.get("/api/trucks/{truck_id}/routes")
def route_options(truck_id: str) -> dict:
    """Route choices for a trip that has not started: the fastest legal route and up to two
    alternatives, each with time, distance, main roads and the reports along it."""
    _truck(truck_id)
    return store.route_options(truck_id)


class ChooseBody(BaseModel):
    index: int


@app.post("/api/trucks/{truck_id}/route")
def choose_route(truck_id: str, body: ChooseBody) -> dict:
    """Pick one of the offered routes before starting."""
    _truck(truck_id)
    out = store.choose_route(truck_id, body.index)
    if not out.get("ok"):
        raise HTTPException(409, out.get("reason", "cannot choose"))
    return out


# ─── shared hazard knowledge: retrieval and votes ───────────────────────


@app.get("/api/reports")
async def reports(truck: str = "T2", q: str = "", kind: str | None = None, route_only: bool = False, limit: int = 8) -> dict:
    """The knowledge base as the co-pilot sees it: ranked reports for a truck and question."""
    _truck(truck)
    return {"hits": [h.as_dict() for h in retrieve(store, truck, q[:300], kind, route_only, max(1, min(limit, 25)))]}


class VoteBody(BaseModel):
    truck_id: str | None = None
    still_there: bool


@app.post("/api/reports/{rid}/vote")
async def vote(rid: str, body: VoteBody) -> dict:
    r = store.vote(rid, act_as(body.truck_id), body.still_there)
    if r is None:
        raise HTTPException(404, "unknown report")
    return r.as_dict()


# ─── street-photo signs (Mapillary): unverified until someone confirms ──────


@app.get("/api/signs/status")
def signs_status() -> dict:
    """Is the sign check on, how much it has fetched, today's budget, the last error."""
    return store.signs.status()


@app.get("/api/signs")
def signs_list() -> dict:
    """For the fleet desk: each unverified sign on a truck's route (or one of its route choices)
    once, with the trucks it concerns, plus how each truck's check is going and the latest
    decisions."""
    with store.lock:
        trucks, found = {}, {}
        for tid, lt in store.trucks.items():
            routes = [lt.route] if lt.route else []
            routes += [o for o in lt.options if o is not lt.route]
            mine = set()
            for i, rt in enumerate(routes):
                for s, k in store.signs.unverified_on_route(rt, lt.km if i == 0 else 0.0):
                    if s.id in mine:
                        continue
                    mine.add(s.id)
                    item = found.setdefault(s.id, {**s.as_dict(), "on": []})
                    item["on"].append({"truck": tid, "km": round(k, 1), "current": i == 0})
            trucks[tid] = {
                "count": len(mine),
                "state": store.signs.route_state(lt.route),
                "explained": store.signs.explained_count(lt.route),
            }
        items = sorted(found.values(), key=lambda x: min(o["km"] for o in x["on"]))
        decided = sorted((s for s in store.signs.signs.values() if s.status != "unverified"), key=lambda s: -s.decided_at)[:20]
        return {"signs": items, "trucks": trucks, "decided": [s.as_dict() for s in decided], "status": store.signs.status()}


class SignDecision(BaseModel):
    by: str | None = Field(default=None, max_length=16)  # a truck id, or "fleet"
    value: float | None = None
    reason: str = Field(default="", max_length=200)


@app.post("/api/signs/{sid}/confirm")
def sign_confirm(sid: str, body: SignDecision) -> dict:
    out = store.signs.confirm(sid, act_as(body.by), body.value)
    if not out["ok"] and out["reason"] == "unknown_sign":
        raise HTTPException(404, "unknown sign")
    return out


@app.post("/api/signs/{sid}/dismiss")
def sign_dismiss(sid: str, body: SignDecision) -> dict:
    out = store.signs.dismiss(sid, act_as(body.by), body.reason)
    if not out["ok"] and out["reason"] == "unknown_sign":
        raise HTTPException(404, "unknown sign")
    return out


@app.post("/api/signs/{sid}/reopen")
def sign_reopen(sid: str, body: SignDecision) -> dict:
    return store.signs.reopen(sid, body.by)


@app.get("/api/signs/{sid}/photo")
def sign_photo(sid: str) -> dict:
    """The street photo that shows the sign: a fresh Mapillary thumbnail link, as JSON (the page
    must send its sign-in, which a plain ``<img src>`` cannot)."""
    try:
        url = store.signs.photo_url(sid)
    except Exception:
        url = None
    if not url or not url.startswith("https://"):
        raise HTTPException(404, "no photo available")
    return {"url": url}


# ─── food stops (app/food.py): cheap, good places a truck can stop at ──────


@app.get("/api/food/status")
def food_status() -> dict:
    """How many places are loaded (and from which OpenStreetMap download), and what drivers added."""
    return store.food.status()


@app.get("/api/trucks/{truck_id}/food")
def truck_food(truck_id: str, at: str | None = Query(default=None, max_length=5), limit: int = Query(default=12, ge=1, le=40)) -> dict:
    """The food stops ahead on this truck's route (or its planned route), with the pick for the
    next meal. ``at`` ("13:00") pins the time of day, for trying it at another hour."""
    _truck(truck_id)
    with store.lock:
        lt = store.trucks[truck_id]
        driving = lt.status in ("driving", "paused", "held")
        plan = store.food.plan(lt.route, lt.km if driving else 0.0, truck_id, at=at, limit=limit)
    return {**plan, "status": store.food.status(), "visits": store.food.visits(truck_id, limit=5)}


@app.get("/api/food")
def food_fleet(at: str | None = Query(default=None, max_length=5)) -> dict:
    """For the fleet desk: each truck's next meal stop and the good stops on its route, where
    the trucks stopped to eat (and for how long), and what drivers said about places."""
    trucks = {}
    with store.lock:
        for tid, lt in store.trucks.items():
            driving = lt.status in ("driving", "paused", "held")
            plan = store.food.plan(lt.route, lt.km if driving else 0.0, tid, at=at, limit=6)
            trucks[tid] = {"status": lt.status, "diet": plan["diet"], "meal": plan["meal"], "stops": plan["stops"], "good": plan["count"],
                           "driver": lt.truck.driver}
    return {"trucks": trucks, "visits": store.food.visits(limit=30), "rated": store.food.rated_places(), "status": store.food.status()}


class FoodRating(BaseModel):
    truck_id: str | None = Field(default=None, max_length=16)
    stars: int | None = Field(default=None, ge=1, le=5)
    price_inr: int | None = Field(default=None, ge=10, le=1500)
    parking: bool | None = None
    veg_only: bool | None = None
    text: str = Field(default="", max_length=200)
    client_ref: str | None = Field(default=None, max_length=64)


@app.post("/api/food/{place_id}/rate")
def food_rate(place_id: str, body: FoodRating) -> dict:
    """A driver's tap rating (stars, meal price, parking) for a place. Safe to retry with the same client_ref."""
    out = store.food.rate(place_id, act_as(body.truck_id), body.stars, body.price_inr, body.parking, body.veg_only, body.text, body.client_ref)
    if not out["ok"] and out["reason"] == "unknown_place":
        raise HTTPException(404, "unknown place")
    if not out["ok"]:
        raise HTTPException(422, out["reason"])
    return out


class FoodPlaceBody(BaseModel):
    truck_id: str = Field(max_length=16)
    name: str = Field(default="", max_length=80)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    kind: str = Field(default="dhaba", max_length=16)
    stars: int | None = Field(default=None, ge=1, le=5)
    price_inr: int | None = Field(default=None, ge=10, le=1500)
    client_ref: str | None = Field(default=None, max_length=64)


@app.post("/api/food/places")
def food_add(body: FoodPlaceBody) -> dict:
    """A driver adds a place to eat the map does not have, at the truck (or the given point)."""
    _truck(body.truck_id)
    with store.lock:
        lat, lng = (body.lat, body.lng) if body.lat is not None and body.lng is not None else store.trucks[body.truck_id].position()
    p, created = store.food.add_place(body.truck_id, lat, lng, body.name, body.kind, client_ref=body.client_ref)
    if body.stars or body.price_inr:
        store.food.rate(p.id, body.truck_id, body.stars, body.price_inr, client_ref=f"{body.client_ref}:r" if body.client_ref else None)
    return {"ok": True, "created": created, "place": store.food.place_dict(p)}


class FoodPref(BaseModel):
    diet: str = Field(pattern="^(any|veg|nonveg)$")


@app.post("/api/trucks/{truck_id}/food/pref")
def food_pref(truck_id: str, body: FoodPref) -> dict:
    _truck(truck_id)
    return {"ok": True, "diet": store.food.set_pref(truck_id, body.diet)}


# ─── trip controls ────────────────────────────────────────────────────────


class PauseBody(BaseModel):
    paused: bool


class FixBody(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    t: int | None = None  # the phone's GPS time, milliseconds since 1970
    acc: float | None = None  # metres
    speed: float | None = None  # metres per second
    bearing: float | None = None  # degrees


@app.post("/api/trucks/{truck_id}/fix")
def post_fix(truck_id: str, body: FixBody) -> dict:
    """One GPS fix from a phone. Moves the truck, raises alerts, reroutes if it left the route."""
    _truck(truck_id)
    return store.ingest_fix(truck_id, body.model_dump())


@app.post("/api/trucks/{truck_id}/fixes")
def post_fixes(truck_id: str, body: list[FixBody] = Body(max_length=600)) -> dict:
    """Fixes the phone saved while it had no signal, oldest first. Each is processed in order."""
    _truck(truck_id)
    last: dict = {}
    n_ok = 0
    for f in sorted(body, key=lambda x: x.t or 0):
        last = store.ingest_fix(truck_id, f.model_dump())
        n_ok += 1 if last.get("accepted") else 0
    return {"received": len(body), "accepted": n_ok, "last": last}


@app.post("/api/trucks/{truck_id}/start")
async def start(truck_id: str) -> dict:
    _truck(truck_id)
    store.start_trip(truck_id)
    return store.truck_view(truck_id, after_alert=10**9)


@app.post("/api/trucks/{truck_id}/pause")
async def pause(truck_id: str, body: PauseBody) -> dict:
    _truck(truck_id)
    store.pause(truck_id, body.paused)
    return store.truck_view(truck_id, after_alert=10**9)


@app.post("/api/trucks/{truck_id}/stop")
async def stop(truck_id: str) -> dict:
    """End navigation before arriving: the truck waits where it is, ready to start again."""
    _truck(truck_id)
    out = store.stop_trip(truck_id)
    return {**out, "truck": store.truck_view(truck_id, after_alert=10**9)}


@app.post("/api/reset")
async def reset() -> dict:
    store.reset_reports()
    _fleet_cache.clear()
    _chats.clear()
    _alert_metrics.clear()
    return {"ok": True}


class SimBody(BaseModel):
    factor: float


@app.post("/api/sim")
async def sim(body: SimBody) -> dict:
    store.sim_factor = max(1.0, min(body.factor, 200.0))
    return {"sim_factor": store.sim_factor}


def _truck(truck_id: str) -> None:
    own_truck(truck_id)
    if truck_id not in store.trucks:
        raise HTTPException(404, "unknown truck")


def _role(asked: str, truck_id: str) -> str:
    """Who a conversation is with. Only the owner may talk to the fleet assistant, which knows
    about every truck; a driver's phone always gets the driver co-pilot, for its own truck."""
    own_truck(truck_id)
    return "manager" if asked == "manager" and authmod.current().is_owner else "driver"


# ─── text mode: the same co-pilot, without Voqalize ──────────────────────


class ChatBody(BaseModel):
    session: str = Field(max_length=64)
    role: str = Field(default="driver", max_length=16)
    truck_id: str = Field(default="T2", max_length=16)
    lang: str | None = Field(default=None, max_length=8)
    text: str = Field(default="", max_length=1000)
    greet: bool = False
    heard_lang: str | None = Field(default=None, max_length=16)  # the recogniser's language tag, when the page has one


@app.post("/api/chat")
async def chat(body: ChatBody) -> dict:
    role = _role(body.role, body.truck_id)
    now = time.time()
    for k in [k for k, (_, ts) in _chats.items() if now - ts > 3600]:
        _chats.pop(k, None)
    # The sign-in is part of the key, so nobody can join another person's conversation.
    key = f"{authmod.current().sid}:{body.session}:{role}:{body.truck_id}"
    if key not in _chats or body.greet:
        while len(_chats) >= MAX_CHATS:
            _chats.pop(min(_chats, key=lambda k: _chats[k][1]))
        _chats[key] = (CoPilot(store, role, body.truck_id, body.lang), now)
    cp, _ = _chats[key]
    _chats[key] = (cp, now)
    reply = cp.greet() if body.greet else await understand.respond(cp, body.text, body.heard_lang or "")
    return {
        "text": reply.text,
        "lang": reply.lang,
        "intent": reply.intent,
        "actions": [action_json(a) for a in reply.actions],
        "understood": reply.understood,
        "via": reply.via,
    }


# ─── music for the road (app/music.py): picks open in the driver's own music app ────


class MusicPrefsBody(BaseModel):
    prefs: dict = Field(default_factory=dict)


class MusicSayBody(BaseModel):
    text: str = Field("", max_length=300)


class MusicFeedback(BaseModel):
    station: str = Field(..., max_length=80)
    kind: str = Field(..., pattern="^(played|like|dislike|skip)$")


def _music_truck(truck_id: str) -> str:
    own_truck(truck_id)
    if truck_id not in store.trucks:
        raise HTTPException(404, "no such truck")
    return truck_id


@app.get("/api/music/catalogue")
def music_catalogue(lang: str = "en") -> dict:
    return {"stations": [s.as_dict(lang) for s in music.CATALOGUE], "providers": {k: v["name"] for k, v in music.PROVIDERS.items()},
            "langs": list(music.MUSIC_LANGS), "genres": list(music.GENRES), "eras": list(music.ERAS), "moods": list(music.MOODS)}


@app.get("/api/music/{truck_id}")
def music_for(truck_id: str, lang: str = "en", hour: int | None = Query(None, ge=0, le=23), tired: bool = False) -> dict:
    """What to play now for this driver. While the truck moves there is one pick (no list to
    read at the wheel); stopped, a few. ``hour`` is the phone's local hour (default: India time)."""
    tid = _music_truck(truck_id)
    L = lang if lang in ("en", "hi", "ta", "kn") else "en"
    ctx = music.trip_context(store, tid, L, hour=hour, tired=tired)
    prefs = store.music.prefs(tid)
    provider = prefs.get("provider") or music.DEFAULT_PROVIDER
    picks = store.music.suggest(tid, ctx, n=1 if ctx.moving else 5)
    return {"prefs": prefs, "moving": ctx.moving, "hour": ctx.hour, "night": ctx.night,
            "picks": [p.as_dict(L, provider) for p in picks], "providers": {k: v["name"] for k, v in music.PROVIDERS.items()},
            "packages": {k: v["package"] for k, v in music.PROVIDERS.items()}}


@app.put("/api/music/{truck_id}/prefs")
def music_set_prefs(truck_id: str, body: MusicPrefsBody) -> dict:
    tid = _music_truck(truck_id)
    if store.trucks[tid].status == "driving":
        raise HTTPException(409, "set music while stopped")
    return {"prefs": store.music.save_prefs(tid, body.prefs)}


@app.post("/api/music/{truck_id}/prefs/say")
def music_say_prefs(truck_id: str, body: MusicSayBody) -> dict:
    """ "I like old Tamil songs, no devotional", typed or spoken, read into the prefs."""
    tid = _music_truck(truck_id)
    prefs, changed = store.music.learn(tid, body.text)
    return {"prefs": prefs, "changed": changed}


@app.post("/api/music/{truck_id}/feedback")
def music_feedback(truck_id: str, body: MusicFeedback) -> dict:
    tid = _music_truck(truck_id)
    if not store.music.known(body.station):
        raise HTTPException(400, "unknown station")
    store.music.log(tid, body.station, body.kind)
    return {"ok": True}


@app.get("/api/understanding")
async def understanding_status() -> dict:
    """Which free language models are set up, and how they are doing (calls, failures,
    free-quota use, last error). With none, every turn is answered by the keyword rules."""
    return {"enabled": llm.enabled(), "mode": os.environ.get("LLM_MODE", "assist"), "providers": llm.status()}


# ─── voice mode: mint a Voqalize session ─────────────────────────────────


class VoiceStartBody(BaseModel):
    role: str = Field(default="driver", max_length=16)
    truck_id: str = Field(default="T2", max_length=16)
    lang: str | None = Field(default=None, max_length=8)


# Voice sessions use the owner's Voqalize credit: a ceiling for the whole server, whoever asks.
VOICE_PER_DAY = int(os.environ.get("VOICE_PER_DAY", "300"))


def _voice_key() -> str | None:
    return os.environ.get("VOQALIZE_SECRET_KEY") or os.environ.get("VOQALIZE_AGENT_SECRET")


@app.get("/api/voice/status")
async def voice_status() -> dict:
    return {"enabled": bool(os.environ.get("VOQALIZE_AGENT_ID") and _voice_key())}


@app.post("/api/voice/start")
async def voice_start(body: VoiceStartBody) -> JSONResponse:
    agent_id = os.environ.get("VOQALIZE_AGENT_ID")
    key = _voice_key()
    if not agent_id or not key:
        raise HTTPException(503, "Voice is not configured on this server (VOQALIZE_AGENT_ID / VOQALIZE_SECRET_KEY).")
    role = _role(body.role, body.truck_id)
    if not auth.limits.allow(("voice-day",), VOICE_PER_DAY, 86400):
        raise HTTPException(429, "today's voice calls are used up; typing still works")
    # Voqalize passes ``init`` to the brain as given here, so the page cannot change the role or truck.
    init = {"role": role, "truck_id": body.truck_id, "lang": body.lang or ""}
    payload = {
        "agent_id": agent_id,
        "init": init,
        "display_name": f"{role} {body.truck_id if role == 'driver' else ''}".strip(),
        "config": {"redial": {"enabled": False}},
    }
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post(CONNECT_URL, json=payload, headers={"Authorization": f"Bearer {key}"})
    try:
        data = r.json()
    except ValueError:
        logger.warning("voice: Voqalize answered {} without JSON", r.status_code)
        data = {"error": "the voice service gave no usable answer"}
    return JSONResponse(data, status_code=r.status_code)


# ─── the brain, inbound ───────────────────────────────────────────────────


class _WsChannel:
    def __init__(self, ws: WebSocket) -> None:
        self._ws = ws

    async def send(self, data: bytes) -> None:
        await self._ws.send_bytes(data)

    async def recv(self) -> bytes:
        return await self._ws.receive_bytes()


@app.websocket("/brain")
async def brain_socket(websocket: WebSocket, session_id: str = Query(...)) -> None:
    await websocket.accept()
    token = websocket.headers.get("Authorization")
    try:
        await run_session(
            _WsChannel(websocket),
            brain=lambda: CoPilotBrain(store),
            session_id=session_id,
            token=token,
            expect_agent=os.environ.get("VOQALIZE_AGENT_ID") or None,
            allow_unverified=os.environ.get("VOQALIZE_ALLOW_UNVERIFIED") == "1" and not authmod.hosted(),
        )
    except SessionRejected:
        logger.warning("brain: rejected session {}", session_id)
        await websocket.close(code=4000)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("brain: session {} failed", session_id)
        with contextlib.suppress(Exception):
            await websocket.close(code=1011)
    else:
        with contextlib.suppress(Exception):
            await websocket.close()


@app.get("/healthz")
async def healthz() -> dict:
    return {
        "ok": True,
        "version": VERSION,
        "id": uuid.uuid4().hex[:4],
        "roads": geo.DATASET,
        "roads_meta": {k: geo.DATASET_META.get(k) for k in ("source", "fetched", "regions", "edges")} if geo.DATASET != "demo" else {},
        "trucks": sorted(geo.TRUCKS),
        "database": store.db.kind,
        "live": live.kind,
        "sign_check": "on" if store.signs.enabled else "off",
        "fuel_photo_reader": "on" if llm.vision_enabled() else "off",
        "photo_checks": "on" if identity.enabled else "off",
        "food_places": len(store.food.places),
    }


@app.get("/favicon.ico")
async def favicon() -> RedirectResponse:
    return RedirectResponse("/static/favicon.svg")
