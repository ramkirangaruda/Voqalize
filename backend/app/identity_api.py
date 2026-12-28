"""HTTP API for the driver photo checks (app/identity.py).

Driver app (the phone):
  GET  /api/identity/trucks/{truck}            consent, enrolment, and "ask for photos now?"
  POST /api/identity/trucks/{truck}/consent    {"accepted": true|false, "lang": "hi"}
  POST /api/identity/trucks/{truck}/enrol      {"photos": [jpeg base64 x 3]}
  POST /api/identity/checks/{id}/photos        {"frames": [looking at camera, head turned], "speed_kmh", "lat", "lng"}
  POST /api/identity/checks/{id}/snooze

Fleet desk (needs the X-Fleet-Key header when FLEET_KEY is set on the server):
  GET  /api/identity/fleet                     every truck's state, alerts to review, recent results
  GET  /api/identity/checks/{id}/photo?frame=0|1
  GET  /api/identity/trucks/{truck}/enrol-photo
  POST /api/identity/checks/{id}/review        {"decision": "driver"|"not_driver", "note": ""}
  POST /api/identity/trucks/{truck}/check-now
  POST /api/identity/trucks/{truck}/approve
  POST /api/identity/trucks/{truck}/reset
"""

from __future__ import annotations

import base64
import binascii
import hmac
import os

from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field

from .identity import IdentityCheck

MAX_PHOTO_B64 = 600_000  # about 450 KB of JPEG; the app sends 640 px photos of about 60 KB


def _jpeg(b64: str) -> bytes:
    if "," in b64[:40]:  # a data: URL
        b64 = b64.split(",", 1)[1]
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "photo is not base64")
    if not data.startswith(b"\xff\xd8"):
        raise HTTPException(400, "photo must be a JPEG")
    return data


class ConsentBody(BaseModel):
    accepted: bool
    lang: str | None = Field(default=None, max_length=8)


class EnrolBody(BaseModel):
    photos: list[str] = Field(min_length=1, max_length=3)


class PhotosBody(BaseModel):
    frames: list[str] = Field(min_length=1, max_length=2)
    speed_kmh: float | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class ReviewBody(BaseModel):
    decision: str = Field(pattern="^(driver|not_driver)$")
    note: str = Field(default="", max_length=200)


def make_router(identity: IdentityCheck) -> APIRouter:
    r = APIRouter(prefix="/api/identity")

    def truck(tid: str) -> str:
        if tid not in identity.store.trucks:
            raise HTTPException(404, "unknown truck")
        return tid

    def fleet(key: str | None) -> None:
        want = os.environ.get("FLEET_KEY")
        if want and not (key and hmac.compare_digest(key, want)):
            raise HTTPException(401, "fleet key needed")

    def photos(items: list[str]) -> list[bytes]:
        if any(len(p) > MAX_PHOTO_B64 for p in items):
            raise HTTPException(413, "photo too large")
        return [_jpeg(p) for p in items]

    # ── driver app ──

    @r.get("/trucks/{tid}")
    def driver_state(tid: str) -> dict:
        return identity.driver_view(truck(tid))

    @r.post("/trucks/{tid}/consent")
    def consent(tid: str, body: ConsentBody) -> dict:
        return identity.consent(truck(tid), body.accepted, body.lang)

    @r.post("/trucks/{tid}/enrol")
    def enrol(tid: str, body: EnrolBody) -> dict:
        return identity.enrol(truck(tid), photos(body.photos))

    @r.post("/checks/{cid}/photos")
    def check_photos(cid: str, body: PhotosBody) -> dict:
        out = identity.submit(cid, photos(body.frames), body.model_dump(exclude={"frames"}))
        if not out["ok"] and out["reason"] == "unknown_check":
            raise HTTPException(404, "unknown check")
        return out

    @r.post("/checks/{cid}/snooze")
    def snooze(cid: str) -> dict:
        return identity.snooze(cid)

    # ── fleet desk ──

    @r.get("/fleet")
    def fleet_view(x_fleet_key: str | None = Header(default=None)) -> dict:
        fleet(x_fleet_key)
        out = identity.fleet_view()
        out["status"]["fleet_key"] = bool(os.environ.get("FLEET_KEY"))
        return out

    @r.get("/checks/{cid}/photo")
    def check_photo(cid: str, frame: int = 0, x_fleet_key: str | None = Header(default=None)) -> Response:
        fleet(x_fleet_key)
        data = identity.check_photo(cid, 1 if frame == 1 else 0)
        if not data:
            raise HTTPException(404, "no photo (deleted after the retention period, or never taken)")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @r.get("/trucks/{tid}/enrol-photo")
    def enrol_photo(tid: str, x_fleet_key: str | None = Header(default=None)) -> Response:
        fleet(x_fleet_key)
        data = identity.enrol_photo(truck(tid))
        if not data:
            raise HTTPException(404, "no enrolment photo")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @r.post("/checks/{cid}/review")
    def review(cid: str, body: ReviewBody, x_fleet_key: str | None = Header(default=None)) -> dict:
        fleet(x_fleet_key)
        out = identity.review(cid, body.decision, "fleet", body.note)
        if not out["ok"] and out["reason"] == "unknown_check":
            raise HTTPException(404, "unknown check")
        return out

    @r.post("/trucks/{tid}/check-now")
    def check_now(tid: str, x_fleet_key: str | None = Header(default=None)) -> dict:
        fleet(x_fleet_key)
        return identity.check_now(truck(tid))

    @r.post("/trucks/{tid}/approve")
    def approve(tid: str, x_fleet_key: str | None = Header(default=None)) -> dict:
        fleet(x_fleet_key)
        return identity.approve(truck(tid))

    @r.post("/trucks/{tid}/reset")
    def reset(tid: str, x_fleet_key: str | None = Header(default=None)) -> dict:
        fleet(x_fleet_key)
        return identity.reset(truck(tid))

    return r
