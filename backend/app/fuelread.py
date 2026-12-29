"""Photos for the fuel checks: keep them small, notice reused ones, and read them.

* **Keep them small.** A phone photo is 3 to 5 MB. The page shrinks it before upload; here it
  is checked, shrunk again to at most 1024 px and stored as a ~100 KB JPEG.
* **Notice reused photos.** Each photo gets a 256-bit difference hash (``dhash``). Two photos
  whose hashes differ in only a few bits are the same picture (resized, recompressed or
  re-photographed straight on), which catches "yesterday's gauge photo sent again" and "the
  same pump bill for two refuels". The page also sends the first bytes of the original file,
  so the camera time (EXIF ``DateTimeOriginal``) can be read: a photo taken hours before it
  was sent is pointed out.
* **Read them.** A free vision model (``llm.read_images``: Gemini on the free key, else Groq)
  reads the fuel gauge (and the odometer, when it is sharp) or a pump bill. The reading is
  only a suggestion: the driver always confirms or corrects it, and both numbers are kept,
  so the owner can see when a driver changed what the photo shows.

Honest limits: nobody has measured these models on real Indian truck dashboards yet (see
``tools/fuel_gauge_eval.py`` to measure). Gauges themselves are coarse (see ``fuel.py``).
Without a model key there is no reading; the driver sets the level with a slider and the
photo is still kept as evidence.
"""

from __future__ import annotations

import base64
import binascii
import io
import struct
from datetime import datetime, timedelta, timezone

from . import llm

MAX_UPLOAD_BYTES = 1_500_000  # per image, after base64 decoding (the page sends ~150 KB)
MAX_PIXELS = 16_000_000  # the page shrinks photos to far less before sending
MAX_SIDE = 1024
IST = timezone(timedelta(hours=5, minutes=30))

GAUGE_PROMPT = """You read photos of an Indian truck or bus dashboard for the fleet owner.
Look only at the FUEL gauge (a pump symbol, or E and F, or 0 and 1). Ignore temperature, AdBlue/DEF,
air pressure and rpm. If several photos are given they are frames of one short video of the same
dashboard: use the sharpest.

Reply with one JSON object and nothing else:
{"found": true or false,
 "gauge": "needle" or "bars" or "digital" or "other",
 "fraction": number from 0 to 1, or null    (0 = E, 1 = F; for a bar gauge, lit bars / all bars),
 "eighths": whole number 0 to 8, or null    (the fraction rounded to eighths),
 "confidence": number from 0 to 1,
 "odometer_km": number or null              (only if the total km digits are clearly readable; not the trip meter),
 "problem": ""                              (or a short reason: blurry, glare, too dark, not a fuel gauge,
                                             ignition seems off, photo of a screen or of a printed photo)}
If the needle is between marks, interpolate. If you are not sure, set fraction to null rather than guess."""

RECEIPT_PROMPT = """You read a photo of an Indian fuel pump bill (receipt) for a truck fleet owner.

Reply with one JSON object and nothing else:
{"found": true or false,
 "fuel": "diesel" or "petrol" or "other" or null,
 "litres": number or null,
 "rate_inr_l": number or null       (price per litre),
 "amount_inr": number or null       (total paid),
 "date": "YYYY-MM-DD" or null,
 "time": "HH:MM" or null,
 "station": short text or ""        (pump name and place, as printed),
 "vehicle_no": text or null         (vehicle number if printed, as printed),
 "confidence": number from 0 to 1,
 "problem": ""                      (or a short reason: blurry, cut off, handwritten, looks edited,
                                     photo of a screen)}
Read the printed numbers exactly; never compute a missing one."""


class BadImage(ValueError):
    pass


def decode_b64(data: str) -> bytes:
    if "," in data[:80] and data.lstrip().startswith("data:"):
        data = data.split(",", 1)[1]
    try:
        raw = base64.b64decode(data, validate=False)
    except (binascii.Error, ValueError) as e:
        raise BadImage(f"not base64: {e}") from e
    if len(raw) > MAX_UPLOAD_BYTES:
        raise BadImage(f"image too large ({len(raw)} bytes)")
    return raw


def normalise(raw: bytes) -> tuple[bytes, int, int, str]:
    """Any photo -> (JPEG bytes at most MAX_SIDE px, width, height, dhash hex)."""
    from PIL import Image, ImageOps

    try:
        # Only the header is read here. The size is checked before any pixel is decoded: a small
        # file can claim an enormous picture and fill the server's memory.
        im = Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP"))
        if im.width * im.height > MAX_PIXELS:
            raise BadImage("image too large")
        im.load()
    except BadImage:
        raise
    except Exception as e:
        raise BadImage("not a photo this server can read (JPEG, PNG or WebP)") from e
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=72)
    return out.getvalue(), im.width, im.height, dhash(im)


HASH_SIDE = 16
SAME_PHOTO_BITS = 8  # of 256: a resent or recompressed photo differs in 0-3 bits (not yet tuned on real dashboards)


def dhash(im) -> str:
    """256-bit difference hash: shrink to 17x16 grey, compare each pixel with its right
    neighbour. Large enough that two photos of the same dashboard with the needle in another
    place, taken by hand a day apart, do not look the same."""
    n = HASH_SIDE
    g = im.convert("L").resize((n + 1, n))
    px = g.tobytes()  # one byte per pixel in mode L
    bits = 0
    for row in range(n):
        for col in range(n):
            bits = (bits << 1) | (1 if px[row * (n + 1) + col] > px[row * (n + 1) + col + 1] else 0)
    return f"{bits:0{n * n // 4}x}"


def hamming(a: str, b: str) -> int:
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except (TypeError, ValueError):
        return 64


