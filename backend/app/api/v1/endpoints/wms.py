from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional, Any
from datetime import date
import uuid

from app.db.session import get_db
from app.core.deps import get_current_user
from app.crud import wms as crud
from app.services import wms_service as svc
from app.models.wms import (
    StockCountStatus, PickingTaskStatus, PackingStatus, ReplenishmentStatus,
    PickingTask, PackingRecord, ReplenishmentTask,
    HandlingUnit, HandlingUnitItem,
    PickWave,
)
from app.schemas.wms import (
    WarehouseZoneCreate, WarehouseZoneRead,
    StorageLocationCreate, StorageLocationUpdate, StorageLocationRead, ScanLocationResult,
    StockCountCreate, StockCountRead, StockCountDetailRead, StockCountLineRead,
    RecordCountRequest,
    PutawayRequest, QuarantineRequest, ReleaseQuarantineRequest,
    FEFOSuggestion,
    NearExpiryRow, LowStockRow, StockAgingRow, LotTraceResult,
    PutawayRuleCreate, PutawayRuleUpdate, PutawayRuleRead,
    PutawayTaskCreate, PutawayTaskRead,
    PutawayExecuteRequest, PutawayExecutionRead,
    SuggestLocationResult,
    PickingTaskCreate, PickingTaskUpdate, PickingTaskRead,
    PackingRecordCreate, PackingRecordUpdate, PackingRecordRead,
    ReplenishmentTaskCreate, ReplenishmentTaskUpdate, ReplenishmentTaskRead,
    HandlingUnitCreate, HandlingUnitUpdate, HandlingUnitRead, HandlingUnitItemRead,
    PickWaveCreate, PickWaveUpdate, PickWaveRead,
)
from app.models.wms import PutawayTaskStatus, HandlingUnitStatus, PickWaveStatus

router = APIRouter()


def _with_access(row, user, warehouse_id):
    row.access = svc.build_wms_access_hint(user, warehouse_id)
    return row


def _zone_read(zone, user=None) -> WarehouseZoneRead:
    r = WarehouseZoneRead.model_validate(zone)
    if zone.warehouse:
        r.warehouse_name = zone.warehouse.name
    r.location_count = len(zone.locations)
    if user:
        _with_access(r, user, zone.warehouse_id)
    return r


def _location_read(loc, user=None) -> StorageLocationRead:
    r = StorageLocationRead.model_validate(loc)
    if loc.zone:
        r.zone_code = loc.zone.code
        r.zone_name = loc.zone.name
        r.zone_type = loc.zone.zone_type
        if loc.zone.warehouse:
            r.warehouse_id = loc.zone.warehouse.id
            r.warehouse_name = loc.zone.warehouse.name
            if user:
                _with_access(r, user, loc.zone.warehouse.id)
    return r


def _count_read(c, user=None) -> StockCountRead:
    r = StockCountRead.model_validate(c)
    if c.warehouse:
        r.warehouse_name = c.warehouse.name
    if c.zone:
        r.zone_name = c.zone.name
    r.total_lines = len(c.lines)
    r.counted_lines = sum(1 for l in c.lines if l.is_counted)
    if user:
        _with_access(r, user, c.warehouse_id)
    return r


def _count_detail(c, user=None) -> StockCountDetailRead:
    r = StockCountDetailRead.model_validate(c)
    if c.warehouse:
        r.warehouse_name = c.warehouse.name
    if c.zone:
        r.zone_name = c.zone.name
    r.total_lines = len(c.lines)
    r.counted_lines = sum(1 for l in c.lines if l.is_counted)
    if user:
        _with_access(r, user, c.warehouse_id)
    lines = []
    for line in c.lines:
        lr = StockCountLineRead.model_validate(line)
        if line.product:
            lr.product_name = line.product.name
            lr.product_sku = line.product.sku
        if line.material:
            lr.material_name = line.material.name
            lr.material_code = line.material.code
        if line.lot:
            lr.lot_number = line.lot.lot_number
        if line.location:
            lr.location_code = line.location.code
        lines.append(lr)
    r.lines = lines
    return r


def _handling_unit_read(hu, user=None) -> HandlingUnitRead:
    r = HandlingUnitRead.model_validate(hu)
    if hu.warehouse:
        r.warehouse_name = hu.warehouse.name
    if hu.location:
        r.location_code = hu.location.code
    if hu.parent:
        r.parent_license_plate = hu.parent.license_plate
    items = []
    for item in hu.items or []:
        ir = HandlingUnitItemRead.model_validate(item)
        if item.product:
            ir.product_name = item.product.name
        if item.material:
            ir.material_name = item.material.name
        if item.lot:
            ir.lot_number = item.lot.lot_number
        items.append(ir)
    r.items = items
    if user:
        _with_access(r, user, hu.warehouse_id)
    return r


def _pick_wave_read(wave, user=None) -> PickWaveRead:
    r = PickWaveRead.model_validate(wave)
    if wave.warehouse:
        r.warehouse_name = wave.warehouse.name
    r.task_count = len(wave.tasks or [])
    if user:
        _with_access(r, user, wave.warehouse_id)
    return r


# ── Zones ─────────────────────────────────────────────────────────────────────

