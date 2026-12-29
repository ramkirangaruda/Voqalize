"""Driver photo checks: is the person driving this truck the driver the owner assigned to it?

The idea is the one ride-hailing apps use when the rider is not sure the driver is the one on
the app: at random moments the driver app asks for a selfie, and it is compared with the
driver's enrolment photo. Here:

1. **Consent first.** The driver app explains what is taken, when, who sees it and for how long,
   in the driver's language. Nothing is captured without a "yes"; "no" (or withdrawing later)
   deletes the enrolment and the owner sees that the driver declined.
2. **Enrolment.** Three photos (straight, a little left, a little right). They must show one
   face, clearly, and the same face. The owner approves the enrolment on the fleet desk, so a
   stranger cannot enrol in the driver's place unnoticed.
3. **Checks at random times**, never while the truck moves: one when a trip starts, then one at
   a random moment 1 to 3 hours after the last (``FACE_GAP_MIN_MIN``/``FACE_GAP_MAX_MIN``), at
   most ``FACE_MAX_PER_DAY`` a day. The owner can ask for one at any time. A check that falls due
   while the truck is moving waits: the phone shows nothing until the truck has stood still for
   ``FACE_STOPPED_S`` seconds (real GPS), or is paused or held (simulated trucks). If the truck
   moves off during a check, the camera closes at once and the check waits for the next stop.
4. **Two photos per check**: one looking at the camera, one with the head turned a little. The
   first is compared with the enrolment (app/faces.py). The second shows that a real head
   turned, which a printed photo or a still picture on a phone held up to the camera cannot do.
5. **The owner decides.** A good match ends quietly. Anything else (a different face, an unsure
   score, no face, no head turn, no answer, matching unavailable) goes to the fleet desk with
   the photo next to the enrolment photo, and the owner marks it "it's the driver" or "not the
   driver". Nothing here blocks the truck or accuses anyone on its own.

Retention: photos and face embeddings are encrypted at rest when ``FACE_PHOTO_KEY`` is set. A matched check's
photos are deleted after ``FACE_KEEP_MATCH_H`` hours (default 24); every other check photo after
``FACE_KEEP_DAYS`` days (default 30). Scores and decisions stay. Enrolment photos and their
embeddings stay until the owner resets the enrolment or the driver withdraws consent.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable

from loguru import logger

from . import geo
from .faces import FaceService, cosine

OPEN = ("scheduled", "due", "prompted")
FLAGGED = ("unclear", "mismatch", "no_face", "missed", "review")
FINAL = ("match",) + FLAGGED + ("cancelled",)
CONSENT_VERSION = "2026-12-28"
# How a photo that could not be used is explained to the driver (the page has the wording).
RETRY_REASONS = ("too_dark", "too_small", "blurry", "no_face", "bad_image", "no_head_turn")


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Config:
    enabled: bool = True
    match: float = 0.363  # OpenCV's published SFace threshold (cosine), tuned on LFW
    unsure: float = 0.25  # between this and ``match`` a person decides; below it "different face"
    turn: float = 0.15  # how much the nose must move across the face between the two photos
    liveness: bool = True
    at_start: bool = True
    gap_min_s: float = 60 * 60.0
    gap_max_s: float = 180 * 60.0
    max_per_day: int = 8
    respond_s: float = 300.0  # once shown, how long the driver has to take the photos
    snooze_s: float = 600.0
    max_snoozes: int = 1
    max_attempts: int = 3
    max_prompts: int = 3  # shown this many times (the truck moving off each time) counts as missed
    stopped_s: float = 60.0  # real GPS: stood still this long before the phone asks
    stop_speed_ms: float = 1.5  # about 5 km/h
    no_app_s: float = 30 * 60.0  # due this long and the driver app never asked: "app not open"
    keep_match_h: float = 24.0
    keep_days: float = 30.0

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            enabled=os.environ.get("FACE_CHECKS", "1") != "0",
            match=_env_f("FACE_MATCH", 0.363),
            unsure=_env_f("FACE_UNSURE", 0.25),
            turn=_env_f("FACE_TURN", 0.15),
            liveness=os.environ.get("FACE_LIVENESS", "1") != "0",
            at_start=os.environ.get("FACE_CHECK_AT_START", "1") != "0",
            gap_min_s=_env_f("FACE_GAP_MIN_MIN", 60) * 60,
            gap_max_s=_env_f("FACE_GAP_MAX_MIN", 180) * 60,
            max_per_day=int(_env_f("FACE_MAX_PER_DAY", 8)),
            stopped_s=_env_f("FACE_STOPPED_S", 60),
            keep_match_h=_env_f("FACE_KEEP_MATCH_H", 24),
            keep_days=_env_f("FACE_KEEP_DAYS", 30),
        )


# ─── photos at rest ──────────────────────────────────────────────────────────


class Vault:
    """Encrypts photos with a key derived from ``FACE_PHOTO_KEY`` (Fernet: AES-128 + HMAC).
    Without a key photos are stored as plain base64, and the fleet desk says so."""

    def __init__(self, secret: str | None) -> None:
        self._f = None
        if secret:
            from cryptography.fernet import Fernet

            self._f = Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))

    @property
    def encrypted(self) -> bool:
        return self._f is not None

    def seal(self, data: bytes) -> str:
        return ("f1:" + self._f.encrypt(data).decode()) if self._f else ("b64:" + base64.b64encode(data).decode())

    def open(self, text: str | None) -> bytes | None:
        if not text:
            return None
        if text.startswith("b64:"):
            return base64.b64decode(text[4:])
        if text.startswith("f1:") and self._f is not None:
            try:
                return self._f.decrypt(text[3:].encode())
            except Exception:
                return None
        return None  # encrypted with a key this server does not have

    # Photos of other kinds (fuel gauges, bills, chalans) were first stored as bare base64.

    def open_any(self, text: str | None) -> bytes | None:
        if text and not text.startswith(("b64:", "f1:")):
            return base64.b64decode(text)
        return self.open(text)

    # A face embedding identifies a person as a photo does, so it is sealed the same way.

    def seal_json(self, value) -> str:
        return self.seal(json.dumps(value).encode()) if self._f else json.dumps(value)

    def open_json(self, text: str | None):
        if text and text.startswith(("b64:", "f1:")):
            raw = self.open(text)
            return json.loads(raw) if raw else None
        return json.loads(text) if text else None


# ─── the decision on one check ───────────────────────────────────────────────


def decide(results: list[dict] | None, enrolled: list[list[float]], cfg: Config, attempts: int) -> dict:
    """Turn the analysis of a check's photos into a result.

    ``results``: app.faces analysis of [photo looking at the camera, photo with the head turned],
    or None when matching is not available. ``enrolled``: the driver's enrolment embeddings.
    ``attempts``: how many times photos were sent for this check, this one included.

    Returns {status, reason, score, turn_seen, faces, retry}. ``retry`` means "ask again", with
    ``reason`` saying what to fix; otherwise ``status`` is final.
    """
    out = {"status": "review", "reason": None, "score": None, "turn_seen": None, "faces": None, "retry": False}
    if results is None:
        return {**out, "status": "review", "reason": "no_engine"}
    first = results[0] if results else {"ok": False, "reason": "no_face", "faces": 0}
    second = results[1] if len(results) > 1 else None
    out["faces"] = max((r.get("faces") or 0) for r in results) if results else 0
    can_retry = attempts < cfg.max_attempts
    if not first.get("ok"):
        reason = first.get("reason") or "no_face"
        if can_retry:
            return {**out, "retry": True, "status": "prompted", "reason": reason}
        return {**out, "status": "no_face", "reason": reason}
    if not enrolled:
        return {**out, "status": "review", "reason": "not_enrolled"}
    score = max(cosine(first["embedding"], e) for e in enrolled)
    out["score"] = round(score, 3)
    turn_seen = None
    if second is not None:
        if second.get("landmarks"):
            turn_seen = abs((second.get("yaw") or 0.0) - (first.get("yaw") or 0.0)) >= cfg.turn
            if second.get("embedding") and score >= cfg.unsure:
                # The turned photo must be the same person, or someone swapped in between the two.
                same = max(cosine(second["embedding"], e) for e in enrolled)
                if same < cfg.unsure and cosine(second["embedding"], first["embedding"]) < cfg.match:
                    return {**out, "turn_seen": turn_seen, "status": "unclear", "reason": "photos_differ"}
        else:
            turn_seen = False
    out["turn_seen"] = turn_seen
    if score >= cfg.match:
        if cfg.liveness and turn_seen is False:
            if can_retry:
                return {**out, "retry": True, "status": "prompted", "reason": "no_head_turn"}
            return {**out, "status": "unclear", "reason": "no_head_turn"}
        return {**out, "status": "match", "reason": "same_face"}
    if score >= cfg.unsure:
        return {**out, "status": "unclear", "reason": "low_score"}
    return {**out, "status": "mismatch", "reason": "different_face"}


# ─── the service ─────────────────────────────────────────────────────────────


class IdentityCheck:
    def __init__(self, store, faces: FaceService | None = None, cfg: Config | None = None,
                 rng: random.Random | None = None, clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self.db = store.db
        self.cfg = cfg or Config.from_env()
        self.faces = faces or FaceService()
        self.vault = Vault(os.environ.get("FACE_PHOTO_KEY"))
        self.rng = rng or secrets.SystemRandom()  # check times must not be guessable
        self.clock = clock
        self.lock = threading.RLock()
        self._stopped_since: dict[str, float] = {}
        self._app_seen: dict[str, float] = {}
        self._last_purge = 0.0
        self.seed()

    def seed(self) -> None:
        """One row per truck; rows already there are kept."""
        with self.lock:
            have = {r["truck_id"] for r in self.db.execute("SELECT truck_id FROM id_drivers").fetchall()}
            for tid, t in geo.ALL_TRUCKS.items():
                if tid not in have:
                    self.db.execute("INSERT INTO id_drivers (truck_id, driver_name, enrol_status) VALUES (?,?,?)", (tid, t.driver, "none"))
            self.db.commit()
            self._seal_old_embeddings()

    def _seal_old_embeddings(self) -> None:
        """Embeddings saved before they were encrypted, or before FACE_PHOTO_KEY was set."""
        if not self.vault.encrypted:
            return
        for r in self.db.execute("SELECT id, embedding FROM id_faces WHERE embedding LIKE '[%'").fetchall():
            self.db.execute("UPDATE id_faces SET embedding=? WHERE id=?", (self.vault.seal_json(json.loads(r["embedding"])), r["id"]))
        self.db.commit()

    # ── status ──

    @property
    def enabled(self) -> bool:
        return self.cfg.enabled

    def status(self) -> dict:
        return {"enabled": self.enabled, "encrypted": self.vault.encrypted, **self.faces.status(),
                "thresholds": {"match": self.cfg.match, "unsure": self.cfg.unsure, "turn": self.cfg.turn, "liveness": self.cfg.liveness},
                "retention": {"match_hours": self.cfg.keep_match_h, "other_days": self.cfg.keep_days}}

    # ── rows ──

    def _driver(self, tid: str) -> dict:
        r = self.db.execute("SELECT * FROM id_drivers WHERE truck_id=?", (tid,)).fetchone()
        if r is None:
            raise KeyError(tid)
        return dict(r)

    def _check(self, cid: str) -> dict | None:
        r = self.db.execute("SELECT * FROM id_checks WHERE id=?", (cid,)).fetchone()
        return dict(r) if r else None

    def check_truck(self, cid: str) -> str | None:
        """The truck a check belongs to (for the sign-in check in identity_api.py)."""
        with self.lock:
            c = self._check(cid)
        return c["truck_id"] if c else None

    def _open_check(self, tid: str) -> dict | None:
        r = self.db.execute(
            "SELECT * FROM id_checks WHERE truck_id=? AND status IN ('scheduled','due','prompted') ORDER BY created_at DESC LIMIT 1", (tid,)
        ).fetchone()
        return dict(r) if r else None

    def _set(self, cid: str, **cols) -> None:
        keys = list(cols)
        self.db.execute(f"UPDATE id_checks SET {', '.join(k + '=?' for k in keys)} WHERE id=?", [cols[k] for k in keys] + [cid])
        self.db.commit()

    def _set_driver(self, tid: str, **cols) -> None:
        keys = list(cols)
        self.db.execute(f"UPDATE id_drivers SET {', '.join(k + '=?' for k in keys)} WHERE truck_id=?", [cols[k] for k in keys] + [tid])
        self.db.commit()

    def _new_check(self, tid: str, reason: str, due_at: float, trip_id: str | None, now: float) -> dict:
        d = self._driver(tid)
        cid = f"idc-{uuid.uuid4().hex[:10]}"
        challenge = self.rng.choice(["left", "right"])
        status = "due" if due_at <= now else "scheduled"
        self.db.execute(
            "INSERT INTO id_checks (id, truck_id, driver_name, trip_id, reason, created_at, due_at, challenge, status, prompts, snoozes, attempts)"
            " VALUES (?,?,?,?,?,?,?,?,?,0,0,0)",
            (cid, tid, d["driver_name"], trip_id, reason, now, due_at, challenge, status),
        )
        self.db.commit()
        return self._check(cid)

    def _finish(self, c: dict, status: str, reason: str | None, now: float, **extra) -> dict:
        self._set(c["id"], status=status, result_reason=reason, answered_at=now, **extra)
        c = self._check(c["id"])
        if status != "cancelled":
            self.store.log(c["truck_id"], "id_check", {"check": c["id"], "status": status, "reason": reason, "score": c.get("score"),
                                                       "driver": c["driver_name"], "text": _event_text(c)})
        return c

    # ── is it safe to ask? ──

    def motion(self, tid: str, now: float) -> dict:
        """Whether the truck is standing still long enough for the phone to ask for a photo."""
        with self.store.lock:
            lt = self.store.trucks.get(tid)
            if lt is None:
                return {"safe": False, "why": "unknown_truck"}
            status, source, live = lt.status, lt.source, dict(lt.live) if lt.live else None
        if source == "gps":
            if live is None:
                return {"safe": status in ("idle", "arrived"), "why": "no_gps", "status": status}
            age = now - (live.get("recv") or 0)
            speed = live.get("speed") or 0.0
            if age > 30:
                self._stopped_since.pop(tid, None)
                return {"safe": False, "why": "gps_stale", "status": status, "speed_kmh": round(speed * 3.6)}
            if speed > self.cfg.stop_speed_ms:
                self._stopped_since.pop(tid, None)
                return {"safe": False, "why": "moving", "status": status, "speed_kmh": round(speed * 3.6)}
            since = self._stopped_since.setdefault(tid, now)
            ok = now - since >= self.cfg.stopped_s
            return {"safe": ok, "why": "stopped" if ok else "just_stopped", "status": status, "speed_kmh": round(speed * 3.6),
                    "stopped_s": round(now - since)}
        ok = status in ("idle", "paused", "held", "arrived")
        return {"safe": ok, "why": "stopped" if ok else "moving", "status": status, "simulated": True}

    # ── the schedule ──

    def tick(self, now: float | None = None) -> None:
        """Create, start, expire and cancel checks. Cheap; called by the polls and a slow loop."""
        if not self.enabled:
            return
        now = self.clock() if now is None else now
        with self.lock:
            for tid in list(self.store.trucks):
                self._tick_truck(tid, now)
            if now - self._last_purge > 600:
                self.purge(now)

    def _tick_truck(self, tid: str, now: float) -> None:
        d = self._driver(tid)
        with self.store.lock:
            lt = self.store.trucks[tid]
            active = lt.status in ("driving", "paused", "held") and lt.trip_id is not None
            trip_id = lt.trip_id if active else None
        c = self._open_check(tid)
        if d["consent"] != "given":
            if c:
                self._finish(c, "cancelled", "no_consent", now)
            return
        if c:
            if c["reason"] != "owner" and c["trip_id"] and c["trip_id"] != trip_id:
                # The trip ended before the check was done. Shown to the driver and never answered
                # is a miss; never shown (the truck did not stop) is simply dropped.
                if c["prompts"]:
                    self._finish(c, "missed", "trip_ended", now)
                else:
                    self._finish(c, "cancelled", "trip_ended", now)
                c = None
            elif c["status"] == "scheduled" and now >= c["due_at"]:
                self._set(c["id"], status="due")
                c["status"] = "due"
            elif c["status"] == "prompted" and now - (c["prompted_at"] or now) > self.cfg.respond_s:
                self._finish(c, "missed", "no_answer", now)
                c = None
            elif c["status"] == "due" and not c["prompts"] and now - c["due_at"] > self.cfg.no_app_s \
                    and self._app_seen.get(tid, 0) < c["due_at"]:
                self._finish(c, "missed", "app_not_open", now)
                c = None
        if c is not None or not active:
            return
        # No open check on a running trip: plan the next one.
        rows = self.db.execute(
            "SELECT reason, trip_id, created_at, answered_at, status FROM id_checks WHERE truck_id=? AND created_at > ? ORDER BY created_at DESC",
            (tid, now - 86400),
        ).fetchall()
        counted = [r for r in rows if r["reason"] != "owner" and r["status"] != "cancelled"]
        if len(counted) >= self.cfg.max_per_day:
            return
        on_trip = [r for r in rows if r["trip_id"] == trip_id]
        if not on_trip and self.cfg.at_start:
            self._new_check(tid, "trip_start", now, trip_id, now)
            return
        last = max([(r["answered_at"] or r["created_at"]) for r in rows if r["status"] != "cancelled"] or [now])
        gap = self.rng.uniform(self.cfg.gap_min_s, max(self.cfg.gap_min_s, self.cfg.gap_max_s))
        self._new_check(tid, "random", max(now, last + gap), trip_id, now)

    # ── the driver app ──

    def driver_view(self, tid: str, now: float | None = None) -> dict:
        """What the driver app polls: consent and enrolment state, and whether to ask for photos now."""
        now = self.clock() if now is None else now
        with self.lock:
            self._app_seen[tid] = now
            d = self._driver(tid)
            out = {"enabled": self.enabled, "truck": tid, "driver": d["driver_name"], "consent": d["consent"],
                   "enrolment": d["enrol_status"], "consent_version": CONSENT_VERSION, "prompt": None,
                   "retention": {"match_hours": self.cfg.keep_match_h, "other_days": self.cfg.keep_days}}
            if not self.enabled:
                return out
            # The consent and enrolment screens are only offered while the truck stands still, too.
            m = out["motion"] = self.motion(tid, now)
            self._tick_truck(tid, now)
            c = self._open_check(tid)
            if c is None or c["status"] == "scheduled":
                return out
            if not m["safe"]:
                if c["status"] == "prompted":
                    # The truck moved off mid-check: close the camera, ask again at the next stop.
                    if c["prompts"] >= self.cfg.max_prompts:
                        self._finish(c, "missed", "kept_driving", now)
                    else:
                        self._set(c["id"], status="due")
                out["waiting"] = True
                return out
            if c["status"] == "due":
                self._set(c["id"], status="prompted", prompted_at=now, prompts=(c["prompts"] or 0) + 1)
                c = self._check(c["id"])
            out["prompt"] = {"id": c["id"], "challenge": c["challenge"], "reason": c["reason"], "attempts": c["attempts"],
                             "respond_by": (c["prompted_at"] or now) + self.cfg.respond_s,
                             "can_snooze": (c["snoozes"] or 0) < self.cfg.max_snoozes}
            return out

    def consent(self, tid: str, accepted: bool, lang: str | None = None, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        with self.lock:
            d = self._driver(tid)
            if accepted:
                self._set_driver(tid, consent="given", consent_at=now, consent_lang=lang or "")
            else:
                self._wipe_enrolment(tid)
                self._set_driver(tid, consent="declined", consent_at=now, consent_lang=lang or "", enrol_status="none",
                                 enrolled_at=None, approved_at=None, approved_by=None)
                c = self._open_check(tid)
                if c:
                    self._finish(c, "cancelled", "no_consent", now)
            self.store.log(tid, "id_consent", {"accepted": accepted, "driver": d["driver_name"], "version": CONSENT_VERSION,
                                               "text": f"{d['driver_name']} {'agreed to' if accepted else 'declined'} photo checks"})
            return self.driver_view(tid, now)

    def enrol(self, tid: str, photos: list[bytes], now: float | None = None) -> dict:
        """Save the driver's enrolment photos. Needs consent. Waits for the owner's approval."""
        now = self.clock() if now is None else now
        with self.lock:
            d = self._driver(tid)
            if d["consent"] != "given":
                return {"ok": False, "reason": "no_consent"}
        results = self.faces.analyze(photos)  # slow: outside the lock
        with self.lock:
            if results is None:
                good = [(p, None) for p in photos[:3]]  # matching unavailable: keep them, embed later
            else:
                good = [(p, r) for p, r in zip(photos, results) if r.get("ok")]
                bad = [r.get("reason") for r in results if not r.get("ok")]
                if len(good) < 2:
                    return {"ok": False, "reason": bad[0] if bad else "no_face", "good": len(good)}
                embs = [r["embedding"] for _, r in good]
                pairs = [cosine(a, b) for i, a in enumerate(embs) for b in embs[i + 1 :]]
                if pairs and min(pairs) < self.cfg.match:
                    return {"ok": False, "reason": "not_same_person"}
                if any(r.get("faces", 1) > 1 for _, r in good[:1]):
                    return {"ok": False, "reason": "more_than_one_face"}
            self._wipe_enrolment(tid)
            for p, r in good:
                self.db.execute(
                    "INSERT INTO id_faces (truck_id, created_at, model, embedding, photo, quality) VALUES (?,?,?,?,?,?)",
                    (tid, now, r["model"] if r else None, self.vault.seal_json(r["embedding"]) if r else None, self.vault.seal(p),
                     json.dumps({k: r.get(k) for k in ("brightness", "sharpness", "det_score", "yaw")}) if r else None),
                )
            self.db.commit()
            self._set_driver(tid, enrol_status="pending", enrolled_at=now, approved_at=None, approved_by=None)
            self.store.log(tid, "id_enrol", {"driver": d["driver_name"], "photos": len(good),
                                             "text": f"{d['driver_name']} enrolled a face photo; waiting for your approval"})
            return {"ok": True, "enrolment": "pending", "photos": len(good), "matched": results is not None}

    def _wipe_enrolment(self, tid: str) -> None:
        self.db.execute("DELETE FROM id_faces WHERE truck_id=?", (tid,))
        self.db.commit()

    def _enrolled(self, tid: str) -> list[list[float]]:
        """The driver's enrolment embeddings for the model in use, computing any that are missing
        (enrolled while matching was off, or with the other model size)."""
        model = self.faces_model()
        rows = self.db.execute("SELECT id, model, embedding, photo FROM id_faces WHERE truck_id=? ORDER BY id", (tid,)).fetchall()
        out, todo = [], []
        for r in rows:
            emb = self.vault.open_json(r["embedding"]) if r["model"] == model else None
            if emb:
                out.append(emb)
            else:
                todo.append(r)
        if todo:
            imgs = [self.vault.open(r["photo"]) for r in todo]
            pairs = [(r, im) for r, im in zip(todo, imgs) if im]
            res = self.faces.analyze([im for _, im in pairs]) if pairs else None
            for (r, _), a in zip(pairs, res or []):
                if a.get("embedding"):
                    self.db.execute("UPDATE id_faces SET model=?, embedding=? WHERE id=?", (a["model"], self.vault.seal_json(a["embedding"]), r["id"]))
                    out.append(a["embedding"])
            self.db.commit()
        return out

    def faces_model(self) -> str:
        from .faces import recognizer_name

        return recognizer_name()

    def snooze(self, cid: str, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        with self.lock:
            c = self._check(cid)
            if c is None or c["status"] not in OPEN:
                return {"ok": False, "reason": "not_open"}
            if (c["snoozes"] or 0) >= self.cfg.max_snoozes:
                return {"ok": False, "reason": "no_more_snoozes"}
            self._set(cid, status="scheduled", due_at=now + self.cfg.snooze_s, snoozes=(c["snoozes"] or 0) + 1)
            return {"ok": True, "due_in_s": self.cfg.snooze_s}

    def submit(self, cid: str, frames: list[bytes], meta: dict | None = None, now: float | None = None) -> dict:
        """The driver app sends the check's photos: [looking at the camera, head turned]."""
        now = self.clock() if now is None else now
        meta = meta or {}
        with self.lock:
            c = self._check(cid)
            if c is None:
                return {"ok": False, "reason": "unknown_check"}
            if c["status"] not in ("prompted", "due"):
                return {"ok": False, "reason": "not_open", "status": c["status"]}
            m = self.motion(c["truck_id"], now)
            if not m["safe"] and m.get("why") == "moving":
                # Never take a result from a moving truck: the phone should have closed the camera.
                self._set(cid, status="due")
                return {"ok": False, "reason": "moving"}
            attempts = (c["attempts"] or 0) + 1
            self._set(cid, attempts=attempts)
        results = self.faces.analyze(frames)  # slow: outside the lock
        with self.lock:
            enrolled = self._enrolled(c["truck_id"]) if results is not None else []
            r = decide(results, enrolled, self.cfg, attempts)
            if r["retry"]:
                self._set(cid, status="prompted", prompted_at=now, result_reason=r["reason"])
                return {"ok": True, "retry": True, "reason": r["reason"], "attempts": attempts}
            keep = {"photo0": self.vault.seal(frames[0]) if frames else None,
                    "photo1": self.vault.seal(frames[1]) if len(frames) > 1 else None}
            c = self._finish(c, r["status"], r["reason"], now, score=r["score"],
                             turn_seen=None if r["turn_seen"] is None else int(r["turn_seen"]), faces=r["faces"],
                             speed_kmh=meta.get("speed_kmh"), lat=meta.get("lat"), lng=meta.get("lng"), **keep)
            # The driver is told only that it is done (or what to fix), never the score or the verdict.
            return {"ok": True, "retry": False, "done": True}

    # ── the fleet desk ──

    def check_now(self, tid: str, by: str = "fleet", now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        with self.lock:
            d = self._driver(tid)
            if d["consent"] != "given":
                return {"ok": False, "reason": "no_consent"}
            c = self._open_check(tid)
            if c and c["status"] in ("due", "prompted"):
                return {"ok": True, "check": c["id"], "already": True}
            if c:
                self._finish(c, "cancelled", "replaced", now)
            with self.store.lock:
                lt = self.store.trucks[tid]
                trip = lt.trip_id if lt.status in ("driving", "paused", "held") else None
            c = self._new_check(tid, "owner", now, trip, now)
            return {"ok": True, "check": c["id"], "waits_for_stop": not self.motion(tid, now)["safe"]}

    def review(self, cid: str, decision: str, by: str = "fleet", note: str = "", now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        if decision not in ("driver", "not_driver"):
            return {"ok": False, "reason": "bad_decision"}
        with self.lock:
            c = self._check(cid)
            if c is None:
                return {"ok": False, "reason": "unknown_check"}
            if c["status"] not in FINAL or c["status"] == "cancelled":
                return {"ok": False, "reason": "not_finished"}
            self._set(cid, decision=decision, decided_at=now, decided_by=by, note=note[:200])
            text = (f"you confirmed it was {c['driver_name']} in the photo" if decision == "driver"
                    else f"you marked the person in the photo as NOT {c['driver_name']}")
            self.store.log(c["truck_id"], "id_review", {"check": cid, "decision": decision, "text": text})
            return {"ok": True}

    def approve(self, tid: str, by: str = "fleet", now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        with self.lock:
            d = self._driver(tid)
            if d["enrol_status"] != "pending":
                return {"ok": False, "reason": "nothing_to_approve"}
            self._set_driver(tid, enrol_status="approved", approved_at=now, approved_by=by)
            self.store.log(tid, "id_enrol", {"approved": True, "text": f"enrolment photo of {d['driver_name']} approved"})
            return {"ok": True}

    def reset(self, tid: str, by: str = "fleet", now: float | None = None) -> dict:
        """Delete the enrolment (a new driver on this truck, or a bad photo). The driver enrols again."""
        now = self.clock() if now is None else now
        with self.lock:
            d = self._driver(tid)
            self._wipe_enrolment(tid)
            self._set_driver(tid, enrol_status="none", enrolled_at=None, approved_at=None, approved_by=None)
            c = self._open_check(tid)
            if c:
                self._finish(c, "cancelled", "reset", now)
            self.store.log(tid, "id_enrol", {"reset": True, "text": f"enrolment of {d['driver_name']} removed; the driver will be asked to enrol again"})
            return {"ok": True}

    def fleet_view(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        self.tick(now)
        with self.lock:
            trucks = {}
            for tid in self.store.trucks:
                d = self._driver(tid)
                c = self._open_check(tid)
                last = self.db.execute(
                    "SELECT id, status, result_reason, score, answered_at, decision FROM id_checks WHERE truck_id=? AND status NOT IN"
                    " ('scheduled','due','prompted','cancelled') ORDER BY answered_at DESC LIMIT 1", (tid,)).fetchone()
                trucks[tid] = {
                    "driver": d["driver_name"], "consent": d["consent"], "enrolment": d["enrol_status"],
                    "enrolled_at": d["enrolled_at"], "has_photo": bool(self.db.execute("SELECT 1 FROM id_faces WHERE truck_id=? LIMIT 1", (tid,)).fetchone()),
                    "open": None if c is None else {"id": c["id"], "status": c["status"], "reason": c["reason"],
                                                    # A scheduled check's time is not shown: it is meant to be a surprise.
                                                    "due": c["status"] != "scheduled", "motion": self.motion(tid, now)},
                    "last": dict(last) if last else None,
                }
            flagged = self.db.execute(
                "SELECT * FROM id_checks WHERE status IN ('unclear','mismatch','no_face','missed','review') AND decision IS NULL"
                " ORDER BY answered_at DESC LIMIT 30").fetchall()
            recent = self.db.execute(
                "SELECT * FROM id_checks WHERE status NOT IN ('scheduled','due','prompted','cancelled') ORDER BY answered_at DESC LIMIT 20").fetchall()
            return {"status": self.status(), "trucks": trucks,
                    "alerts": [self._public(dict(r)) for r in flagged], "recent": [self._public(dict(r)) for r in recent]}

    def _public(self, c: dict) -> dict:
        out = {k: c.get(k) for k in ("id", "truck_id", "driver_name", "reason", "created_at", "answered_at", "status", "result_reason",
                                     "score", "turn_seen", "faces", "speed_kmh", "lat", "lng", "decision", "decided_at", "note", "attempts", "prompts")}
        out["photos"] = int(bool(c.get("photo0"))) + int(bool(c.get("photo1")))
        out["text"] = _event_text(c)
        return out

    def check_photo(self, cid: str, frame: int = 0) -> bytes | None:
        with self.lock:
            c = self._check(cid)
            if c is None:
                return None
            return self.vault.open(c["photo1"] if frame == 1 else c["photo0"])

    def enrol_photo(self, tid: str) -> bytes | None:
        with self.lock:
            r = self.db.execute("SELECT photo FROM id_faces WHERE truck_id=? ORDER BY id LIMIT 1", (tid,)).fetchone()
            return self.vault.open(r["photo"]) if r else None

    # ── retention ──

    def purge(self, now: float | None = None) -> int:
        """Delete check photos past their time. Returns how many checks lost their photos."""
        now = self.clock() if now is None else now
        self._last_purge = now
        with self.lock:
            cur = self.db.execute(
                "UPDATE id_checks SET photo0=NULL, photo1=NULL, purged_at=? WHERE photo0 IS NOT NULL AND ("
                "((status='match' OR decision='driver') AND answered_at < ?) OR answered_at < ?)",
                (now, now - self.cfg.keep_match_h * 3600, now - self.cfg.keep_days * 86400),
            )
            self.db.execute("DELETE FROM id_checks WHERE status='cancelled' AND created_at < ?", (now - 7 * 86400,))
            self.db.commit()
            n = cur.rowcount or 0
            if n:
                logger.info("identity: deleted the photos of {} old checks", n)
            return n


def _event_text(c: dict) -> str:
    who = c.get("driver_name") or "the driver"
    s, r = c.get("status"), c.get("result_reason")
    score = c.get("score")
    sc = f" (similarity {score:.2f})" if isinstance(score, (int, float)) else ""
    return {
        "match": f"photo check passed: {who}{sc}",
        "mismatch": f"photo check: the face does NOT look like {who}{sc}",
        "unclear": {"no_head_turn": f"photo check: looks like {who}{sc}, but no head turn was seen (could be a photo of a photo)",
                    "photos_differ": "photo check: the two photos seem to show different people",
                    }.get(r, f"photo check unsure: may not be {who}{sc}"),
        "no_face": f"photo check: no clear face after several tries ({(r or '').replace('_', ' ')})",
        "missed": {"no_answer": "photo check not answered in time",
                   "trip_ended": "photo check was shown but not answered before the trip ended",
                   "kept_driving": "photo check: the truck kept moving off instead of answering",
                   "app_not_open": "photo check due, but the driver app was not open"}.get(r, "photo check missed"),
        "review": {"no_engine": "photo check taken; automatic matching was unavailable, please look at the photo",
                   "not_enrolled": f"photo check taken, but {who} has no enrolment photo to compare with"}.get(r, "photo check needs a look"),
        "cancelled": "photo check cancelled",
    }.get(s, f"photo check {s}")
