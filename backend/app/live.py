"""Live state that is not history: where each truck is right now, the alerts being pushed to
phones, and the trip each truck is on.

With ``REDIS_URL`` this lives in Redis, so it survives a server restart and is shared by
several server instances (alerts reach a phone whichever instance it is connected to).
Without it, the same interface runs in this process's memory: fine for one server, lost on
restart.

Free Redis (Upstash) counts commands, so positions are written at most every 5 seconds per
truck and trips every 15 seconds. Alerts are written when they happen.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any, AsyncIterator

from loguru import logger

POSITION_TTL_S = 60
TRIP_TTL_S = 6 * 3600
ALERTLOG_TTL_S = 600
POSITION_EVERY_S = 5.0
TRIP_EVERY_S = 15.0
P = "saathi:"


class Live:
    kind = "memory"

    def __init__(self) -> None:
        self._pos: dict[str, tuple[float, dict]] = {}
        self._trips: dict[str, tuple[float, dict]] = {}
        self._log: dict[str, list[dict]] = {}
        self._subs: dict[str, set[asyncio.Queue]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._last_pos_write: dict[str, float] = {}
        self._last_trip_write: dict[str, float] = {}
        self._lock = threading.Lock()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    # ─── positions ────────────────────────────────────────────────────

    def set_position(self, truck_id: str, live: dict, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_pos_write.get(truck_id, 0.0) < POSITION_EVERY_S:
            return
        self._last_pos_write[truck_id] = now
        self._put_position(truck_id, {k: live[k] for k in ("lat", "lng", "ts", "acc", "speed", "bearing") if k in live})

    def _put_position(self, truck_id: str, pos: dict) -> None:
        with self._lock:
            self._pos[truck_id] = (time.time() + POSITION_TTL_S, pos)

    def positions(self) -> dict[str, dict]:
        """Trucks that reported in the last minute."""
        with self._lock:
            now = time.time()
            return {t: p for t, (exp, p) in self._pos.items() if exp > now}

    def position(self, truck_id: str) -> dict | None:
        return self.positions().get(truck_id)

    # ─── trips ────────────────────────────────────────────────────────

    def save_trip(self, truck_id: str, state: dict, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_trip_write.get(truck_id, 0.0) < TRIP_EVERY_S:
            return
        self._last_trip_write[truck_id] = now
        self._put_trip(truck_id, state)

    def _put_trip(self, truck_id: str, state: dict) -> None:
        with self._lock:
            self._trips[truck_id] = (time.time() + TRIP_TTL_S, state)

    def load_trip(self, truck_id: str) -> dict | None:
        with self._lock:
            v = self._trips.get(truck_id)
            return v[1] if v and v[0] > time.time() else None

    def clear_trip(self, truck_id: str) -> None:
        self._last_trip_write.pop(truck_id, None)
        with self._lock:
            self._trips.pop(truck_id, None)

    # ─── alerts ───────────────────────────────────────────────────────

    def publish_alert(self, truck_id: str, alert: dict) -> None:
        """Called from any thread when an alert is raised."""
        with self._lock:
            log = self._log.setdefault(truck_id, [])
            log.append(alert)
            del log[:-30]
        self._deliver_local(truck_id, alert)

    def _deliver_local(self, truck_id: str, alert: dict) -> None:
        if self._loop is None:
            return
        for q in list(self._subs.get(truck_id, ())):
            self._loop.call_soon_threadsafe(q.put_nowait, alert)

    def recent_alerts(self, truck_id: str, after: int = 0) -> list[dict]:
        """Alerts raised in the last minute with a number above ``after`` (for a reconnecting page)."""
        with self._lock:
            out = [a for a in self._log.get(truck_id, []) if a["seq"] > after and time.time() - a["ts"] < 60]
        return out

    async def stream(self, truck_id: str) -> AsyncIterator[dict | None]:
        """Alerts as they happen; ``None`` every 15 seconds (a keep-alive tick)."""
        q: asyncio.Queue = asyncio.Queue()
        self._subs.setdefault(truck_id, set()).add(q)
        try:
            while True:
                try:
                    yield await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield None
        finally:
            self._subs.get(truck_id, set()).discard(q)

    def ping(self) -> bool:
        return True


class RedisLive(Live):
    kind = "redis"

    def __init__(self, url: str) -> None:
        super().__init__()
        import redis
        import redis.asyncio as aredis

        self.url = url
        self.r = redis.Redis.from_url(url, decode_responses=True, socket_timeout=3, socket_connect_timeout=3, health_check_interval=30)
        self._aredis = aredis
        self.r.ping()
        logger.info("live state: Redis")

    def _safe(self, what: str, fn, default=None):
        try:
            return fn()
        except Exception as exc:  # Redis being down must never stop a truck being tracked
            logger.warning("redis {} failed: {}", what, exc)
            return default

    def _put_position(self, truck_id: str, pos: dict) -> None:
        def go() -> None:
            pipe = self.r.pipeline()
            pipe.set(f"{P}pos:{truck_id}", json.dumps(pos), ex=POSITION_TTL_S)
            pipe.geoadd(f"{P}geo", (pos["lng"], pos["lat"], truck_id))
            pipe.execute()

        self._safe("position", go)

    def positions(self) -> dict[str, dict]:
        def go() -> dict:
            members = self.r.zrange(f"{P}geo", 0, -1)
            if not members:
                return {}
            vals = self.r.mget([f"{P}pos:{m}" for m in members])
            stale = [m for m, v in zip(members, vals) if v is None]
            if stale:
                self.r.zrem(f"{P}geo", *stale)  # trucks that stopped reporting drop off
            return {m: json.loads(v) for m, v in zip(members, vals) if v is not None}

        return self._safe("positions", go, {})

    def nearby(self, lat: float, lng: float, radius_km: float) -> list[str]:
        """Trucks within ``radius_km`` of a point (a Redis geo query)."""
        res = self._safe("geosearch", lambda: self.r.geosearch(f"{P}geo", longitude=lng, latitude=lat, radius=radius_km, unit="km", sort="ASC"), [])
        live = self.positions()
        return [t for t in res if t in live]

    def _put_trip(self, truck_id: str, state: dict) -> None:
        self._safe("save_trip", lambda: self.r.set(f"{P}trip:{truck_id}", json.dumps(state), ex=TRIP_TTL_S))

    def load_trip(self, truck_id: str) -> dict | None:
        raw = self._safe("load_trip", lambda: self.r.get(f"{P}trip:{truck_id}"))
        return json.loads(raw) if raw else None

    def clear_trip(self, truck_id: str) -> None:
        self._last_trip_write.pop(truck_id, None)
        self._safe("clear_trip", lambda: self.r.delete(f"{P}trip:{truck_id}"))

    def publish_alert(self, truck_id: str, alert: dict) -> None:
        def go() -> None:
            body = json.dumps(alert)
            pipe = self.r.pipeline()
            pipe.rpush(f"{P}alertlog:{truck_id}", body)
            pipe.ltrim(f"{P}alertlog:{truck_id}", -30, -1)
            pipe.expire(f"{P}alertlog:{truck_id}", ALERTLOG_TTL_S)
            pipe.publish(f"{P}alerts:{truck_id}", body)
            pipe.execute()

        if self._safe("publish_alert", go, "failed") == "failed":
            self._deliver_local(truck_id, alert)  # still reach pages on this instance

    def recent_alerts(self, truck_id: str, after: int = 0) -> list[dict]:
        rows = self._safe("alertlog", lambda: self.r.lrange(f"{P}alertlog:{truck_id}", 0, -1), [])
        out = [json.loads(x) for x in rows]
        return [a for a in out if a["seq"] > after and time.time() - a["ts"] < 60]

    async def stream(self, truck_id: str) -> AsyncIterator[dict | None]:
        client = self._aredis.Redis.from_url(self.url, decode_responses=True)
        ps = client.pubsub()
        await ps.subscribe(f"{P}alerts:{truck_id}")
        try:
            while True:
                msg = await ps.get_message(ignore_subscribe_messages=True, timeout=15)
                yield json.loads(msg["data"]) if msg else None
        finally:
            try:
                await ps.unsubscribe()
                await ps.aclose()
                await client.aclose()
            except Exception:
                pass

    def ping(self) -> bool:
        return bool(self._safe("ping", self.r.ping, False))


def connect(url: str | None = None) -> Live:
    import os

    url = url or os.environ.get("REDIS_URL")
    if url:
        try:
            return RedisLive(url)
        except Exception as exc:
            logger.warning("Redis not reachable ({}); keeping live state in memory", exc)
    return Live()
