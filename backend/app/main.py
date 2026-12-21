"""The web app: pages, JSON API, the simulation loop, and the Voqalize brain.

Run it with ``uvicorn app.main:app`` from ``backend/``. Environment:

- ``VOQALIZE_AGENT_ID`` and ``VOQALIZE_SECRET_KEY``: let ``/api/voice/start`` mint
  voice sessions with ``sessions.connect``. Without them the pages run in text mode.
- ``VOQALIZE_CORTEX_URL`` and ``VOQALIZE_AGENT_SECRET``: run the brain over the
  Cortex relay from this same process (no public ``wss://`` route needed).
- Otherwise the brain is served inbound at ``/brain`` for an agent whose
  ``brain_url`` points here (``wss://<host>/brain``).
- ``LLM_API_KEY`` (or ``OPENAI_API_KEY``), ``LLM_BASE_URL``, ``LLM_MODEL``: optional
  language-model fallback for lines the keyword rules cannot place (words only).
- ``COPILOT_DB``: SQLite file for restrictions, events and trips (default in memory).
- ``SIM_FACTOR``: simulated seconds per real second (default 20).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query, WebSocket
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from voqalize.sdk import SessionRejected, run_session, serve

from . import geo
from .actions import action_json
from . import llm
from .brain import CoPilotBrain
from .copilot import CoPilot
from .retrieval import retrieve
from .store import Store

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
CONNECT_URL = os.environ.get("VOQALIZE_CONNECT_URL", "https://signal.voqalize.com/api/v1/sessions.connect")
VERSION = "0.3.0"

store = Store(sim_factor=float(os.environ.get("SIM_FACTOR", "20")))
# Text-mode conversations, by the page's session id. Small and short-lived.
_chats: dict[str, tuple[CoPilot, float]] = {}


async def _sim_loop() -> None:
    last = time.monotonic()
    while True:
        await asyncio.sleep(0.5)
        now = time.monotonic()
        store.tick(now - last)
        last = now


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
    tasks = [asyncio.create_task(_sim_loop())]
    if os.environ.get("VOQALIZE_CORTEX_URL") and os.environ.get("VOQALIZE_AGENT_SECRET"):
        tasks.append(asyncio.create_task(_cortex()))
    yield
    for t in tasks:
        t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await t


app = FastAPI(title="Highway Saathi", lifespan=lifespan)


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


app.mount("/static", StaticFiles(directory=FRONTEND / "static"), name="static")


# ─── read API ─────────────────────────────────────────────────────────────


@app.get("/api/graph")
async def graph() -> dict:
    return {**geo.graph_geojson(), "start": geo.START, "end": geo.END}


@app.get("/api/state")
async def state(truck: str | None = None, after: int = 0) -> dict:
    snap = store.snapshot()
    out = {"trucks": snap["trucks"], "restrictions": snap["restrictions"], "sim_factor": snap["sim_factor"]}
    if truck:
        if truck not in store.trucks:
            raise HTTPException(404, "unknown truck")
        out["me"] = store.truck_view(truck, after_alert=after)
    return out


@app.get("/api/fleet")
async def fleet(days: int = 7) -> dict:
    return {**store.fleet_stats(days), "events": store.recent_events(25)}


# ─── shared hazard knowledge: retrieval and votes ───────────────────────


@app.get("/api/reports")
async def reports(truck: str = "T2", q: str = "", kind: str | None = None, route_only: bool = False, limit: int = 8) -> dict:
    """The knowledge base as the co-pilot sees it: ranked reports for a truck and question."""
    _truck(truck)
    return {"hits": [h.as_dict() for h in retrieve(store, truck, q, kind, route_only, min(limit, 25))]}


class VoteBody(BaseModel):
    truck_id: str | None = None
    still_there: bool


@app.post("/api/reports/{rid}/vote")
async def vote(rid: str, body: VoteBody) -> dict:
    r = store.vote(rid, body.truck_id, body.still_there)
    if r is None:
        raise HTTPException(404, "unknown report")
    return r.as_dict()


# ─── trip controls ────────────────────────────────────────────────────────


class PauseBody(BaseModel):
    paused: bool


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


@app.post("/api/reset")
async def reset() -> dict:
    store.reset_reports()
    _chats.clear()
    return {"ok": True}


class SimBody(BaseModel):
    factor: float


@app.post("/api/sim")
async def sim(body: SimBody) -> dict:
    store.sim_factor = max(1.0, min(body.factor, 200.0))
    return {"sim_factor": store.sim_factor}


def _truck(truck_id: str) -> None:
    if truck_id not in store.trucks:
        raise HTTPException(404, "unknown truck")


# ─── text mode: the same co-pilot, without Voqalize ──────────────────────


class ChatBody(BaseModel):
    session: str
    role: str = "driver"
    truck_id: str = "T2"
    lang: str | None = None
    text: str = ""
    greet: bool = False


@app.post("/api/chat")
async def chat(body: ChatBody) -> dict:
    now = time.time()
    for k in [k for k, (_, ts) in _chats.items() if now - ts > 3600]:
        _chats.pop(k, None)
    key = f"{body.session}:{body.role}:{body.truck_id}"
    if key not in _chats or body.greet:
        _chats[key] = (CoPilot(store, body.role, body.truck_id, body.lang), now)
    cp, _ = _chats[key]
    _chats[key] = (cp, now)
    reply = cp.greet() if body.greet else cp.handle(body.text)
    if reply.intent == "fallback" and llm.enabled():
        said = await llm.answer(body.text, reply.lang, cp.role, cp.truck_id)
        if said:
            reply.text, reply.intent = said, "llm"
    return {
        "text": reply.text,
        "lang": reply.lang,
        "intent": reply.intent,
        "actions": [action_json(a) for a in reply.actions],
    }


# ─── voice mode: mint a Voqalize session ─────────────────────────────────


class VoiceStartBody(BaseModel):
    role: str = "driver"
    truck_id: str = "T2"
    lang: str | None = None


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
    role = "manager" if body.role == "manager" else "driver"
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
        data = {"error": r.text[:500]}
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
            allow_unverified=os.environ.get("VOQALIZE_ALLOW_UNVERIFIED") == "1",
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
    return {"ok": True, "version": VERSION, "id": uuid.uuid4().hex[:4]}


@app.get("/favicon.ico")
async def favicon() -> RedirectResponse:
    return RedirectResponse("/static/favicon.svg")
