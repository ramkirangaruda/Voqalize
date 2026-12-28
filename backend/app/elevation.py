"""Height above sea level along a route, from free open elevation tiles.

The fuel estimate (``fuel.py``) needs to know how much a route climbs: lifting a loaded
truck up a ghat costs real diesel. The heights come from the **Terrain Tiles** open dataset
on AWS (``s3.amazonaws.com/elevation-tiles-prod``, Mapzen "terrarium" PNG tiles built from
SRTM, NED and other public sources). No key, no account, no cost.

Accuracy, honestly: in India the tiles come from SRTM (about 30 m spacing, a few metres of
vertical noise, and flyovers or cuttings are not in it). Read at zoom 11 (about 65 m a pixel
at Indian latitudes) and smoothed over a kilometre, it is good for "this route climbs about
600 m", not for the slope of one flyover. Small wiggles are ignored on purpose (see
``climb_descent``) so that noise does not add up to imaginary hills.

Tiles are cached in memory (a few dozen) and on disk (``ELEVATION_CACHE``, default
/tmp/saathi-elevation). If the tiles cannot be fetched, the caller gets ``None`` and the
estimate says it left the climb out. Set ``FUEL_ELEVATION=0`` to never fetch.
"""

from __future__ import annotations

import asyncio
import io
import math
import os
from array import array
from collections import OrderedDict
from pathlib import Path

import httpx
from loguru import logger

ZOOM = 11
TILE_URL = os.environ.get("ELEVATION_TILE_URL", "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png")
CACHE_DIR = Path(os.environ.get("ELEVATION_CACHE", "/tmp/saathi-elevation"))
MEM_TILES = 48
STEP_KM = 0.2  # one height sample every 200 m along the route

_mem: OrderedDict[tuple[int, int, int], array | None] = OrderedDict()


def enabled() -> bool:
    return os.environ.get("FUEL_ELEVATION", "1") != "0"


