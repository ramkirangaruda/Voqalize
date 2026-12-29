"""Web API for the fuel checks (app/fuel.py). Mounted by main.py with ``bind(store)``."""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel as _BaseModel, ConfigDict, Field

from . import fuelread
from .auth import own_truck


class BaseModel(_BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


router = APIRouter(prefix="/api/fuel")
_store = None


def bind(store) -> APIRouter:
    global _store
    _store = store
    return router


def _book():
    return _store.fuel


def _truck(tid: str) -> None:
    own_truck(tid)
    if tid not in _store.trucks:
        raise HTTPException(404, "unknown truck")


async def _climb(route) -> None:
    """Fetch the climb for a route once, but never hold a page for long."""
    try:
        await asyncio.wait_for(_book().fill_climb(route), timeout=6.0)
    except (asyncio.TimeoutError, Exception):
        pass


@router.get("/trucks/{truck_id}")
async def truck_status(truck_id: str) -> dict:
    _truck(truck_id)
    await _climb(_store.trucks[truck_id].route)
    return _book().truck_status(truck_id)


@router.get("/trucks/{truck_id}/options")
async def option_estimates(truck_id: str, load: str | None = None) -> dict:
    """An estimate for each route choice on offer (or the current route)."""
    _truck(truck_id)
    lt = _store.trucks[truck_id]
    routes = list(lt.options) or ([lt.route] if lt.route else [])
    await asyncio.gather(*(_climb(r) for r in routes))
    return {"options": [_book().estimate(truck_id, r, load=load) for r in routes]}


class Image(BaseModel):
    data: str = Field(max_length=2_100_000)  # base64 JPEG (the page sends about 150 KB)
    head: str | None = Field(default=None, max_length=360_000)  # first bytes of the original file, for its camera time
    from_video: bool = False


class PhotosBody(BaseModel):
    truck: str
    purpose: str = "gauge"
    images: list[Image] = Field(max_length=3)


@router.post("/photos")
async def photos(body: PhotosBody) -> dict:
    _truck(body.truck)
    try:
        return await _book().add_photos(body.truck, body.purpose, [i.model_dump() for i in body.images])
    except (ValueError, fuelread.BadImage) as e:
        raise HTTPException(400, str(e))


@router.get("/photos/{pid}")
def photo(pid: str) -> Response:
    data = _book().photo(pid)
    if data is None:
        raise HTTPException(404, "no such photo")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


class GaugeBody(BaseModel):
    truck: str
    level_frac: float
    stage: str = "spot"
    photos: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=6)
    load: str = ""
    odometer_km: float | None = None
    note: str = Field(default="", max_length=500)


@router.post("/gauge")
def gauge(body: GaugeBody) -> dict:
    _truck(body.truck)
    try:
        return _book().add_gauge(body.truck, body.level_frac, body.stage, body.photos, body.load, body.odometer_km, note=body.note)
    except ValueError as e:
        raise HTTPException(400, str(e))


class RefuelBody(BaseModel):
    truck: str
    litres: float
    amount_inr: float | None = None
    price_inr_l: float | None = None
    full_tank: bool = False
    photos: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=6)
    station: str = Field(default="", max_length=120)
    odometer_km: float | None = None
    note: str = Field(default="", max_length=500)


@router.post("/refuel")
def refuel(body: RefuelBody) -> dict:
    _truck(body.truck)
    try:
        return _book().add_refuel(body.truck, body.litres, body.amount_inr, body.price_inr_l, body.full_tank, body.photos,
                                  body.station, body.odometer_km, note=body.note)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/fleet")
def fleet(days: int = 14) -> dict:
    return _book().fleet_view(days=max(1, min(days, 90)))


@router.get("/alerts")
def alerts(after: int = 0, status: str | None = None, limit: int = 50) -> dict:
    items = _book().alerts(after=after, status=status, limit=max(1, min(limit, 200)))
    return {"alerts": items, "open": sum(1 for a in _book().alerts(limit=200) if a["status"] == "open")}


class DecideBody(BaseModel):
    status: str
    note: str = Field(default="", max_length=500)


@router.post("/alerts/{alert_id}")
def decide(alert_id: int, body: DecideBody) -> dict:
    try:
        return _book().decide(alert_id, body.status, body.note)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/settings")
def settings() -> dict:
    return _book().settings_view()


@router.post("/settings")
def update_settings(body: dict = Body(...)) -> dict:
    try:
        return _book().update_settings(body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
