"""A small reader for Mapbox Vector Tiles (the format Mapillary serves its map layers in).

Only what the sign check needs: layer names, feature ids, properties, and geometry as
longitude/latitude points. Written by hand (about a hundred lines of protobuf reading) so the
free 512 MB server does not need another library. Spec: github.com/mapbox/vector-tile-spec.
"""

from __future__ import annotations

import gzip
import math
import struct


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7


def _fields(buf: bytes):
    """Yield (field number, wire type, value) for one protobuf message. Length-delimited
    values come back as bytes; varints as int; fixed 32/64 as raw bytes."""
    i, n = 0, len(buf)
    while i < n:
        key, i = _varint(buf, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(buf, i)
        elif wt == 2:
            ln, i = _varint(buf, i)
            v, i = buf[i : i + ln], i + ln
        elif wt == 1:
            v, i = buf[i : i + 8], i + 8
        elif wt == 5:
            v, i = buf[i : i + 4], i + 4
        else:
            raise ValueError(f"unsupported wire type {wt}")
        yield num, wt, v


def _packed(buf: bytes) -> list[int]:
    out, i = [], 0
    while i < len(buf):
        v, i = _varint(buf, i)
        out.append(v)
    return out


def _zigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _value(buf: bytes):
    for num, wt, v in _fields(buf):
        if num == 1:
            return v.decode("utf-8", "replace")
        if num == 2:
            return struct.unpack("<f", v)[0]
        if num == 3:
            return struct.unpack("<d", v)[0]
        if num in (4, 5):
            return v if num == 5 or v < 1 << 63 else v - (1 << 64)
        if num == 6:
            return _zigzag(v)
        if num == 7:
            return bool(v)
    return None


def _geometry(cmds: list[int]) -> list[list[tuple[int, int]]]:
    """Decode the command stream into parts (a part is a list of tile-pixel points)."""
    parts: list[list[tuple[int, int]]] = []
    x = y = i = 0
    while i < len(cmds):
        cmd, count = cmds[i] & 7, cmds[i] >> 3
        i += 1
        if cmd == 7:  # ClosePath
            continue
        for _ in range(count):
            x += _zigzag(cmds[i])
            y += _zigzag(cmds[i + 1])
            i += 2
            if cmd == 1:  # MoveTo starts a new part
                parts.append([(x, y)])
            elif parts:  # LineTo
                parts[-1].append((x, y))
    return parts


def tile_to_lnglat(z: int, x: int, y: int, px: float, py: float, extent: int) -> tuple[float, float]:
    n = 2.0**z
    lng = (x + px / extent) / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + py / extent) / n))))
    return lng, lat


def lnglat_to_tile(lng: float, lat: float, z: int) -> tuple[int, int]:
    n = 2**z
    x = int((lng + 180.0) / 360.0 * n)
    r = math.radians(max(-85.0511, min(85.0511, lat)))
    y = int((1.0 - math.asinh(math.tan(r)) / math.pi) / 2.0 * n)
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def decode(data: bytes, z: int, x: int, y: int, layers: set[str] | None = None) -> dict[str, list[dict]]:
    """{layer name: [{"id", "props", "parts": [[(lat, lng), ...], ...]}]} for tile z/x/y."""
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    out: dict[str, list[dict]] = {}
    for num, _, layer_buf in _fields(data):
        if num != 3:
            continue
        name, keys, values, feats, extent = "", [], [], [], 4096
        for ln, _, lv in _fields(layer_buf):
            if ln == 1:
                name = lv.decode("utf-8", "replace")
            elif ln == 2:
                feats.append(lv)
            elif ln == 3:
                keys.append(lv.decode("utf-8", "replace"))
            elif ln == 4:
                values.append(_value(lv))
            elif ln == 5:
                extent = lv
        if layers is not None and name not in layers:
            continue
        rows = out.setdefault(name, [])
        for fb in feats:
            fid, tags, geom = None, [], []
            for fn, _, fv in _fields(fb):
                if fn == 1:
                    fid = fv
                elif fn == 2:
                    tags = _packed(fv)
                elif fn == 4:
                    geom = _packed(fv)
            props = {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags) - 1, 2) if tags[i] < len(keys) and tags[i + 1] < len(values)}
            parts = []
            for part in _geometry(geom):
                pts = []
                for px, py in part:
                    lng, lat = tile_to_lnglat(z, x, y, px, py, extent)
                    pts.append((lat, lng))
                parts.append(pts)
            rows.append({"id": fid, "props": props, "parts": parts})
    return out


# ─── writing (tests and the offline sample only) ─────────────────────────────


def _enc_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _ld(num: int, payload: bytes) -> bytes:
    return _enc_varint(num << 3 | 2) + _enc_varint(len(payload)) + payload


def encode_points(z: int, x: int, y: int, layer: str, points: list[tuple[int | None, float, float, dict]], extent: int = 4096) -> bytes:
    """A one-layer tile of point features: [(id, lat, lng, props)]. Used to build test data."""
    keys: list[str] = []
    values: list = []
    feats = b""
    for fid, lat, lng, props in points:
        n = 2.0**z
        px = round(((lng + 180.0) / 360.0 * n - x) * extent)
        r = math.radians(lat)
        py = round(((1.0 - math.asinh(math.tan(r)) / math.pi) / 2.0 * n - y) * extent)
        tags = []
        for k, v in props.items():
            if k not in keys:
                keys.append(k)
            if v not in values:
                values.append(v)
            tags += [keys.index(k), values.index(v)]
        zz = lambda v: (v << 1) ^ (v >> 63)  # noqa: E731
        geom = [1 << 3 | 1, zz(px), zz(py)]
        body = b""
        if fid is not None:
            body += _enc_varint(1 << 3) + _enc_varint(fid)
        body += _ld(2, b"".join(_enc_varint(t) for t in tags))
        body += _enc_varint(3 << 3) + _enc_varint(1)
        body += _ld(4, b"".join(_enc_varint(g) for g in geom))
        feats += _ld(2, body)
    lay = _ld(1, layer.encode()) + feats
    for k in keys:
        lay += _ld(3, k.encode())
    for v in values:
        if isinstance(v, str):
            lay += _ld(4, _ld(1, v.encode()))
        elif isinstance(v, bool):
            lay += _ld(4, _enc_varint(7 << 3) + _enc_varint(int(v)))
        elif isinstance(v, int):
            lay += _ld(4, _enc_varint(4 << 3) + _enc_varint(v & ((1 << 64) - 1)))
        else:
            lay += _ld(4, _enc_varint(3 << 3 | 1) + struct.pack("<d", v))
    lay += _enc_varint(5 << 3) + _enc_varint(extent) + _enc_varint(15 << 3) + _enc_varint(2)
    return _ld(3, lay)
