"""What the recogniser hands us from a truck cab, cleaned up before anyone reads it.

A phone on the dashboard of a moving truck hears the engine, the horn, the road,
the radio, a second person in the cab, and the co-pilot's own voice coming back
out of the speaker. The recogniser turns some of that into words anyway. Three
kinds of junk come out, and each has its own fix here:

- **Noise turned into text**: an empty line, "uh", "[noise]", a lone letter.
  ``is_noise`` drops these; the co-pilot stays quiet instead of saying "sorry?"
  to the engine.
- **Its own voice heard back**: on a speakerphone the agent's reply leaks into
  the microphone and comes back as a user turn. ``is_echo`` spots a line that is
  mostly a fresh copy of what the agent just said.
- **Misheard words**: "brige" for bridge, "for meter" for four metres, "polis"
  for police. ``repair`` fixes the common ones in romanised text, so the keyword
  rules still work when the language model is not available. The model gets the
  raw words and is told to expect these mistakes itself.

Nothing here decides what the driver meant. It only removes what nobody said.
"""

from __future__ import annotations

import re
import unicodedata

_WORD = re.compile(r"[\w\u0900-\u097F\u0B80-\u0BFF\u0C80-\u0CFF\u200c\u200d']+")

# Sounds with no meaning. Not "haan", "hmm-hmm" or "ಹೂಂ": those can be a yes.
FILLERS = {
    "uh", "uhh", "um", "umm", "ummm", "er", "erm", "ah", "aah", "ahh", "oh", "ohh", "hmm", "hm", "hmmm", "mm", "mmm",
    "huh", "eh", "the", "a", "i", "and", "so",
    "अ", "आ", "उह", "उम्म", "ओ", "हम्म", "ம்", "ம்ம்", "ஆ", "ஓ", "ಅ", "ಆ", "ಓ", "ಹ್ಮ್",
}
# Tags some recognisers put in place of sound they could not transcribe.
_TAG = re.compile(r"^\s*[\[\(<{][^\]\)>}]*[\]\)>}]\s*$")


def normalize(text: str) -> str:
    """One spelling for the same sound: Unicode NFC, lower case, and the Devanagari
    marks recognisers use inconsistently (ज़/ज, ँ/ं) folded together."""
    t = unicodedata.normalize("NFC", text or "").lower()
    return t.replace("\u093c", "").replace("\u0901", "\u0902")


def words(text: str) -> list[str]:
    return _WORD.findall(normalize(text))


def is_noise(text: str) -> bool:
    """True when the line carries no words at all: silence, a filler, a tag such
    as "[music]", or a single stray letter. A lone number is kept: it may be the
    height the co-pilot just asked for."""
    t = (text or "").strip()
    if not t or _TAG.match(t):
        return True
    ws = words(t)
    if not ws:
        return True
    if all(w in FILLERS for w in ws):
        return True
    if len(ws) == 1 and len(ws[0]) == 1 and not ws[0].isdigit():
        return True
    return False


def is_echo(text: str, last_bot: str, age_s: float) -> bool:
    """True when the line looks like the agent's own last reply coming back through
    the microphone: at least four words, nearly all of them from that reply, covering
    a good part of it, and heard within 20 seconds of it.

    A driver repeating a short phrase the agent suggested ("start trip", "low bridge,
    three and a half metres") is not an echo: that is a small part of a longer reply."""
    if not last_bot or age_s > 20:
        return False
    u, b = set(words(text)), set(words(last_bot))
    if len(u) < 4 or not b:
        return False
    common = len(u & b)
    return common / len(u) >= 0.8 and common / len(b) >= 0.5


# ─── misheard words ───────────────────────────────────────────────────────

_NUM_HOMOPHONES = {"for": "four", "to": "two", "too": "two", "tree": "three", "free": "three", "ate": "eight", "won": "one", "fife": "five", "sics": "six"}
_UNIT = r"(?:metres?|meters?|tonnes?|tons?)"