def _tile_xy(lat: float, lng: float, z: int = ZOOM) -> tuple[int, int, float, float]:
    """The tile holding a point, and the point's pixel inside it (0..256)."""
    n = 2**z
    x = (lng + 180.0) / 360.0 * n
    lat_r = math.radians(max(-85.0, min(85.0, lat)))
    y = (1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n
    tx, ty = int(x), int(y)
    return tx, ty, (x - tx) * 256.0, (y - ty) * 256.0


def _decode(png: bytes) -> array:
    """Terrarium PNG -> 256x256 heights in metres (height = R*256 + G + B/256 - 32768)."""
    from PIL import Image

    im = Image.open(io.BytesIO(png)).convert("RGB")
    raw = im.tobytes()
    out = array("f", [0.0]) * (256 * 256)
    for i in range(256 * 256):
        r, g, b = raw[3 * i], raw[3 * i + 1], raw[3 * i + 2]
        out[i] = r * 256.0 + g + b / 256.0 - 32768.0
    return out


async def _tile(client: httpx.AsyncClient, key: tuple[int, int, int]) -> array | None:
    if key in _mem:
        _mem.move_to_end(key)
        return _mem[key]
    z, x, y = key
    path = CACHE_DIR / f"{z}-{x}-{y}.png"
    png: bytes | None = None
    try:
        png = path.read_bytes()
    except OSError:
        pass
    if png is None:
        try:
            r = await client.get(TILE_URL.format(z=z, x=x, y=y))
            r.raise_for_status()
            png = r.content
            try:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                path.write_bytes(png)
            except OSError:
                pass
        except Exception as e:  # offline, blocked, or a missing tile
            logger.warning("elevation tile {} not available: {}", key, e)
            return None
    try:
        grid = await asyncio.to_thread(_decode, png)
    except Exception as e:
        logger.warning("elevation tile {} unreadable: {}", key, e)
        return None
    _mem[key] = grid
    while len(_mem) > MEM_TILES:
        _mem.popitem(last=False)
    return grid


def _sample(grid: array, px: float, py: float) -> float:
    """Bilinear height inside one tile (edges clamp to the tile)."""
    x0 = min(254, max(0, int(px)))
    y0 = min(254, max(0, int(py)))
    fx = min(1.0, max(0.0, px - x0))
    fy = min(1.0, max(0.0, py - y0))
    a = grid[y0 * 256 + x0]
    b = grid[y0 * 256 + x0 + 1]
    c = grid[(y0 + 1) * 256 + x0]
    d = grid[(y0 + 1) * 256 + x0 + 1]
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def resample(points: list[tuple[float, float]], cum_km: list[float], step_km: float = STEP_KM) -> list[tuple[float, float, float]]:
    """Points every ``step_km`` along a polyline: (km, lat, lng)."""
    if not points:
        return []
    if len(points) == 1 or not cum_km or cum_km[-1] <= 0:
        return [(0.0, points[0][0], points[0][1])]
    out = []
    total = cum_km[-1]
    n = max(1, int(total / step_km))
    j = 0
    for i in range(n + 1):
        k = min(total, i * step_km) if i < n else total
        while j < len(cum_km) - 2 and cum_km[j + 1] < k:
            j += 1
        seg = cum_km[j + 1] - cum_km[j]
        f = 0.0 if seg <= 0 else (k - cum_km[j]) / seg
        lat = points[j][0] + (points[j + 1][0] - points[j][0]) * f
        lng = points[j][1] + (points[j + 1][1] - points[j][1]) * f
        out.append((k, lat, lng))
    return out


async def profile(points: list[tuple[float, float]], cum_km: list[float], budget_s: float = 8.0) -> list[tuple[float, float]] | None:
    """Heights along a route: [(km, metres)], or None when the tiles could not be had in time."""
    if not enabled() or not points:
        return None
    samples = resample(points, cum_km)
    keys = sorted({(ZOOM, *_tile_xy(lat, lng)[:2]) for _, lat, lng in samples})
    if len(keys) > 400:  # a cross-country route: too many tiles for a free server in one go
        return None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(6.0, connect=3.0)) as c:
            sem = asyncio.Semaphore(8)

            async def one(k):
                async with sem:
                    return k, await _tile(c, k)

            got = dict(await asyncio.wait_for(asyncio.gather(*(one(k) for k in keys)), timeout=budget_s))
    except asyncio.TimeoutError:
        logger.warning("elevation: {} tiles not fetched within {} s", len(keys), budget_s)
        return None
    missing = sum(1 for v in got.values() if v is None)
    if missing > max(1, len(keys) // 10):
        return None
    out: list[tuple[float, float]] = []
    for k, lat, lng in samples:
        tx, ty, px, py = _tile_xy(lat, lng)
        grid = got.get((ZOOM, tx, ty))
        if grid is None:
            continue
        out.append((k, _sample(grid, px, py)))
    return out or None


def climb_descent(prof: list[tuple[float, float]], smooth_km: float = 1.0, deadband_m: float = 4.0) -> tuple[float, float]:
    """Total metres up and down along a height profile.

    The heights are first averaged over ``smooth_km`` (SRTM noise and roadside cuttings), then
    a change is only counted once it exceeds ``deadband_m`` from the last turning point, so
    small wiggles do not add up to hills that are not there."""
    if not prof or len(prof) < 2:
        return 0.0, 0.0
    step = max(1e-6, (prof[-1][0] - prof[0][0]) / max(1, len(prof) - 1))
    half = max(0, int(round(smooth_km / step / 2)))
    hs = [h for _, h in prof]
    sm = []
    for i in range(len(hs)):
        lo, hi = max(0, i - half), min(len(hs), i + half + 1)
        sm.append(sum(hs[lo:hi]) / (hi - lo))
    up = down = 0.0
    ref = sm[0]
    for h in sm[1:]:
        d = h - ref
        if d >= deadband_m:
            up += d
            ref = h
        elif d <= -deadband_m:
            down -= d
            ref = h
    return round(up, 1), round(down, 1)
