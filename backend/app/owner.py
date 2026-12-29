"""The fleet owner's side: the rules they set, and the alerts they get.

An alert ("notice") is saved in the database, pushed at once to every open fleet page over
the same server-sent-events channel the driver alerts use (``/api/owner/stream``; Redis
pub/sub when ``REDIS_URL`` is set, so it reaches whichever server the page is on), and, if
``OWNER_PUSH_URL`` is set, sent to the owner's phone as a push notification through ntfy
(free, open source, no account: install the ntfy app, subscribe to the same topic).

Rules are one small JSON document the owner edits on the fleet page. Every number has a
range; anything outside it is clamped, anything unknown is ignored.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.request
from loguru import logger

OWNER_CHANNEL = "_owner"

# name: (default, low, high) for numbers; (default,) for yes/no.
RULES: dict[str, tuple] = {
    # Stops
    "min_stop_min": (5.0, 1.0, 60.0),  # standing still at least this long counts as a stop
    "stop_radius_m": (50.0, 20.0, 200.0),  # how far the truck may wobble and still be "the same stop"
    "alcohol_radius_m": (75.0, 20.0, 300.0),  # a bar or liquor shop this close counts as "near"
    "notify_alcohol": (True,),  # tell the owner when a truck stops near a bar or liquor shop
    "notify_alcohol_end": (True,),  # and again when it leaves, with how long it stayed
    "long_stop_min": (45.0, 10.0, 600.0),  # an unplanned stop this long is reported
    "notify_long_stop": (True,),
    # Advice the driver did not follow
    "notify_ignored_rest": (True,),
    "notify_ignored_speed": (True,),
    "notify_ignored_avoid": (True,),
    "notify_ignored_route": (False,),  # drivers leave a suggested route for good reasons too
    # Rest breaks (India's Motor Transport Workers Act, 1961, s.13: no more than five hours of
    # work before a rest of at least half an hour; the default asks a little before that)
    "rest_after_h": (4.5, 1.0, 12.0),
    "rest_counts_min": (20.0, 5.0, 120.0),  # a stop this long resets the driving clock
    "rest_grace_min": (30.0, 5.0, 120.0),  # how long the driver has to find a place
    "rest_repeat_min": (60.0, 15.0, 240.0),  # ask again after this long if they did not stop
    # Speed (MoRTH notification of April 2018: goods vehicles 80 km/h on expressways and
    # four-lane highways, 60 km/h on other roads; states may set lower limits)
    "speed_highway_kmh": (80.0, 30.0, 120.0),
    "speed_other_kmh": (60.0, 20.0, 100.0),
    "speed_tolerance_kmh": (5.0, 0.0, 20.0),
    "speed_after_s": (15.0, 5.0, 120.0),  # over the limit this long before Saathi says anything
    "speed_grace_s": (60.0, 15.0, 600.0),  # time to slow down before it counts as ignored
    # Where alerts go
    "push_phone": (True,),  # also push to OWNER_PUSH_URL when it is set
}


def defaults() -> dict:
    return {k: v[0] for k, v in RULES.items()}


def clean(raw: dict, base: dict | None = None) -> dict:
    """``base`` updated with the known, in-range values of ``raw``."""
    out = dict(base or defaults())
    for k, v in (raw or {}).items():
        spec = RULES.get(k)
        if spec is None:
            continue
        if len(spec) == 1:
            out[k] = bool(v) if not isinstance(v, str) else v.lower() in ("1", "true", "yes", "on")
        else:
            try:
                n = float(v)
                if math.isfinite(n):
                    out[k] = max(spec[1], min(spec[2], n))
            except (TypeError, ValueError):
                pass
    return out


class OwnerDesk:
    def __init__(self, db) -> None:
        self.db = db
        self.live = None  # app.live.Live, for push
        self._seq = 0
        self._lock = threading.Lock()
        self.push_url = os.environ.get("OWNER_PUSH_URL", "").strip() or None
        self.pushed = {"ok": 0, "failed": 0}
        try:
            row = self.db.execute("SELECT MAX(seq) FROM owner_notices").fetchone()
            self._seq = int(row[0] or 0)
            r = self.db.execute("SELECT rules FROM owner_rules WHERE id='default'").fetchone()
            self.rules = clean(json.loads(r["rules"])) if r else defaults()
        except Exception as exc:
            logger.warning("owner tables not readable: {}", exc)
            self.rules = defaults()

    # ─── rules ────────────────────────────────────────────────────────

    def set_rules(self, raw: dict) -> dict:
        self.rules = clean(raw, self.rules)
        self.db.execute("DELETE FROM owner_rules WHERE id='default'")
        self.db.execute("INSERT INTO owner_rules (id, rules, updated_at) VALUES ('default', ?, ?)", (json.dumps(self.rules), time.time()))
        self.db.commit()
        return self.rules

    def rules_view(self) -> dict:
        spec = {k: ({"type": "bool"} if len(v) == 1 else {"type": "number", "min": v[1], "max": v[2]}) | {"default": v[0]} for k, v in RULES.items()}
        return {"rules": self.rules, "spec": spec, "push_configured": bool(self.push_url)}

    # ─── notices ──────────────────────────────────────────────────────

    def notify(self, truck_id: str | None, kind: str, severity: str, title: str, body: str,
               ref_id: str | None = None, detail: dict | None = None) -> dict:
        """Save a notice and push it. ``severity``: high | medium | info."""
        with self._lock:
            # Numbers grow with time, so they stay increasing across restarts and servers.
            self._seq = max(self._seq + 1, int(time.time() * 1000))
            seq = self._seq
        n = {"seq": seq, "ts": time.time(), "truck_id": truck_id, "kind": kind, "severity": severity,
             "title": title, "body": body, "ref_id": ref_id, "detail": detail or {}, "type": "owner"}
        try:
            self.db.execute(
                "INSERT INTO owner_notices (seq, ts, truck_id, kind, severity, title, body, ref_id, detail) VALUES (?,?,?,?,?,?,?,?,?)",
                (seq, n["ts"], truck_id, kind, severity, title, body, ref_id, json.dumps(n["detail"])),
            )
            self.db.commit()
        except Exception as exc:
            logger.warning("could not save owner notice: {}", exc)
        if self.live is not None:
            try:
                self.live.publish_alert(OWNER_CHANNEL, n)
            except Exception as exc:
                logger.warning("owner push to pages failed: {}", exc)
        if self.push_url and self.rules.get("push_phone", True):
            threading.Thread(target=self._push_phone, args=(n,), daemon=True).start()
        return n

    def _push_phone(self, n: dict) -> None:
        """ntfy-style push: POST the text, with a title and priority header. ntfy is a public
        service and anyone who learns the topic can read it, so by default the push names only the
        truck; the driver, the place and the reason stay on the fleet desk. OWNER_PUSH_DETAILS=1
        sends the whole alert."""
        if os.environ.get("OWNER_PUSH_DETAILS") != "1":
            n = {**n, "title": f"Highway Saathi: {n.get('truck_id') or 'your fleet'}", "body": "New alert. Open the fleet desk to see it."}
        prio = {"high": "high", "medium": "default", "info": "low"}.get(n["severity"], "default")
        tags = {"stop_alcohol": "warning", "stop_alcohol_end": "information_source", "stop_long": "hourglass",
                "advice_ignored": "no_entry_sign"}.get(n["kind"], "truck")
        # HTTP headers must be plain ASCII; the title may hold a driver's name in any script.
        title = n["title"].encode("ascii", "replace").decode()
        req = urllib.request.Request(self.push_url, data=n["body"].encode("utf-8"), method="POST",
                                     headers={"Title": title, "Priority": prio, "Tags": tags})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                r.read()
            self.pushed["ok"] += 1
        except Exception as exc:
            self.pushed["failed"] += 1
            logger.warning("owner phone push failed: {}", exc)

    def notices(self, after: int = 0, limit: int = 50) -> list[dict]:
        rows = self.db.execute(
            "SELECT seq, ts, truck_id, kind, severity, title, body, ref_id, detail FROM owner_notices WHERE seq > ? ORDER BY seq DESC LIMIT ?",
            (after, limit),
        ).fetchall()
        return [{**{k: r[k] for k in ("seq", "ts", "truck_id", "kind", "severity", "title", "body", "ref_id")},
                 "detail": json.loads(r["detail"] or "{}")} for r in rows]

    def clear(self) -> None:
        self.db.execute("DELETE FROM owner_notices")
        self.db.commit()


def fmt_min(seconds: float) -> str:
    m = max(0, round(seconds / 60))
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h {m % 60:02d} min"