def exif_time(head: bytes) -> float | None:
    """Camera time (DateTimeOriginal, else DateTime) from the first bytes of a JPEG, as a Unix
    time. Phones write local time without a zone; Indian phones are on IST, so IST is assumed
    unless the photo carries OffsetTimeOriginal. None when there is no EXIF time."""
    try:
        if head[:2] != b"\xff\xd8":
            return None
        i = 2
        while i + 4 <= len(head):
            if head[i] != 0xFF:
                return None
            marker = head[i + 1]
            size = struct.unpack(">H", head[i + 2 : i + 4])[0]
            if marker == 0xE1 and head[i + 4 : i + 10] == b"Exif\x00\x00":
                return _tiff_time(head[i + 10 : i + 2 + size])
            if marker in (0xDA, 0xD9):
                return None
            i += 2 + size
    except (struct.error, IndexError, ValueError):
        return None
    return None


def _tiff_time(t: bytes) -> float | None:
    end = "<" if t[:2] == b"II" else ">"
    if t[:2] not in (b"II", b"MM"):
        return None

    def ifd(off: int) -> dict[int, tuple[int, int, bytes]]:
        n = struct.unpack(end + "H", t[off : off + 2])[0]
        out = {}
        for k in range(n):
            e = t[off + 2 + 12 * k : off + 14 + 12 * k]
            tag, typ, cnt = struct.unpack(end + "HHI", e[:8])
            out[tag] = (typ, cnt, e[8:12])
        return out

    def ascii_val(entry) -> str:
        typ, cnt, raw = entry
        if cnt <= 4:
            data = raw[:cnt]
        else:
            o = struct.unpack(end + "I", raw)[0]
            data = t[o : o + cnt]
        return data.split(b"\x00")[0].decode("ascii", "ignore").strip()

    first = struct.unpack(end + "I", t[4:8])[0]
    ifd0 = ifd(first)
    stamp = offset = ""
    if 0x8769 in ifd0:  # Exif sub-IFD
        sub = ifd(struct.unpack(end + "I", ifd0[0x8769][2])[0])
        if 0x9003 in sub:
            stamp = ascii_val(sub[0x9003])
        if 0x9011 in sub:
            offset = ascii_val(sub[0x9011])
    if not stamp and 0x0132 in ifd0:
        stamp = ascii_val(ifd0[0x0132])
    if not stamp:
        return None
    dt = datetime.strptime(stamp[:19], "%Y:%m:%d %H:%M:%S")
    tz = IST
    if len(offset) >= 6 and offset[0] in "+-":
        sign = 1 if offset[0] == "+" else -1
        tz = timezone(sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[4:6])))
    return dt.replace(tzinfo=tz).timestamp()


def _num(v, lo: float, hi: float) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if lo <= x <= hi else None


def clean_gauge(obj: dict) -> dict:
    """Keep only sane values from a model's gauge reading."""
    frac = _num(obj.get("fraction"), 0.0, 1.0)
    eighths = obj.get("eighths")
    if frac is None and isinstance(eighths, (int, float)) and 0 <= eighths <= 8:
        frac = float(eighths) / 8.0
    conf = _num(obj.get("confidence"), 0.0, 1.0)
    found = bool(obj.get("found", frac is not None))
    return {
        "found": found and frac is not None,
        "gauge": str(obj.get("gauge") or "")[:12],
        "fraction": None if frac is None else round(frac, 3),
        "confidence": 0.0 if conf is None else round(conf, 2),
        "odometer_km": _num(obj.get("odometer_km"), 1, 9_999_999),
        "problem": str(obj.get("problem") or "")[:120],
    }


def clean_receipt(obj: dict) -> dict:
    conf = _num(obj.get("confidence"), 0.0, 1.0)
    return {
        "found": bool(obj.get("found")),
        "fuel": str(obj.get("fuel") or "")[:10] or None,
        "litres": _num(obj.get("litres"), 0.5, 2000),
        "rate_inr_l": _num(obj.get("rate_inr_l"), 30, 300),
        "amount_inr": _num(obj.get("amount_inr"), 10, 500_000),
        "date": str(obj.get("date") or "")[:10] or None,
        "time": str(obj.get("time") or "")[:5] or None,
        "station": str(obj.get("station") or "")[:80],
        "vehicle_no": (str(obj.get("vehicle_no")) if obj.get("vehicle_no") else None),
        "confidence": 0.0 if conf is None else round(conf, 2),
        "problem": str(obj.get("problem") or "")[:120],
    }


async def read(purpose: str, jpegs_b64: list[str]) -> dict:
    """Read a gauge (or odometer) or a bill. Always returns a dict; ``by`` is 'none' when no
    model could read it (no key, out of free quota, offline), with the reason."""
    if not llm.vision_enabled():
        return {"by": "none", "why": "no free vision model key set (GEMINI_API_KEY or GROQ_API_KEY)"}
    prompt = RECEIPT_PROMPT if purpose == "receipt" else GAUGE_PROMPT
    try:
        obj, by, ms = await llm.read_images(prompt, jpegs_b64[:3])
    except llm.NoModel as e:
        return {"by": "none", "why": str(e)[:200]}
    out = clean_receipt(obj) if purpose == "receipt" else clean_gauge(obj)
    return {**out, "by": by, "ms": ms}


def receipt_time(r: dict) -> float | None:
    """The bill's printed date and time (IST) as a Unix time, if both read."""
    if not r.get("date"):
        return None
    try:
        dt = datetime.strptime(f"{r['date']} {r.get('time') or '12:00'}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    return dt.replace(tzinfo=IST).timestamp()


def plate_key(s: str | None) -> str:
    return "".join(ch for ch in (s or "").upper() if ch.isalnum())