@router.get("/zones/", response_model=List[WarehouseZoneRead])
async def list_zones(
    warehouse_id: Optional[uuid.UUID] = None,
    skip: int = 0, limit: int = 100,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    zones = await crud.list_zones(db, warehouse_id=warehouse_id, skip=skip, limit=limit)
    return [_zone_read(z, current_user) for z in zones]


@router.post("/zones/", response_model=WarehouseZoneRead, status_code=201)
async def create_zone(
    data: WarehouseZoneCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    svc.ensure_wms_action_allowed(current_user, data.warehouse_id, "edit")
    obj = await crud.create_zone(db, data)
    await db.commit()
    zone = await crud.get_zone(db, obj.id)
    return _zone_read(zone, current_user)


@router.get("/zones/{zone_id}", response_model=WarehouseZoneRead)
async def get_zone(
    zone_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    zone = await crud.get_zone(db, zone_id)
    if not zone:
        raise HTTPException(404, "Zone not found")
    svc.ensure_wms_action_allowed(current_user, zone.warehouse_id, "view")
    return _zone_read(zone, current_user)


# ── Locations ─────────────────────────────────────────────────────────────────

@router.get("/locations/", response_model=List[StorageLocationRead])
async def list_locations(
    zone_id: Optional[uuid.UUID] = None,
    warehouse_id: Optional[uuid.UUID] = None,
    skip: int = 0, limit: int = 200,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    locs = await crud.list_locations(db, zone_id=zone_id, warehouse_id=warehouse_id, skip=skip, limit=limit)
    return [_location_read(l, current_user) for l in locs]


@router.post("/locations/", response_model=StorageLocationRead, status_code=201)
async def create_location(
    data: StorageLocationCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    zone = await crud.get_zone(db, data.zone_id)
    if not zone:
        raise HTTPException(404, "Zone not found")
    svc.ensure_wms_action_allowed(current_user, zone.warehouse_id, "edit")
    obj = await crud.create_location(db, data)
    await db.commit()
    loc = await crud.get_location(db, obj.id)
    return _location_read(loc, current_user)


@router.patch("/locations/{location_id}", response_model=StorageLocationRead)
async def update_location(
    location_id: uuid.UUID,
    data: StorageLocationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    loc = await crud.get_location(db, location_id)
    if not loc:
        raise HTTPException(404, "Location not found")
    if loc.zone:
        svc.ensure_wms_action_allowed(current_user, loc.zone.warehouse_id, "edit")
    loc = await crud.update_location(db, loc, data)
    await db.commit()
    loc = await crud.get_location(db, location_id)
    return _location_read(loc, current_user)


# ── Scan endpoints ─────────────────────────────────────────────────────────────

@router.get("/scan/location/{barcode}", response_model=ScanLocationResult,
            summary="Scan a storage location barcode")
async def scan_location(
    barcode: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.services import barcode_resolver
    found = await barcode_resolver.find_locations(db, barcode)
    loc = await crud.get_location(db, found[0].id) if len(found) == 1 else None
    if not loc:
        raise HTTPException(404, f"No location found with barcode '{barcode}'")

    from sqlalchemy import select as sel
    from app.models.inventory import Stock
    stocks = await db.execute(
        sel(Stock).where(Stock.location_id == loc.id, Stock.quantity_on_hand > 0)
    )
    stock_lines = [
        {
            "stock_type": s.stock_type.value,
            "product_id": str(s.product_id) if s.product_id else None,
            "material_id": str(s.material_id) if s.material_id else None,
            "lot_id": str(s.lot_id) if s.lot_id else None,
            "quantity_on_hand": float(s.quantity_on_hand),
            "quantity_available": float(s.quantity_available),
            "is_blocked": s.is_blocked,
        }
        for s in stocks.scalars()
    ]
    return ScanLocationResult(location=_location_read(loc, current_user), stock_lines=stock_lines)


@router.get("/scan/lot/{lot_number}", summary="Look up a lot by number/barcode")
async def scan_lot(
    lot_number: str,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    from sqlalchemy import select as sel
    from app.models.inventory import Lot, Stock
    from app.services import barcode_resolver
    resolved = await barcode_resolver.resolve(db, lot_number)   # lot number, lot label or GS1 (10) lot
    lot = await db.get(Lot, uuid.UUID(resolved["lot_id"])) if resolved and resolved.get("lot_id") else None
    if not lot:
        raise HTTPException(404, f"Lot '{lot_number}' not found")

    stocks = await db.execute(
        sel(Stock).where(Stock.lot_id == lot.id, Stock.quantity_on_hand > 0)
    )
    return {
        "lot_number": lot.lot_number,
        "batch_number": lot.batch_number,
        "expiry_date": str(lot.expiry_date) if lot.expiry_date else None,
        "manufacture_date": str(lot.manufacture_date) if lot.manufacture_date else None,
        "is_quarantine": lot.is_quarantine,
        "sds": await _lot_sds(db, lot.id),   # M60 INT-120: the current safety data sheets for picking / handling
        "stock_positions": [
            {
                "warehouse_id": str(s.warehouse_id),
                "quantity_on_hand": float(s.quantity_on_hand),
                "quantity_available": float(s.quantity_available),
                "is_blocked": s.is_blocked,
                "location_id": str(s.location_id) if s.location_id else None,
            }
            for s in stocks.scalars()
        ],
    }


async def _lot_sds(db, lot_id) -> dict:
    from app.services import sds_service
    return await sds_service.current_for_lot(db, lot_id)


@router.get("/scan/product/{barcode}", summary="Look up a product by barcode")
async def scan_product(
    barcode: str,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    from sqlalchemy import select as sel
    from app.models.master import Product
    from app.models.inventory import Stock
    from app.services import barcode_resolver
    resolved = await barcode_resolver.resolve(db, barcode)   # barcode, SKU, GTIN or GS1 string
    product = await db.get(Product, uuid.UUID(resolved["product_id"])) if resolved and resolved.get("product_id") else None
    if not product:
        raise HTTPException(404, f"No product with barcode '{barcode}'")
    stocks = await db.execute(sel(Stock).where(Stock.product_id == product.id, Stock.quantity_on_hand > 0))
    return {
        "product_id": str(product.id),
        "sku": product.sku,
        "name": product.name,
        "barcode": product.barcode,
        "uom": product.uom.value,
        "reorder_point": float(product.reorder_point),
        "stock_positions": [
            {
                "warehouse_id": str(s.warehouse_id),
                "lot_id": str(s.lot_id) if s.lot_id else None,
                "quantity_available": float(s.quantity_available),
                "is_blocked": s.is_blocked,
                "location_id": str(s.location_id) if s.location_id else None,
            }
            for s in stocks.scalars()
        ],
    }


# ── WMS Operations ────────────────────────────────────────────────────────────

@router.post("/putaway", summary="Assign stock to a storage location")
async def putaway(
    req: PutawayRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    svc.ensure_wms_action_allowed(current_user, req.warehouse_id, "putaway")
    stock = await svc.putaway(db, req, current_user.id)
    await db.commit()
    return {"message": "Stock assigned to location", "location_id": str(stock.location_id)}


@router.post("/quarantine", summary="Block stock (quarantine)")
async def quarantine(
    req: QuarantineRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    svc.ensure_wms_action_allowed(current_user, req.warehouse_id, "quarantine")
    rows = await svc.quarantine_stock(db, req, current_user.id)
    await db.commit()
    return {"message": f"{len(rows)} stock row(s) quarantined", "blocked_rows": len(rows)}


@router.post("/release", summary="Release quarantined stock")
async def release(
    req: ReleaseQuarantineRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    svc.ensure_wms_action_allowed(current_user, req.warehouse_id, "release")
    rows = await svc.release_quarantine(db, req, current_user.id)
    await db.commit()
    return {"message": f"{len(rows)} stock row(s) released", "released_rows": len(rows)}


@router.get("/fefo", response_model=List[FEFOSuggestion],
            summary="FEFO/FIFO lot suggestions for picking")
async def fefo_suggestions(
    product_id: uuid.UUID,
    warehouse_id: uuid.UUID,
    quantity: float = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    svc.ensure_wms_action_allowed(current_user, warehouse_id, "view")
    return await svc.get_fefo_suggestions(db, product_id, warehouse_id, Decimal(str(quantity)))


# ── Stock Counts ──────────────────────────────────────────────────────────────

@router.get("/counts/", response_model=List[StockCountRead])
async def list_counts(
    warehouse_id: Optional[uuid.UUID] = None,
    status: Optional[StockCountStatus] = None,
    skip: int = 0, limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    counts = await crud.list_counts(db, warehouse_id=warehouse_id, status=status, skip=skip, limit=limit)
    return [_count_read(c, current_user) for c in counts]


@router.post("/counts/", response_model=StockCountRead, status_code=201)
async def create_count(
    data: StockCountCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    svc.ensure_wms_action_allowed(current_user, data.warehouse_id, "approve")
    obj = await crud.create_count(db, data, current_user.id)
    await db.commit()
    c = await crud.get_count(db, obj.id)
    return _count_read(c, current_user)


@router.get("/counts/{count_id}", response_model=StockCountDetailRead)
async def get_count(
    count_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    c = await crud.get_count(db, count_id)
    if not c:
        raise HTTPException(404, "Stock count not found")
    svc.ensure_wms_action_allowed(current_user, c.warehouse_id, "view")
    return _count_detail(c, current_user)


@router.post("/counts/{count_id}/start", response_model=StockCountRead)
async def start_count(
    count_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    c = await crud.get_count(db, count_id)
    if not c:
        raise HTTPException(404, "Count not found")
    svc.ensure_wms_action_allowed(current_user, c.warehouse_id, "approve")
    c = await svc.start_count(db, c)
    await db.commit()
    c = await crud.get_count(db, count_id)
    return _count_read(c, current_user)


@router.post("/counts/{count_id}/lines/{line_id}/record", response_model=StockCountLineRead)
async def record_count_line(
    count_id: uuid.UUID, line_id: uuid.UUID,
    req: RecordCountRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    c = await crud.get_count(db, count_id)
    if not c:
        raise HTTPException(404, "Count not found")
    svc.ensure_wms_action_allowed(current_user, c.warehouse_id, "approve")
    if c.status != StockCountStatus.IN_PROGRESS:
        raise HTTPException(422, "Count is not IN_PROGRESS")
    line = await crud.get_count_line(db, line_id)
    if not line or line.count_id != count_id:
        raise HTTPException(404, "Line not found")
    line = await svc.record_count_line(db, line, req)
    await db.commit()
    return StockCountLineRead.model_validate(line)


@router.post("/counts/{count_id}/submit", response_model=StockCountRead)
async def submit_count(
    count_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    c = await crud.get_count(db, count_id)
    if not c:
        raise HTTPException(404, "Count not found")
    svc.ensure_wms_action_allowed(current_user, c.warehouse_id, "approve")
    c = await svc.submit_count(db, c)
    await db.commit()
    c = await crud.get_count(db, count_id)
    return _count_read(c, current_user)


@router.post("/counts/{count_id}/approve", response_model=StockCountRead)
async def approve_count(
    count_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    c = await crud.get_count(db, count_id)
    if not c:
        raise HTTPException(404, "Count not found")
    svc.ensure_wms_action_allowed(current_user, c.warehouse_id, "approve")
    c = await svc.approve_count(db, c, current_user.id)
    await db.commit()
    c = await crud.get_count(db, count_id)
    return _count_read(c, current_user)


@router.post("/counts/{count_id}/cancel", response_model=StockCountRead)
async def cancel_count(
    count_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    c = await crud.get_count(db, count_id)
    if not c:
        raise HTTPException(404, "Count not found")
    svc.ensure_wms_action_allowed(current_user, c.warehouse_id, "approve")
    c = await svc.cancel_count(db, c)
    await db.commit()
    c = await crud.get_count(db, count_id)
    return _count_read(c, current_user)


# ── Reports ───────────────────────────────────────────────────────────────────

@router.get("/reports/near-expiry", response_model=List[NearExpiryRow])
async def near_expiry_report(
    days_ahead: int = Query(30, ge=1, le=365),
    warehouse_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    return await svc.get_near_expiry_report(db, days_ahead=days_ahead, warehouse_id=warehouse_id)


@router.get("/reports/low-stock", response_model=List[LowStockRow])
async def low_stock_report(
    warehouse_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    return await svc.get_low_stock_report(db, warehouse_id=warehouse_id)


@router.get("/reports/aging", response_model=List[StockAgingRow])
async def stock_aging_report(
    warehouse_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    return await svc.get_stock_aging_report(db, warehouse_id=warehouse_id)


@router.get("/reports/lot-trace/{lot_number}", response_model=LotTraceResult)
async def lot_trace_report(
    lot_number: str,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    return await svc.get_lot_trace(db, lot_number)


@router.get("/reports/movement-ledger")
async def movement_ledger(
    warehouse_id: Optional[uuid.UUID] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    movement_type: Optional[str] = None,
    skip: int = 0,
    limit: int = 200,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    return await svc.get_movement_ledger(
        db, warehouse_id=warehouse_id,
        date_from=date_from, date_to=date_to,
        movement_type=movement_type,
        skip=skip, limit=limit,
    )


# ── Putaway Rule endpoints ────────────────────────────────────────────────────

def _rule_read(rule) -> PutawayRuleRead:
    r = PutawayRuleRead.model_validate(rule)
    if rule.warehouse:
        r.warehouse_name = rule.warehouse.name
    if rule.zone:
        r.zone_name = rule.zone.name
    if rule.location:
        r.location_code = rule.location.code
    if rule.product:
        r.product_name = rule.product.name
    return r


def _task_read(task) -> PutawayTaskRead:
    r = PutawayTaskRead.model_validate(task)
    if task.warehouse:
        r.warehouse_name = task.warehouse.name
    if task.product:
        r.product_name = task.product.name
        r.product_sku = task.product.sku
    if task.material:
        r.material_name = task.material.name
    if task.suggested_location:
        r.suggested_location_code = task.suggested_location.code
    if task.assignee:
        r.assignee_name = task.assignee.username
    return r


@router.get("/putaway/rules", response_model=List[PutawayRuleRead])
async def list_putaway_rules(
    warehouse_id: Optional[uuid.UUID] = None,
    is_active: Optional[bool] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    rules = await crud.list_putaway_rules(db, warehouse_id=warehouse_id, is_active=is_active)
    return [_rule_read(r) for r in rules]


@router.post("/putaway/rules", response_model=PutawayRuleRead, status_code=201)
async def create_putaway_rule(
    data: PutawayRuleCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    obj = await crud.create_putaway_rule(db, data)
    await db.commit()
    rule = await crud.get_putaway_rule(db, obj.id)
    return _rule_read(rule)


@router.patch("/putaway/rules/{rule_id}", response_model=PutawayRuleRead)
async def update_putaway_rule(
    rule_id: uuid.UUID,
    data: PutawayRuleUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    rule = await crud.get_putaway_rule(db, rule_id)
    if not rule:
        raise HTTPException(404, "Rule not found")
    rule = await crud.update_putaway_rule(db, rule, data)
    await db.commit()
    rule = await crud.get_putaway_rule(db, rule_id)
    return _rule_read(rule)


# ── Putaway Task endpoints ────────────────────────────────────────────────────

@router.get("/putaway/tasks", response_model=List[PutawayTaskRead])
async def list_putaway_tasks(
    warehouse_id: Optional[uuid.UUID] = None,
    status: Optional[PutawayTaskStatus] = None,
    skip: int = 0, limit: int = 100,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    tasks = await crud.list_putaway_tasks(db, warehouse_id=warehouse_id, status=status, skip=skip, limit=limit)
    return [_task_read(t) for t in tasks]


@router.post("/putaway/tasks", response_model=PutawayTaskRead, status_code=201)
async def create_putaway_task(
    data: PutawayTaskCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    task = await svc.create_putaway_task_from_receipt(db, data, current_user.id)
    await db.commit()
    task = await crud.get_putaway_task(db, task.id)
    return _task_read(task)


@router.get("/putaway/tasks/{task_id}", response_model=PutawayTaskRead)
async def get_putaway_task(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    task = await crud.get_putaway_task(db, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    return _task_read(task)


@router.post("/putaway/tasks/{task_id}/execute", response_model=PutawayExecutionRead)
async def execute_putaway_task(
    task_id: uuid.UUID,
    req: PutawayExecuteRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    task = await crud.get_putaway_task(db, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    execution = await svc.execute_putaway_task(db, task, req, current_user.id)
    await db.commit()
    await db.refresh(execution)
    r = PutawayExecutionRead.model_validate(execution)
    if execution.actual_location:
        r.actual_location_code = execution.actual_location.code
    return r


# ── Suggest location ──────────────────────────────────────────────────────────

@router.get("/putaway/suggest", response_model=SuggestLocationResult)
async def suggest_location(
    warehouse_id: uuid.UUID,
    product_id: Optional[uuid.UUID] = None,
    material_id: Optional[uuid.UUID] = None,
    category: Optional[str] = None,
    weight_kg: Optional[float] = None,
    volume_m3: Optional[float] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    from decimal import Decimal as D
    return await svc.suggest_putaway_location(
        db,
        warehouse_id=warehouse_id,
        product_id=product_id,
        material_id=material_id,
        category=category,
        weight_kg=D(str(weight_kg)) if weight_kg else None,
        volume_m3=D(str(volume_m3)) if volume_m3 else None,
    )


# ── AI Agents ─────────────────────────────────────────────────────────────────

@router.get("/putaway/ai/space-optimizer")
async def ai_space_optimizer(
    warehouse_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    return await svc.ai_space_optimizer(db, warehouse_id)


@router.get("/putaway/ai/efficiency")
async def ai_putaway_efficiency(
    warehouse_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    return await svc.ai_putaway_efficiency(db, warehouse_id)


# Fix missing import
from decimal import Decimal  # noqa: E402
from datetime import datetime, timezone as _tz


# ── Picking Tasks ──────────────────────────────────────────────────────────────

# Handling Units

def _handling_unit_options():
    from sqlalchemy.orm import selectinload

    return (
        selectinload(HandlingUnit.warehouse),
        selectinload(HandlingUnit.location),
        selectinload(HandlingUnit.parent),
        selectinload(HandlingUnit.items).selectinload(HandlingUnitItem.product),
        selectinload(HandlingUnit.items).selectinload(HandlingUnitItem.material),
        selectinload(HandlingUnit.items).selectinload(HandlingUnitItem.lot),
    )


@router.get("/handling-units", response_model=List[HandlingUnitRead])
async def list_handling_units(
    warehouse_id: Optional[uuid.UUID] = None,
    status: Optional[HandlingUnitStatus] = None,
    limit: int = Query(200, le=500),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select

    if warehouse_id:
        svc.ensure_wms_action_allowed(current_user, warehouse_id, "view")
    q = select(HandlingUnit).options(*_handling_unit_options())
    if warehouse_id:
        q = q.where(HandlingUnit.warehouse_id == warehouse_id)
    if status:
        q = q.where(HandlingUnit.status == status)
    result = await db.execute(q.order_by(HandlingUnit.created_at.desc()).limit(limit))
    rows = [_handling_unit_read(hu, current_user) for hu in result.scalars().all()]
    return [row for row in rows if row.access and row.access.can_view]


@router.post("/handling-units", response_model=HandlingUnitRead, status_code=201)
async def create_handling_unit(
    body: HandlingUnitCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select

    svc.ensure_wms_action_allowed(current_user, body.warehouse_id, "putaway")
    hu = await svc.create_handling_unit(db, body, current_user.id)
    await db.commit()
    result = await db.execute(select(HandlingUnit).options(*_handling_unit_options()).where(HandlingUnit.id == hu.id))
    return _handling_unit_read(result.scalar_one(), current_user)


@router.get("/handling-units/{handling_unit_id}", response_model=HandlingUnitRead)
async def get_handling_unit(
    handling_unit_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select

    result = await db.execute(select(HandlingUnit).options(*_handling_unit_options()).where(HandlingUnit.id == handling_unit_id))
    hu = result.scalar_one_or_none()
    if not hu:
        raise HTTPException(404, "Handling unit not found")
    svc.ensure_wms_action_allowed(current_user, hu.warehouse_id, "view")
    return _handling_unit_read(hu, current_user)


@router.patch("/handling-units/{handling_unit_id}", response_model=HandlingUnitRead)
async def update_handling_unit(
    handling_unit_id: uuid.UUID,
    body: HandlingUnitUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select

    result = await db.execute(select(HandlingUnit).options(*_handling_unit_options()).where(HandlingUnit.id == handling_unit_id))
    hu = result.scalar_one_or_none()
    if not hu:
        raise HTTPException(404, "Handling unit not found")
    svc.ensure_wms_action_allowed(current_user, hu.warehouse_id, "edit")
    hu = await svc.update_handling_unit(db, hu, body)
    await db.commit()
    result = await db.execute(select(HandlingUnit).options(*_handling_unit_options()).where(HandlingUnit.id == hu.id))
    return _handling_unit_read(result.scalar_one(), current_user)


# Pick Waves

def _pick_wave_options():
    from sqlalchemy.orm import selectinload

    return (
        selectinload(PickWave.warehouse),
        selectinload(PickWave.tasks),
    )


@router.get("/pick-waves", response_model=List[PickWaveRead])
async def list_pick_waves(
    warehouse_id: Optional[uuid.UUID] = None,
    status: Optional[PickWaveStatus] = None,
    limit: int = Query(200, le=500),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select

    if warehouse_id:
        svc.ensure_wms_action_allowed(current_user, warehouse_id, "view")
    q = select(PickWave).options(*_pick_wave_options())
    if warehouse_id:
        q = q.where(PickWave.warehouse_id == warehouse_id)
    if status:
        q = q.where(PickWave.status == status)
    result = await db.execute(q.order_by(PickWave.created_at.desc()).limit(limit))
    rows = [_pick_wave_read(wave, current_user) for wave in result.scalars().all()]
    return [row for row in rows if row.access and row.access.can_view]


@router.post("/pick-waves", response_model=PickWaveRead, status_code=201)
async def create_pick_wave(
    body: PickWaveCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select

    svc.ensure_wms_action_allowed(current_user, body.warehouse_id, "pick")
    wave = await svc.create_pick_wave(db, body, current_user.id)
    await db.commit()
    result = await db.execute(select(PickWave).options(*_pick_wave_options()).where(PickWave.id == wave.id))
    return _pick_wave_read(result.scalar_one(), current_user)


@router.get("/pick-waves/{wave_id}", response_model=PickWaveRead)
async def get_pick_wave(
    wave_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select

    result = await db.execute(select(PickWave).options(*_pick_wave_options()).where(PickWave.id == wave_id))
    wave = result.scalar_one_or_none()
    if not wave:
        raise HTTPException(404, "Pick wave not found")
    svc.ensure_wms_action_allowed(current_user, wave.warehouse_id, "view")
    return _pick_wave_read(wave, current_user)


@router.patch("/pick-waves/{wave_id}", response_model=PickWaveRead)
async def update_pick_wave(
    wave_id: uuid.UUID,
    body: PickWaveUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select

    result = await db.execute(select(PickWave).options(*_pick_wave_options()).where(PickWave.id == wave_id))
    wave = result.scalar_one_or_none()
    if not wave:
        raise HTTPException(404, "Pick wave not found")
    svc.ensure_wms_action_allowed(current_user, wave.warehouse_id, "pick")
    wave = await svc.update_pick_wave(db, wave, body, current_user.id)
    await db.commit()
    result = await db.execute(select(PickWave).options(*_pick_wave_options()).where(PickWave.id == wave.id))
    return _pick_wave_read(result.scalar_one(), current_user)


@router.get("/picking/tasks", response_model=List[PickingTaskRead])
async def list_picking_tasks(
    warehouse_id: Optional[uuid.UUID] = None,
    status: Optional[PickingTaskStatus] = None,
    assigned_to_id: Optional[uuid.UUID] = None,
    limit: int = Query(200, le=500),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    if warehouse_id and not svc.build_wms_access_hint(current_user, warehouse_id).can_pick:
        svc.ensure_wms_action_allowed(current_user, warehouse_id, "view")  # pickers may filter by their warehouse too
    q = select(PickingTask).options(
        selectinload(PickingTask.product),
        selectinload(PickingTask.lot),
        selectinload(PickingTask.from_location),
        selectinload(PickingTask.warehouse),
        selectinload(PickingTask.assigned_to),
        selectinload(PickingTask.wave),
    )
    if warehouse_id:
        q = q.where(PickingTask.warehouse_id == warehouse_id)
    if status:
        q = q.where(PickingTask.status == status)
    if assigned_to_id:
        q = q.where(PickingTask.assigned_to_id == assigned_to_id)
    result = await db.execute(q.order_by(PickingTask.created_at.desc()).limit(limit))
    tasks = result.scalars().all()
    from app.models.sales import Invoice, Shipment
    from app.services.invoice_delivery_service import PARCEL_NOTE

    ship_ids = {t.shipment_id for t in tasks if t.shipment_id}
    parcel = dict((await db.execute(select(Shipment.id, Invoice.invoice_no).join(Invoice, Invoice.so_id == Shipment.so_id)
                                    .where(Shipment.id.in_(ship_ids), Invoice.notes == PARCEL_NOTE))).all()) if ship_ids else {}
    rows = []
    for t in tasks:
        r = PickingTaskRead.model_validate(t)
        r.parcel_invoice_no = parcel.get(t.shipment_id)
        r.product_name = t.product.name if t.product else None
        r.lot_number = t.lot.lot_number if t.lot else None
        r.from_location_code = t.from_location.code if t.from_location else None
        r.warehouse_name = t.warehouse.name if t.warehouse else None
        r.assignee_name = t.assigned_to.full_name if t.assigned_to else None
        r.wave_no = t.wave.wave_no if t.wave else None
        _with_access(r, current_user, t.warehouse_id)
        if r.access.can_view or r.access.can_pick:  # a picker sees the work without the whole inventory module
            rows.append(r)
    return rows


@router.get("/picking/tasks/{task_id}/parcel-invoice")
async def picking_task_parcel_invoice(task_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                                      current_user=Depends(get_current_user)):
    """The invoice to print for the parcel of a marketplace order: only for someone who may pick or view this task."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models.sales import Customer, Invoice, Shipment
    from app.services.invoice_delivery_service import PARCEL_NOTE

    task = await db.get(PickingTask, task_id)
    if task is None or task.shipment_id is None:
        raise HTTPException(404, "No parcel invoice for this task")
    hint = svc.build_wms_access_hint(current_user, task.warehouse_id)
    if not (hint.can_view or hint.can_pick):
        raise HTTPException(403, "Not allowed for this warehouse")
    inv = (await db.execute(select(Invoice).options(selectinload(Invoice.lines))
                            .join(Shipment, Shipment.so_id == Invoice.so_id)
                            .where(Shipment.id == task.shipment_id, Invoice.notes == PARCEL_NOTE))).scalar_one_or_none()
    if inv is None:
        raise HTTPException(404, "No parcel invoice for this task")
    cust = await db.get(Customer, inv.customer_id)
    return {"invoice_no": inv.invoice_no, "invoice_date": str(inv.invoice_date), "currency": inv.currency,
            "customer": cust.name if cust else None, "subtotal": float(inv.subtotal), "tax_amount": float(inv.tax_amount),
            "total_amount": float(inv.total_amount),
            "lines": [{"description": l.description, "quantity": float(l.quantity), "unit_price": float(l.unit_price),
                       "discount_pct": float(l.discount_pct or 0), "line_total": float(l.line_total)} for l in inv.lines]}


@router.post("/picking/tasks", response_model=PickingTaskRead, status_code=201)
async def create_picking_task(
    body: PickingTaskCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy.orm import selectinload
    svc.ensure_wms_action_allowed(current_user, body.warehouse_id, "pick")
    task = PickingTask(**body.model_dump())
    db.add(task)
    await db.commit()
    await db.refresh(task)
    from sqlalchemy import select
    result = await db.execute(
        select(PickingTask).options(
            selectinload(PickingTask.product),
            selectinload(PickingTask.lot),
            selectinload(PickingTask.from_location),
            selectinload(PickingTask.warehouse),
            selectinload(PickingTask.assigned_to),
            selectinload(PickingTask.wave),
        ).where(PickingTask.id == task.id)
    )
    t = result.scalar_one()
    r = PickingTaskRead.model_validate(t)
    r.product_name = t.product.name if t.product else None
    r.warehouse_name = t.warehouse.name if t.warehouse else None
    r.wave_no = t.wave.wave_no if t.wave else None
    _with_access(r, current_user, t.warehouse_id)
    return r


@router.patch("/picking/tasks/{task_id}", response_model=PickingTaskRead)
async def update_picking_task(
    task_id: uuid.UUID,
    body: PickingTaskUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    result = await db.execute(select(PickingTask).where(PickingTask.id == task_id))
    task = result.scalar_one_or_none()
    if not task:
        raise HTTPException(404, "Picking task not found")
    svc.ensure_wms_action_allowed(current_user, task.warehouse_id, "pick")
    if not svc.can_change_wms_status("picking_task", task.status, body.status):
        raise HTTPException(422, "Packed or cancelled picking tasks are locked")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(task, k, v)
    if body.status == PickingTaskStatus.IN_PROGRESS and not task.started_at:
        task.started_at = datetime.now(_tz.utc)
    if body.status == PickingTaskStatus.PICKED and not task.completed_at:
        task.completed_at = datetime.now(_tz.utc)
    await db.commit()
    result = await db.execute(
        select(PickingTask).options(
            selectinload(PickingTask.product),
            selectinload(PickingTask.warehouse),
            selectinload(PickingTask.wave),
        ).where(PickingTask.id == task_id)
    )
    t = result.scalar_one()
    r = PickingTaskRead.model_validate(t)
    r.product_name = t.product.name if t.product else None
    r.warehouse_name = t.warehouse.name if t.warehouse else None
    r.wave_no = t.wave.wave_no if t.wave else None
    _with_access(r, current_user, t.warehouse_id)
    return r


# ── Packing Records ────────────────────────────────────────────────────────────

@router.get("/packing/records", response_model=List[PackingRecordRead])
async def list_packing_records(
    warehouse_id: Optional[uuid.UUID] = None,
    status: Optional[PackingStatus] = None,
    limit: int = Query(200, le=500),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    if warehouse_id:
        svc.ensure_wms_action_allowed(current_user, warehouse_id, "view")
    q = select(PackingRecord).options(selectinload(PackingRecord.warehouse))
    if warehouse_id:
        q = q.where(PackingRecord.warehouse_id == warehouse_id)
    if status:
        q = q.where(PackingRecord.status == status)
    result = await db.execute(q.order_by(PackingRecord.created_at.desc()).limit(limit))
    records = result.scalars().all()
    rows = []
    for rec in records:
        r = PackingRecordRead.model_validate(rec)
        r.warehouse_name = rec.warehouse.name if rec.warehouse else None
        _with_access(r, current_user, rec.warehouse_id)
        if r.access.can_view:
            rows.append(r)
    return rows


@router.post("/packing/records", response_model=PackingRecordRead, status_code=201)
async def create_packing_record(
    body: PackingRecordCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    svc.ensure_wms_action_allowed(current_user, body.warehouse_id, "pack")
    record = PackingRecord(**body.model_dump(), packed_by_id=current_user.id)
    db.add(record)
    await db.commit()
    await db.refresh(record)
    r = PackingRecordRead.model_validate(record)
    _with_access(r, current_user, record.warehouse_id)
    return r


@router.patch("/packing/records/{record_id}", response_model=PackingRecordRead)
async def update_packing_record(
    record_id: uuid.UUID,
    body: PackingRecordUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    result = await db.execute(select(PackingRecord).where(PackingRecord.id == record_id))
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(404, "Packing record not found")
    svc.ensure_wms_action_allowed(current_user, record.warehouse_id, "pack")
    if not svc.can_change_wms_status("packing_record", record.status, body.status):
        raise HTTPException(422, "Closed packing records are locked")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(record, k, v)
    if body.status == PackingStatus.CLOSED and not record.packed_at:
        record.packed_at = datetime.now(_tz.utc)
        record.packed_by_id = current_user.id
    await db.commit()
    await db.refresh(record)
    r = PackingRecordRead.model_validate(record)
    _with_access(r, current_user, record.warehouse_id)
    return r


# ── Replenishment Tasks ────────────────────────────────────────────────────────

@router.get("/replenishment/tasks", response_model=List[ReplenishmentTaskRead])
async def list_replenishment_tasks(
    warehouse_id: Optional[uuid.UUID] = None,
    status: Optional[ReplenishmentStatus] = None,
    limit: int = Query(200, le=500),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    if warehouse_id:
        svc.ensure_wms_action_allowed(current_user, warehouse_id, "view")
    q = select(ReplenishmentTask).options(
        selectinload(ReplenishmentTask.warehouse),
        selectinload(ReplenishmentTask.location),
        selectinload(ReplenishmentTask.product),
    )
    if warehouse_id:
        q = q.where(ReplenishmentTask.warehouse_id == warehouse_id)
    if status:
        q = q.where(ReplenishmentTask.status == status)
    result = await db.execute(q.order_by(ReplenishmentTask.created_at.desc()).limit(limit))
    tasks = result.scalars().all()
    rows = []
    for t in tasks:
        r = ReplenishmentTaskRead.model_validate(t)
        r.warehouse_name = t.warehouse.name if t.warehouse else None
        r.location_code = t.location.code if t.location else None
        r.product_name = t.product.name if t.product else None
        _with_access(r, current_user, t.warehouse_id)
        if r.access.can_view:
            rows.append(r)
    return rows


@router.post("/replenishment/tasks", response_model=ReplenishmentTaskRead, status_code=201)
async def create_replenishment_task(
    body: ReplenishmentTaskCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    svc.ensure_wms_action_allowed(current_user, body.warehouse_id, "replenish")
    task = ReplenishmentTask(**body.model_dump())
    db.add(task)
    await db.commit()
    await db.refresh(task)
    r = ReplenishmentTaskRead.model_validate(task)
    _with_access(r, current_user, task.warehouse_id)
    return r


@router.patch("/replenishment/tasks/{task_id}", response_model=ReplenishmentTaskRead)
async def update_replenishment_task(
    task_id: uuid.UUID,
    body: ReplenishmentTaskUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(ReplenishmentTask).options(
            selectinload(ReplenishmentTask.warehouse),
            selectinload(ReplenishmentTask.location),
            selectinload(ReplenishmentTask.product),
        ).where(ReplenishmentTask.id == task_id)
    )
    task = result.scalar_one_or_none()
    if not task:
        raise HTTPException(404, "Replenishment task not found")
    svc.ensure_wms_action_allowed(current_user, task.warehouse_id, "replenish")
    if not svc.can_change_wms_status("replenishment_task", task.status, body.status):
        raise HTTPException(422, "Completed or cancelled replenishment tasks are locked")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(task, k, v)
    if body.status == ReplenishmentStatus.COMPLETED and not task.completed_at:
        task.completed_at = datetime.now(_tz.utc)
    await db.commit()
    await db.refresh(task)
    r = ReplenishmentTaskRead.model_validate(task)
    r.warehouse_name = task.warehouse.name if task.warehouse else None
    r.location_code = task.location.code if task.location else None
    r.product_name = task.product.name if task.product else None
    _with_access(r, current_user, task.warehouse_id)
    return r


from decimal import Decimal  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402


# ── Scan-driven floor execution (M38.S06): the picker / putaway operator scans location and item ────────────

class ScanPickIn(BaseModel):
    location_code: str = Field(min_length=1, max_length=100)
    item_code: str = Field(min_length=1, max_length=100)
    picked_qty: Decimal = Field(ge=0, le=Decimal("1000000"))
    short_reason: Optional[str] = Field(default=None, max_length=500)
    fefo_override_reason: Optional[str] = Field(default=None, max_length=500)


class ScanPutawayIn(BaseModel):
    location_code: str = Field(min_length=1, max_length=100)
    item_code: str = Field(min_length=1, max_length=100)
    override_reason: Optional[str] = Field(default=None, max_length=500)


async def _scan_location(db: AsyncSession, warehouse_id, code: str):
    from app.services import barcode_resolver

    rows = await barcode_resolver.find_locations(db, code, warehouse_id)
    if len(rows) != 1:
        raise HTTPException(422, "Scanned location is not a location of this warehouse." if not rows else
                            "Location code is ambiguous; scan the location barcode.")
    return rows[0]


async def _scan_item(db: AsyncSession, code: str, *, product_id=None, material_id=None, lot_number=None) -> None:
    """The scanned item must be the task's product / material (barcode, SKU, code, GTIN or a GS1 case label, all
    through the shared resolver); a scanned lot must be the task's lot."""
    from app.services import barcode_resolver

    resolved = await barcode_resolver.resolve(db, code, product_ids=[product_id] if product_id else None,
                                              material_ids=[material_id] if material_id else None)
    if not barcode_resolver.same_item(resolved, product_id=product_id, material_id=material_id):
        raise HTTPException(422, "Scanned item is not the item of this task (scan the product barcode).")
    scanned_lot = resolved.get("lot_number")
    if lot_number and scanned_lot and scanned_lot != lot_number:
        raise HTTPException(422, f"Wrong lot: scanned {scanned_lot}, this task is lot {lot_number}.")


@router.post("/picking/tasks/{task_id}/scan-confirm", response_model=PickingTaskRead)
async def scan_confirm_pick(task_id: uuid.UUID, body: ScanPickIn, db: AsyncSession = Depends(get_db),
                            current_user=Depends(get_current_user)):
    """Picker confirms a pick by scanning the pick location and the item; a short pick needs a reason."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    task = (await db.execute(select(PickingTask).options(selectinload(PickingTask.product), selectinload(PickingTask.lot),
                                                         selectinload(PickingTask.from_location), selectinload(PickingTask.warehouse),
                                                         selectinload(PickingTask.wave))
                             .where(PickingTask.id == task_id).with_for_update(of=PickingTask))).scalar_one_or_none()
    if task is None:
        raise HTTPException(404, "Picking task not found")
    svc.ensure_wms_action_allowed(current_user, task.warehouse_id, "pick")
    if task.status not in (PickingTaskStatus.PENDING, PickingTaskStatus.IN_PROGRESS):
        raise HTTPException(409, f"Task is {task.status.value.lower()}.")
    if task.assigned_to_id and task.assigned_to_id != current_user.id:
        raise HTTPException(403, "This task is assigned to someone else.")
    loc = await _scan_location(db, task.warehouse_id, body.location_code)
    if task.from_location_id and loc.id != task.from_location_id:
        raise HTTPException(422, f"Wrong location: pick from {task.from_location.code}.")
    p = task.product
    await _scan_item(db, body.item_code, product_id=task.product_id, lot_number=task.lot.lot_number if task.lot else None)
    await svc.enforce_fefo_pick(db, task, loc.id, current_user, body.fefo_override_reason)
    if body.picked_qty > task.requested_qty:
        raise HTTPException(422, "Picked quantity is more than requested.")
    if body.picked_qty < task.requested_qty and not (body.short_reason or "").strip():
        raise HTTPException(422, "Short pick: give the reason (e.g. not enough stock in the location).")
    now = datetime.now(_tz.utc)
    task.picked_qty, task.status = body.picked_qty, PickingTaskStatus.PICKED
    task.started_at, task.completed_at = task.started_at or now, now
    task.assigned_to_id = task.assigned_to_id or current_user.id
    if body.short_reason:
        task.notes = ((task.notes + "\n") if task.notes else "") + f"Short pick {body.picked_qty}/{task.requested_qty}: {body.short_reason}"
    if task.shipment_id and body.picked_qty >= task.requested_qty:
        # a full pick of a sales shipment's task picks its line (shipment -> PACKED when all are); a short pick leaves
        # the line open for the office to adjust (the task notes say how many were found)
        from app.models.sales import ShipmentLine
        from app.services import sales_service
        q = select(ShipmentLine).where(
            ShipmentLine.shipment_id == task.shipment_id, ShipmentLine.product_id == task.product_id,
            ShipmentLine.quantity == task.requested_qty, ShipmentLine.is_picked.is_(False))
        if task.lot_id:
            q = q.where(ShipmentLine.lot_id == task.lot_id)
        line = (await db.execute(q.order_by(ShipmentLine.id).limit(1))).scalar_one_or_none()
        if line is not None:
            await sales_service.pick_line(db, line, current_user.id)
    await db.commit()
    r = PickingTaskRead.model_validate(task)
    r.product_name, r.warehouse_name = (p.name if p else None), (task.warehouse.name if task.warehouse else None)
    r.from_location_code = task.from_location.code if task.from_location else None
    _with_access(r, current_user, task.warehouse_id)
    return r


@router.post("/putaway/tasks/{task_id}/scan-execute", response_model=PutawayExecutionRead)
async def scan_execute_putaway(task_id: uuid.UUID, body: ScanPutawayIn, db: AsyncSession = Depends(get_db),
                               current_user=Depends(get_current_user)):
    """Operator puts stock away by scanning the item and the target location (must be in the task's warehouse)."""
    from app.schemas.wms import PutawayExecuteRequest

    from sqlalchemy import select

    from app.models.wms import PutawayTask

    locked = (await db.execute(select(PutawayTask.id).where(PutawayTask.id == task_id).with_for_update())).scalar_one_or_none()
    task = await crud.get_putaway_task(db, task_id) if locked else None  # row lock: a double scan cannot execute twice
    if not task:
        raise HTTPException(404, "Task not found")
    if task.status.value in ("COMPLETED", "CANCELLED"):
        raise HTTPException(409, f"Task is {task.status.value.lower()}.")
    svc.ensure_wms_action_allowed(current_user, task.warehouse_id, "putaway")
    if task.assigned_to and task.assigned_to != current_user.id:
        raise HTTPException(403, "This task is assigned to someone else.")
    await _scan_item(db, body.item_code, product_id=task.product_id, material_id=task.material_id,
                     lot_number=task.lot_number)
    loc = await _scan_location(db, task.warehouse_id, body.location_code)
    execution = await svc.execute_putaway_task(db, task, PutawayExecuteRequest(
        actual_location_id=loc.id, override_reason=body.override_reason, notes="scan-confirmed"), current_user.id,
        require_stock=True)
    await db.commit()
    await db.refresh(execution)
    r = PutawayExecutionRead.model_validate(execution)
    r.actual_location_code = loc.code
    return r
