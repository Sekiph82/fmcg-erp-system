"""M60 D2-D4 stock adjustments on handheld terminals and the manager approval inbox.

POST /api/v1/stock-adjustments              enter a count / transfer / scrap / sample draw (nothing is booked)
GET  /api/v1/stock-adjustments?scope=to_decide|mine|all&status=
POST /api/v1/stock-adjustments/{id}/decide  {approve, note}   (the responsible role; plant manager above the thresholds)
GET|PUT /api/v1/stock-adjustments/settings  escalation thresholds (KES value, % of book quantity), per company
Scans are resolved by GET /api/v1/barcodes/resolve; this API takes the resolved ids.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_any_permission
from app.core.deps import get_current_user
from app.db.session import get_db
from app.services import stock_adjustments as sa

router = APIRouter()
ENTER = tuple(f"{m}{x}" for m in ("inventory.edit", "inventory.create", "inventory.adjust", "inventory.transfer", "cycle_count.create",
                                  "cycle_count.perform") for x in ("", "_own_scope", "_all"))
SETTINGS_ROLES = {"owner", "admin", "company_admin", "factory_manager"}


class AdjustmentIn(BaseModel):
    reason_code: str = Field(pattern="^(COUNT|TRANSFER|SCRAP|SAMPLE_DRAW|LAB_SAMPLE|LAB_TRIAL|STABILITY)$")
    item_type: str = Field(pattern="^(product|material)$")
    item_id: uuid.UUID
    warehouse_id: uuid.UUID
    location_id: uuid.UUID | None = None
    to_location_id: uuid.UUID | None = None
    lot_id: uuid.UUID | None = None
    lot_number: str | None = Field(default=None, max_length=64)
    quantity: Decimal = Field(ge=0)
    unit: str | None = Field(default=None, max_length=10)       # wire unit (kg, g, L, mL, pcs); default = the item's stock unit
    reason: str = Field(min_length=1, max_length=500)
    reference: str | None = Field(default=None, max_length=64)


class DecisionIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)


class SettingsIn(BaseModel):
    escalate_value_kes: float | None = Field(default=None, ge=0)
    escalate_pct: float | None = Field(default=None, ge=0)


@router.get("/settings")
async def get_settings(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    return await sa.settings_get(db)


@router.put("/settings")
async def put_settings(body: SettingsIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    if not (user.is_superuser or sa._roles(user) & SETTINGS_ROLES):
        raise HTTPException(403, "Only the owner, an administrator or the plant manager sets the approval thresholds.")
    out = await sa.settings_put(db, body.model_dump(exclude_none=True), user.username)
    await db.commit()
    return out


@router.post("", status_code=201)
async def enter(body: AdjustmentIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.inventory import Lot
    from app.models.master import Material, Product, Warehouse
    from app.models.wms import StorageLocation
    from app.services import ecosystem_stock as es
    if not (user.is_superuser or has_any_permission(user, ENTER)):
        raise HTTPException(403, "Stock entry rights are required to enter an adjustment.")
    wh = await db.get(Warehouse, body.warehouse_id)
    item = await db.get(Product if body.item_type == "product" else Material, body.item_id)
    if wh is None or item is None:
        raise HTTPException(404, "Unknown item or warehouse.")

    async def loc(loc_id):
        if loc_id is None:
            return None
        row = await db.get(StorageLocation, loc_id)
        from app.models.wms import WarehouseZone
        z = await db.get(WarehouseZone, row.zone_id) if row else None
        if row is None or z is None or z.warehouse_id != wh.id or not row.is_active:
            raise HTTPException(422, "Unknown or inactive bin for this warehouse.")
        return row
    location, to_location = await loc(body.location_id), await loc(body.to_location_id)
    lot = None
    if body.lot_id or body.lot_number:
        q = select(Lot).where((Lot.product_id if body.item_type == "product" else Lot.material_id) == item.id)
        q = q.where(Lot.id == body.lot_id) if body.lot_id else q.where(Lot.lot_number == body.lot_number)
        lot = (await db.execute(q)).scalars().first()
        if lot is None:
            raise HTTPException(422, "Unknown lot for this item.")
    elif body.item_type == "product":
        lot = await es.resolve_lot(db, "product", item.id, None)      # a lot-tracked product needs one
    qty = body.quantity
    if body.unit:
        try:
            qty = es.to_erp_unit(str(body.quantity), body.unit, item.uom)
        except Exception as exc:
            raise HTTPException(422, getattr(exc, "detail", str(exc))) from exc
    adj = await sa.request(db, reason_code=body.reason_code, item_kind=body.item_type, item=item, warehouse=wh, location=location,
                           to_location=to_location, lot=lot, quantity=qty, reason=body.reason, reference=body.reference, user=user,
                           source="handheld")
    await db.commit()
    return (await sa.labelled(db, [adj]))[0] if adj else {"status": "no_difference", "detail": "The counted quantity equals the book quantity; nothing to approve."}


@router.get("")
async def list_adjustments(scope: str = "to_decide", status: str | None = None, db: AsyncSession = Depends(get_db),
                           user=Depends(get_current_user)):
    if scope not in ("to_decide", "mine", "all"):
        raise HTTPException(422, "scope must be to_decide, mine or all.")
    if scope == "all" and not (user.is_superuser or sa._roles(user) & (SETTINGS_ROLES | set(sa.L1_ROLE.values()))):
        raise HTTPException(403, "Only managers see every adjustment.")
    return await sa.labelled(db, await sa.listing(db, user, scope, status))


@router.post("/{adjustment_id}/decide")
async def decide(adjustment_id: uuid.UUID, body: DecisionIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    adj = await sa.decide(db, adjustment_id, user, body.approve, body.note)
    await db.commit()
    return (await sa.labelled(db, [adj]))[0]
