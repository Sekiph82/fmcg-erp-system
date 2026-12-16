"""M60 (INT-120): SDS documents API, mounted under /api/v1/shelf-life/sds (warehouse + quality + shipping read it)."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import require_any_permission
from app.core.deps import get_current_user, require_permission
from app.db.session import get_db
from app.services import sds_service as svc

# warehouse, quality, production and sales/shipping staff read safety data sheets; writing needs quality.edit
router = APIRouter(dependencies=[Depends(require_any_permission(
    ("quality.view", "inventory.view", "shelf_life.view", "production.view", "sales.view", "products.view", "materials.view")))])


class SdsIn(BaseModel):
    product_id: Optional[uuid.UUID] = None
    material_id: Optional[uuid.UUID] = None
    source: str = Field(..., description="formulab | supplier | internal")
    supplier_id: Optional[uuid.UUID] = None
    language: str = Field("en", max_length=10)
    revision_date: date
    revision_label: Optional[str] = Field(None, max_length=50)
    review_due_date: Optional[date] = None
    document_id: Optional[uuid.UUID] = Field(None, description="the uploaded final SDS PDF (documents module)")
    artifact_id: Optional[uuid.UUID] = Field(None, description="a READY ecosystem artifact of kind sds")
    dangerous_goods: bool = False
    un_number: Optional[str] = Field(None, max_length=20)
    hazard_class: Optional[str] = Field(None, max_length=30)
    sds_data: Optional[dict] = None
    note: Optional[str] = None


def _http(e: svc.SdsError):
    return HTTPException(e.status, str(e))


@router.post("", status_code=201, dependencies=[Depends(require_permission("quality", "edit"))])
async def register_sds(data: SdsIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    try:
        return svc.out(await svc.register_sds(db, by_id=user.id, **data.model_dump()))
    except svc.SdsError as e:
        raise _http(e)


@router.get("")
async def list_sds(product_id: Optional[uuid.UUID] = None, material_id: Optional[uuid.UUID] = None, history: bool = False,
                   db: AsyncSession = Depends(get_db)):
    if (product_id is None) == (material_id is None):
        raise HTTPException(422, "give exactly one of product_id / material_id")
    return [svc.out(r) for r in await svc.list_sds(db, product_id=product_id, material_id=material_id, history=history)]


@router.get("/lots/{lot_id}")
async def sds_for_lot(lot_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    try:
        return await svc.current_for_lot(db, lot_id)
    except svc.SdsError as e:
        raise _http(e)


@router.get("/shipments/{shipment_id}")
async def sds_for_shipment(shipment_id: uuid.UUID, all_products: bool = Query(False, description="on request: every product, not only dangerous goods"),
                           db: AsyncSession = Depends(get_db)):
    try:
        return await svc.for_shipment(db, shipment_id, all_products=all_products)
    except svc.SdsError as e:
        raise _http(e)


@router.get("/materials/{material_id}/compare")
async def compare_material(material_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    return await svc.compare_material(db, material_id)


@router.post("/review-sweep", dependencies=[Depends(require_permission("quality", "edit"))])
async def review_sweep(db: AsyncSession = Depends(get_db)):
    return {"notified": await svc.review_sweep(db)}