CORRECTIONS: list[tuple[re.Pattern[str], str]] = [
    # units as recognisers spell them
    (re.compile(r"\b(meeters?|mitars?|mitres?|meetars?|mtrs?|mts)\b"), "metre"),
    (re.compile(r"(\d)\s*m\b"), r"\1 metre"),
    (re.compile(r"(\d)\s*(?:t|tn)\b"), r"\1 tonnes"),
    (re.compile(r"\b(tonn|tunn|tonns)\b"), "tonnes"),
    # "for meter" is four metres; "to point five meter" is two point five
    (re.compile(r"\b(for|to|too|tree|free|ate|won|fife|sics)(?=\s+(?:point\s+\w+\s+)?" + _UNIT + r"\b)"), lambda m: _NUM_HOMOPHONES[m.group(1)]),
    (re.compile(r"\b(for|to|too|tree|free|ate|won|fife)(?=\s+point\s+\w+)"), lambda m: _NUM_HOMOPHONES[m.group(1)]),
    # a "pool"/"pull" with a height is the Hindi pul (bridge)
    (re.compile(r"\b(pool|pull|pal|pul)\b(?=.*\b(?:\d|metre|meter|height|unchai|oonchai)\b)"), "bridge"),
    (re.compile(r"\b(pot\s+holes?|pathole|photole|potole|potholl?)\b"), "pothole"),
    (re.compile(r"\b(re\s+route|re-route|rerout|reroot|re root)\b"), "reroute"),
    (re.compile(r"\b(polis|pulis|poleece|poolice|polees)\b"), "police"),
    (re.compile(r"\b(axident|aksident|accidant|accidnt|exident|eksident)\b"), "accident"),
    (re.compile(r"\b(under\s+pass)\b"), "underpass"),
    (re.compile(r"\b(fly\s+over)\b"), "flyover"),
    (re.compile(r"\b(water\s+logged|water\s+logging|waterlogged)\b"), "waterlogging"),
    (re.compile(r"\b(sadhe|saade|saadhe|sare)\b"), "sadhe"),
    (re.compile(r"पूल"), "पुल"),
]

# Romanised words the rules key on. A misheard word one or two letters away from
# one of these is corrected to it.
VOCAB = {
    "bridge", "underpass", "clearance", "height", "overhead", "flyover", "weight", "tonnes", "closed", "blocked",
    "police", "checking", "checkpost", "accident", "pothole", "potholes", "construction", "flooded", "waterlogging",
    "start", "begin", "navigate", "reroute", "another", "different", "alternate", "pause", "resume", "continue",
    "distance", "remaining", "summary", "warning", "warnings", "diesel", "kilometre", "kilometer", "destination",
    "reported", "reports", "hazard", "hazards", "restriction", "restrictions", "location", "metre",
    "shuru", "raasta", "rasta", "kitna", "kitni", "pahunch", "doosra", "dusra", "gaddha", "unchai", "oonchai", "wajan",
}
# Ordinary words that sit close to a vocabulary word and must stay as they are.
KEEP = {"close", "closer", "begins", "starts", "started", "stars", "stare", "pauses", "paused", "report", "reporter", "heights",
        "weigh", "weights", "bridges", "clear", "metro", "meter", "meters", "metres", "warming", "distant", "another's",
        "summer", "police's", "checkin", "kitne", "kitna", "rasta", "rastaa", "doosri", "dusri"}


def _distance(a: str, b: str, cap: int) -> int:
    """Edit distance, giving up early once it is past ``cap``."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        lo = cur[0]
        for j, cb in enumerate(b, 1):
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            cur.append(v)
            lo = min(lo, v)
        if lo > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def _fix_word(w: str) -> str:
    if len(w) < 5 or w in VOCAB or w in KEEP or not w.isascii() or not w.isalpha():
        return w
    cap = 1 if len(w) < 8 else 2
    best, best_d = w, cap + 1
    for v in VOCAB:
        if v[0] != w[0]:
            continue
        d = _distance(w, v, cap)
        if d < best_d:
            best, best_d = v, d
    return best if best_d <= cap else w


def repair(text: str) -> str:
    """The line with common mishearings fixed. Returns the text unchanged (apart
    from normalisation) when there is nothing to fix."""
    t = normalize(text)
    for pat, rep in CORRECTIONS:
        t = pat.sub(rep, t)
    return re.sub(r"[a-z]+", lambda m: _fix_word(m.group(0)), t)
