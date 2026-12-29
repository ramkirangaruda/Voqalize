"""HTTP endpoints for the owner's stop and advice alerts (app/watch.py, app/owner.py).
Owner only: none of them is on the driver list in app/auth.py.

  GET  /api/owner/stream            server-sent events: each notice the moment it is raised
  GET  /api/owner/notices?after=N   notices, newest first (the page's backup poll)
  GET  /api/owner/stops             stops during trips, newest first (?truck=T2&days=7)
  POST /api/owner/stops/{id}/review {"verdict": "ok" | "explained" | "follow_up", "note": ""}
  GET  /api/owner/advice            advice given to drivers and whether it was followed
  GET  /api/owner/summary           per-truck counts for the last days
  GET  /api/owner/rules             the owner's rules, with their ranges
  PUT  /api/owner/rules             change some of them
  GET  /api/owner/status            place lookups, phone push
"""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .auth import current
from .owner import OWNER_CHANNEL

router = APIRouter(prefix="/api/owner")
_ctx: dict = {}


def setup(store, live, auth) -> APIRouter:
    _ctx["store"], _ctx["live"], _ctx["auth"] = store, live, auth
    return router


def _watch():
    return _ctx["store"].watch


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.get("/stream")
async def owner_stream(after: int = 0) -> StreamingResponse:
    live, me = _ctx["live"], current()

    async def gen():
        yield "retry: 2000\n\n"
        seen = after
        events = live.stream(OWNER_CHANNEL)
        pending = asyncio.ensure_future(events.__anext__())
        for n in await asyncio.to_thread(live.recent_alerts, OWNER_CHANNEL, after):
            seen = max(seen, n["seq"])
            yield _sse("notice", n)
        try:
            while True:
                n = await pending
                if not _ctx["auth"].alive(me):
                    return
                pending = asyncio.ensure_future(events.__anext__())
                if n is None:
                    yield ": keep-alive\n\n"
                elif n["seq"] > seen:
                    seen = n["seq"]
                    yield _sse("notice", n)
        finally:
            pending.cancel()
            await events.aclose()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


@router.get("/notices")
def notices(after: int = 0, limit: int = 50) -> dict:
    return {"notices": _watch().owner.notices(after, max(1, min(limit, 200))), "now": time.time()}


@router.get("/stops")
def stops(truck: str | None = None, days: float = 7, limit: int = 50) -> dict:
    with _ctx["store"].lock:
        return {"stops": _watch().stops_view(truck, max(1, min(limit, 300)), max(0.1, min(days, 90)))}


class Review(BaseModel):
    verdict: str = Field(max_length=20)
    note: str = Field(default="", max_length=300)


@router.post("/stops/{stop_id}/review")
def review(stop_id: str, body: Review) -> dict:
    try:
        with _ctx["store"].lock:
            out = _watch().review(stop_id, body.verdict, body.note)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if out is None:
        raise HTTPException(404, "unknown stop")
    return out


@router.get("/advice")
def advice(truck: str | None = None, days: float = 7, limit: int = 50) -> dict:
    with _ctx["store"].lock:
        return {"advice": _watch().advice_view(truck, max(1, min(limit, 300)), max(0.1, min(days, 90)))}


@router.get("/summary")
def summary(days: float = 7) -> dict:
    with _ctx["store"].lock:
        return _watch().summary(max(0.1, min(days, 90)))


@router.get("/rules")
def get_rules() -> dict:
    return _watch().owner.rules_view()


@router.put("/rules")
def put_rules(body: dict) -> dict:
    with _ctx["store"].lock:
        _watch().owner.set_rules(body)
    return _watch().owner.rules_view()


@router.get("/status")
def status() -> dict:
    return _watch().status()
