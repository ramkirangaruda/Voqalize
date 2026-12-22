"""Keep a free-tier host from putting the server to sleep.

Render's free web services stop after 15 minutes without *inbound* traffic. The voice
brain dials *out* to the Cortex relay, which does not count, so with nobody on the pages
the server would sleep and voice calls would find no brain. This task requests the
server's own public ``/healthz`` every few minutes; the request goes out through the
host's front door and back in, so the host counts it as a visit.

Environment:

- ``KEEP_AWAKE``: ``1`` to turn it on (off by default, so a laptop never pings itself).
- ``KEEP_AWAKE_URL``: the public base URL; on Render ``RENDER_EXTERNAL_URL`` is used.
- ``KEEP_AWAKE_EVERY``: seconds between pings (default 600, below the 15 minute limit).

One always-on free service uses about 744 of the 750 free Render hours in a month, so
run only one service with this turned on. ``/healthz`` does not touch the database.
"""

from __future__ import annotations

import asyncio
import os

import httpx
from loguru import logger


def target() -> str | None:
    if os.environ.get("KEEP_AWAKE", "").strip().lower() not in ("1", "true", "yes", "on"):
        return None
    base = (os.environ.get("KEEP_AWAKE_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        logger.warning("keep-awake: KEEP_AWAKE is on but no KEEP_AWAKE_URL or RENDER_EXTERNAL_URL is set; not pinging")
        return None
    return base + "/healthz"


async def run(url: str) -> None:
    every = max(60.0, float(os.environ.get("KEEP_AWAKE_EVERY", "600")))
    logger.info("keep-awake: pinging {} every {:.0f} s", url, every)
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "highway-saathi-keep-awake"}) as client:
        while True:
            await asyncio.sleep(every)
            try:
                r = await client.get(url)
                if r.status_code != 200:
                    logger.warning("keep-awake: {} answered {}", url, r.status_code)
            except Exception as exc:  # noqa: BLE001 - a missed ping is harmless; try again next time
                logger.warning("keep-awake: ping failed: {}", exc)
