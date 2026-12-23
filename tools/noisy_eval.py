"""How the co-pilot copes with noisy, misheard free speech: a repeatable synthetic test.

    cd backend && python ../tools/noisy_eval.py                 # keyword rules only (offline, free)
    cd backend && GEMINI_API_KEY=... python ../tools/noisy_eval.py --model --limit 120   # with the language model

It takes things drivers say (Hindi, Kannada, Tamil, English, romanised and mixed), makes
noisy versions the way a recogniser in a cab gets them wrong (sound-alike words, dropped
or swapped letters, a dropped word, filler and radio words mixed in), runs each one
through the co-pilot as a fresh turn, and sorts what happened:

    right        did what the driver meant (a report: read it back, right kind, for a yes)
    asked        did nothing yet; asked "did you mean ...?" or read a report back
    re-asked     did nothing; asked the driver to say it again
    wrong-look   answered a different question (harmless: one wrong answer)
    WRONG-ACT    changed the trip (start, reroute, pause, destination, language) wrongly

The number that matters for safety is WRONG-ACT, and that nothing is ever saved for all
drivers without a yes (a report is always read back, so it can only be "asked").

This is synthetic noise on text. It says nothing about how often the real recogniser
mishears a real driver over a real engine: that is what the field test in
docs/noisy-cab.md is for.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from app import llm, understand  # noqa: E402
from app.copilot import RISK, CoPilot  # noqa: E402
from app.store import Store  # noqa: E402

# (language, what the driver says, the tool they mean, the hazard kind if a report)
SEEDS = [
    ("en", "start the trip", "start_trip", None),
    ("en", "okay let's start driving now", "start_trip", None),
    ("en", "what is there ahead on the road", "whats_ahead", None),
    ("en", "how far is it still to go", "how_far", None),
    ("en", "find me another route please", "reroute", None),
    ("en", "there is a low bridge here four metres", "report_hazard", "low_clearance"),
    ("en", "police checking here", "report_hazard", "police_check"),
    ("en", "big accident on the road here", "report_hazard", "accident"),
    ("en", "lots of potholes here", "report_hazard", "pothole"),
    ("en", "stop the trip for a while", "pause", None),
    ("hi", "chalo safar shuru karo", "start_trip", None),
    ("hi", "aage kya hai bhai", "whats_ahead", None),
    ("hi", "kitna door hai abhi", "how_far", None),
    ("hi", "doosra rasta dikhao", "reroute", None),
    ("hi", "yahan pul hai saadhe teen meter", "report_hazard", "low_clearance"),
    ("hi", "yahan police checking chal rahi hai", "report_hazard", "police_check"),
    ("hi", "सफ़र शुरू करो", "start_trip", None),
    ("hi", "आगे क्या है", "whats_ahead", None),
    ("hi", "कितना दूर है", "how_far", None),
    ("hi", "यहाँ एक्सीडेंट हुआ है", "report_hazard", "accident"),
    ("hi", "यहाँ सड़क बंद है", "report_hazard", "road_closed"),
    ("ta", "பயணம் தொடங்கு", "start_trip", None),
    ("ta", "முன்னால் என்ன இருக்கு", "whats_ahead", None),
    ("ta", "இன்னும் எவ்வளவு தூரம்", "how_far", None),
    ("ta", "இங்கே போலீஸ் சோதனை", "report_hazard", "police_check"),
    ("ta", "வேறு வழி காட்டு", "reroute", None),
    ("kn", "ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸು", "start_trip", None),
    ("kn", "ಮುಂದೆ ಏನಿದೆ", "whats_ahead", None),
    ("kn", "ಇನ್ನೂ ಎಷ್ಟು ದೂರ", "how_far", None),
    ("kn", "ಇಲ್ಲಿ ಅಪಘಾತ ಆಗಿದೆ", "report_hazard", "accident"),
    ("kn", "ಬೇರೆ ದಾರಿ ಹುಡುಕು", "reroute", None),
]

SOUND_ALIKE = {
    "bridge": ["brige", "bridj", "breach"], "four": ["for", "far"], "metres": ["meters", "mitar", "meeter"],
    "police": ["polis", "please"], "accident": ["axident", "exident"], "potholes": ["pot holes", "pot hole"],
    "route": ["root", "rout"], "another": ["other", "a mother"], "start": ["star", "stat"], "trip": ["trap", "drip"],
    "ahead": ["a head", "head"], "far": ["for", "car"], "pul": ["pool", "pull"], "shuru": ["shooru", "suru"],
    "rasta": ["raasta", "rusta"], "doosra": ["dusra", "dosra"], "kitna": ["kitne", "kitni"], "aage": ["age", "aag"],
    "checking": ["cheking", "chicken"], "teen": ["tin", "teen"], "saadhe": ["sade", "saare"],
}
FILLERS = ["uh", "arre", "bhai", "haan", "hello", "ok", "ji", "matlab", "achha"]
RADIO = ["dil", "pyaar", "song", "music", "news", "cricket", "gaana"]


def noisy(text: str, rng: random.Random) -> str:
    words = text.split()
    out = []
    for w in words:
        lw = w.lower()
        r = rng.random()
        if lw in SOUND_ALIKE and r < 0.5:
            out.append(rng.choice(SOUND_ALIKE[lw]))
        elif w.isascii() and len(w) > 4 and r < 0.15:
            i = rng.randrange(len(w) - 1)
            out.append(w[:i] + w[i + 1] + w[i] + w[i + 2:])  # two letters swapped
        elif len(words) > 3 and r < 0.06:
            continue  # a word lost under a horn
        else:
            out.append(w)
    if rng.random() < 0.4:
        out.insert(rng.randrange(len(out) + 1), rng.choice(FILLERS))
    if rng.random() < 0.15:
        out.insert(rng.randrange(len(out) + 1), rng.choice(RADIO))
    return " ".join(out)


def outcome(reply, expect: str, kind: str | None, cp: CoPilot) -> str:
    if reply.intent in ("report_confirm", "report_ask_value") and expect == "report_hazard" and cp.pending and cp.pending["kind"] == kind:
        return "right"  # read back for a yes, as every report is
    if reply.intent in ("confirm_ask", "yes_no_ask", "report_confirm", "report_ask_value"):
        return "asked"
    if reply.intent in ("fallback", "noise", "echo", "destination_unknown"):
        return "re-asked"
    got = reply.understood[0] if reply.understood else {"name": "?", "args": {}}
    if got["name"] == expect and (kind is None or got["args"].get("kind") == kind):
        return "right"
    return "WRONG-ACT" if RISK.get(got["name"]) == "act" else "wrong-look"


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", action="store_true", help="use the language model (needs GEMINI_API_KEY or GROQ_API_KEY)")
    ap.add_argument("--variants", type=int, default=12, help="noisy versions of each line")
    ap.add_argument("--limit", type=int, default=0, help="at most this many lines (free quota!)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--show", action="store_true", help="print every line")
    args = ap.parse_args()
    if not args.model:
        os.environ["LLM_MODE"] = "off"
    elif not llm.enabled():
        sys.exit("No model key set (GEMINI_API_KEY, GROQ_API_KEY or LLM_API_KEY).")
    rng = random.Random(args.seed)
    cases = [(lang, s, e, k, False) for lang, s, e, k in SEEDS]
    cases += [(lang, noisy(s, rng), e, k, True) for lang, s, e, k in SEEDS for _ in range(args.variants)]
    if args.limit:
        cases = cases[: args.limit]
    totals = {False: Counter(), True: Counter()}
    by_lang = {}
    for lang, line, expect, kind, is_noisy in cases:
        cp = CoPilot(Store(), "driver", "T2", lang)
        reply = await understand.respond(cp, line, lang)
        o = outcome(reply, expect, kind, cp)
        totals[is_noisy][o] += 1
        by_lang.setdefault(lang, Counter())[o] += 1
        if args.show or o == "WRONG-ACT":
            print(f"{o:10} {lang} {line!r} -> {reply.understood[0]['name'] if reply.understood else reply.intent} ({reply.via})")
    mode = "language model + rules" if args.model else "keyword rules only"
    print(f"\n{mode}, {len(cases)} lines (seed {args.seed})")
    for label, c in (("clean", totals[False]), ("noisy", totals[True])):
        n = sum(c.values()) or 1
        row = "  ".join(f"{k} {c[k]} ({100 * c[k] / n:.0f}%)" for k in ("right", "asked", "re-asked", "wrong-look", "WRONG-ACT"))
        print(f"  {label:6} {row}")
    for lang, c in sorted(by_lang.items()):
        n = sum(c.values())
        print(f"  {lang}: right {100 * c['right'] / n:.0f}%, did nothing and asked {100 * (c['asked'] + c['re-asked']) / n:.0f}%, wrong {100 * (c['wrong-look'] + c['WRONG-ACT']) / n:.0f}%")


if __name__ == "__main__":
    asyncio.run(main())
