"""Retrieval over the shared hazard knowledge base.

This is retrieval, not generation: the knowledge base is the set of driver reports
(kind, limit, location, the driver's own words, how many drivers confirmed it or
said it is gone, when). ``retrieve`` ranks them for a question and the co-pilot
reads back what it found. Nothing is invented and no language model is involved.

It is not embedding search. With a few dozen reports on one corridor, location and
kind matter far more than semantics, and a ranker you can explain is easier to
trust on a road. Each report's score is the sum of:

- kind match (the question names low bridges, police checks, and so on)    +3.0
- word overlap between the question and the report text and kind          +0.5 per word, max 1.5
- on the truck's route ahead, nearer is better                            +2.0 down to +1.0
- otherwise near the truck (within 15 km)                                 up to +1.0
- confirmed by more drivers                                               +0.5 * ln(1 + confirms)
- recently confirmed (decays over a week)                                 up to +0.5

Reports that more drivers say are gone than confirm are left out.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass

from . import geo
from .geo import Restriction
from .store import KIND_LABEL_EN, Store


@dataclass
class Hit:
    r: Restriction
    score: float
    ahead_km: float | None  # km along the truck's route from the truck, if the report is on it
    away_km: float  # straight-line km from the truck

    def as_dict(self) -> dict:
        d = self.r.as_dict()
        d.update(score=round(self.score, 2), ahead_km=None if self.ahead_km is None else round(self.ahead_km, 1), away_km=round(self.away_km, 1))
        return d


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[\w\u0900-\u097F\u0B80-\u0BFF]+", text.lower()) if len(t) > 2}


def retrieve(
    store: Store,
    truck_id: str,
    query: str = "",
    kind: str | None = None,
    on_route_only: bool = False,
    limit: int = 5,
    now: float | None = None,
) -> list[Hit]:
    now = now or time.time()
    lt = store.trucks[truck_id]
    pos = lt.position()
    ahead = {r.id: d for r, d in store.restrictions_on_route(truck_id, ahead_only=lt.status not in ("idle", "arrived"))}
    q = _tokens(query)
    hits: list[Hit] = []
    for r in store.list_restrictions():
        if not r.active:
            continue
        on_route = r.id in ahead
        if on_route_only and not on_route:
            continue
        if kind and r.kind != kind:
            continue
        away = geo.haversine_km(pos, (r.lat, r.lng))
        score = 0.0
        if kind and r.kind == kind:
            score += 3.0
        if q:
            doc = _tokens(f"{r.text} {r.note} {KIND_LABEL_EN.get(r.kind, r.kind)}")
            score += min(1.5, 0.5 * len(q & doc))
        if on_route:
            score += 1.0 + max(0.0, 1.0 - ahead[r.id] / 80.0)
        elif away <= 15:
            score += 1.0 - away / 15.0
        score += 0.5 * math.log1p(r.confirms)
        age_days = max(0.0, (now - (r.last_confirmed or r.created_at)) / 86400)
        score += 0.5 * math.exp(-age_days / 7.0)
        if score > 0.6 or kind:
            hits.append(Hit(r, score, ahead.get(r.id), away))
    hits.sort(key=lambda h: (-h.score, h.ahead_km if h.ahead_km is not None else 1e9))
    # One bridge mapped on both carriageways is one answer, not two (see Store.distinct).
    kept: list[Hit] = []
    for h in hits:
        if not any(k.r.kind == h.r.kind and k.r.value == h.r.value
                   and geo.haversine_km((k.r.lat, k.r.lng), (h.r.lat, h.r.lng)) <= store.TWIN_KM for k in kept):
            kept.append(h)
    return kept[:limit]
