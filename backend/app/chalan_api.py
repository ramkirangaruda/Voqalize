"""HTTP endpoints for the chalan log and driver shifts (app/chalans.py), used by the fleet desk."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel as _BaseModel, ConfigDict, Field

if TYPE_CHECKING:  # pragma: no cover
    from .store import Store


class BaseModel(_BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, str_max_length=4000)


class ChalanIn(BaseModel):
    truck_id: str | None = None
    plate: str | None = None
    ts: float | None = Field(None, description="Chalan time, Unix seconds (or milliseconds)")
    place: str | None = None
    lat: float | None = None
    lng: float | None = None
    offence: str | None = None
    offence_text: str | None = None
    amount: float | None = None
    chalan_no: str | None = None
    note: str | None = None
    sms: str | None = Field(None, description="The e-challan SMS, pasted; read for any field not given")
    photo: str | None = Field(None, max_length=3_000_000, description="Optional photo as a data URL")


class ChalanChange(BaseModel):
    status: str | None = None
    charged_to: str | None = None
    paid: bool | None = None
    note: str | None = None


class DriverIn(BaseModel):
    driver: str = Field(max_length=80)
    started: float | None = None
    note: str | None = None


def make_router(store: "Store") -> APIRouter:
    r = APIRouter(prefix="/api")
    log = lambda: store.chalans  # noqa: E731 (looked up per call: tests swap the store's log)

    @r.get("/chalans")
    def chalans(truck: str | None = None, limit: int = 100) -> dict:
        return log().list(truck, max(1, min(limit, 500)))

    @r.post("/chalans/parse")
    def parse(text: str = Body(..., embed=True)) -> dict:
        from .chalans import parse_sms

        return parse_sms(text[:4000])

    @r.post("/chalans")
    def add(body: ChalanIn) -> dict:
        data = body.model_dump()
        photo = data.pop("photo", None)
        try:
            c = log().add(data)
        except KeyError as exc:
            raise HTTPException(404, f"no truck {exc}") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if photo:
            try:
                log().add_photo(c["id"], photo)
            except ValueError as exc:
                return {**log().get(c["id"]), "photo_error": str(exc)}
            c = log().get(c["id"])
        return c

    @r.get("/chalans/{cid}")
    def one(cid: str) -> dict:
        c = log().get(cid)
        if c is None:
            raise HTTPException(404, "no such chalan")
        return c

    @r.post("/chalans/{cid}")
    def change(cid: str, body: ChalanChange) -> dict:
        try:
            c = log().update(cid, body.model_dump(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if c is None:
            raise HTTPException(404, "no such chalan")
        return c

    @r.post("/chalans/{cid}/reanalyse")
    def reanalyse(cid: str) -> dict:
        c = log().reanalyse(cid)
        if c is None:
            raise HTTPException(404, "no such chalan")
        return c

    @r.post("/chalans/{cid}/delete")
    def delete(cid: str) -> dict:
        if not log().delete(cid):
            raise HTTPException(404, "no such chalan")
        return {"ok": True}

    @r.post("/chalans/{cid}/photos")
    def add_photo(cid: str, data_url: str = Body(..., embed=True)) -> dict:
        try:
            pid = log().add_photo(cid, data_url)
        except KeyError:
            raise HTTPException(404, "no such chalan") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return {"ok": True, "id": pid}

    @r.get("/chalans/{cid}/photos/{pid}")
    def photo(cid: str, pid: int) -> Response:
        p = log().photo(cid, pid)
        if p is None:
            raise HTTPException(404, "no such photo")
        return Response(p[1], media_type=p[0], headers={"Cache-Control": "private, max-age=86400"})

    @r.get("/drivers")
    def drivers() -> dict:
        return {"trucks": log().drivers()}

    @r.post("/trucks/{truck_id}/driver")
    def set_driver(truck_id: str, body: DriverIn) -> dict:
        try:
            return log().set_driver(truck_id, body.driver, body.started, body.note or "")
        except KeyError:
            raise HTTPException(404, f"no truck {truck_id}") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    return r
