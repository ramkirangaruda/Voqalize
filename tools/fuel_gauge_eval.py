"""Measure how well the free vision model reads fuel gauges (and pump bills).

Nobody has measured this on real Indian truck dashboards yet. Run it with a free key set
(GEMINI_API_KEY or GROQ_API_KEY) to get real numbers:

    cd backend
    python ../tools/fuel_gauge_eval.py                      # drawn test gauges at known levels
    python ../tools/fuel_gauge_eval.py ~/gauge-photos       # your own labelled photos

Your own photos: name each one with its true level in eighths first, e.g. ``5-T2-night.jpg`` for
5/8, ``8-full.jpg`` for full, ``0-empty-glare.jpg`` for empty. A photo where the gauge cannot be
read at all can be named ``x-anything.jpg``: the right answer is "no reading".

It prints each photo's reading and a summary: how many were read, how many within one eighth,
the average error in eighths, and how often the model was confidently wrong (confidence >= 0.6
and more than one eighth off), which is the number that matters for the owner's alerts.
Free plans allow about 15 photos a minute (Gemini); the tool waits between calls.
"""

from __future__ import annotations

import asyncio
import base64
import io
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app import fuelread, llm  # noqa: E402
from app.fuel import sample_gauge_jpeg  # noqa: E402


def drawn_cases() -> list[tuple[str, int | None, bytes]]:
    return [(f"drawn {e}/8", e, sample_gauge_jpeg(e / 8, 100_000 + e * 1111)) for e in range(9)]


def folder_cases(folder: Path) -> list[tuple[str, int | None, bytes]]:
    out = []
    for p in sorted(folder.iterdir()):
        if p.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            continue
        tag = p.name.split("-", 1)[0].lower()
        truth = None if tag == "x" else int(tag) if tag.isdigit() and 0 <= int(tag) <= 8 else "skip"
        if truth == "skip":
            print(f"skipping {p.name}: name it with the level in eighths first (0-8, or x)")
            continue
        out.append((p.name, truth, p.read_bytes()))
    return out


async def main() -> None:
    if not llm.vision_enabled():
        sys.exit("No free vision model key set (GEMINI_API_KEY or GROQ_API_KEY). Nothing to measure.")
    cases = folder_cases(Path(sys.argv[1]).expanduser()) if len(sys.argv) > 1 else drawn_cases()
    rows = []
    for name, truth, raw in cases:
        jpeg, *_ = fuelread.normalise(raw)
        t0 = time.monotonic()
        r = await fuelread.read("gauge", [base64.b64encode(jpeg).decode()])
        got = None if r.get("fraction") is None else round(r["fraction"] * 8, 2)
        err = None if (got is None or truth is None) else abs(got - truth)
        rows.append((name, truth, got, r.get("confidence"), err, r.get("by"), r.get("problem") or r.get("why", "")))
        print(f"{name:32} truth {truth if truth is not None else '-':>2}  read {got if got is not None else '-':>5}  "
              f"conf {r.get('confidence', '-')}  {r.get('by')}  {int((time.monotonic() - t0) * 1000)} ms  {rows[-1][-1]}")
        await asyncio.sleep(4.5)  # stay under the free per-minute limit
    judged = [r for r in rows if r[1] is not None]
    read = [r for r in judged if r[2] is not None]
    within = [r for r in read if r[4] <= 1.0]
    confident_wrong = [r for r in read if (r[3] or 0) >= 0.6 and r[4] > 1.0]
    unreadable = [r for r in rows if r[1] is None]
    print()
    print(f"{len(judged)} photos with a known level: {len(read)} read, {len(within)} within one eighth, "
          f"{len(confident_wrong)} confidently wrong by more than an eighth")
    if read:
        print(f"average error {sum(r[4] for r in read) / len(read):.2f} eighths")
    if unreadable:
        print(f"{len(unreadable)} unreadable photos: {sum(1 for r in unreadable if r[2] is None)} correctly gave no reading")


if __name__ == "__main__":
    asyncio.run(main())
