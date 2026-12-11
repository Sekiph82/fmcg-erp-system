"""Backorder to production: the open quantity of a confirmed order that stock could not cover is added to production.

For each order line: backorder = ordered - max(reserved, shipped) - already handed to production. It is added to the
product's earliest open PLANNED production order (same warehouse), which grows by it (planned 2000 + backorder 2900 =
4900), or a new PLANNED order is made when none is open. Before anything changes:
- recipe: the order's recipe, or the product's approved active recipe for a new order;
- materials: recipe quantity per unit x new total x (1 + loss %) in the material's unit must be free in usable material
  stock after what the other open production orders of any product need;
- capacity: when the product has an active routing whose work centers state a capacity (units per hour), the hours of
  every open production order on those work centers inside the order's window must fit the window.
If a check fails nothing changes and the line keeps the reason. A grown order that was approved needs approval again.
Concurrent confirms of one product are serialised by a transaction lock, so two orders cannot both grow on stale data.
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, time, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.inventory import Lot, Stock, StockType
from app.models.master import Product, Warehouse
from app.models.production import ProductionOrder, ProductionOrderStatus
from app.models.production_advanced import Routing, RoutingStep, WorkCenter
from app.models.recipe import Recipe, RecipeItem, RecipeStatus
from app.models.sales import SalesOrder, SOLine

_OPEN_PRODUCTION = (ProductionOrderStatus.PLANNED, ProductionOrderStatus.RELEASED)
_ACTIVE_PRODUCTION = (ProductionOrderStatus.PLANNED, ProductionOrderStatus.RELEASED, ProductionOrderStatus.IN_PROGRESS)


def _uom(v) -> str:
    return str(getattr(v, "value", v) or "").strip().upper()


def _q(v: Decimal) -> Decimal:
    return Decimal(v).quantize(Decimal("0.001"), rounding=ROUND_CEILING)


async def _material_need(db: AsyncSession, recipe_id: uuid.UUID, quantity: Decimal) -> dict:
    """{material_id: (Material, need in the material's unit)} for `quantity` units of product (recipe per unit)."""
    from app.services.utilities_service import convert_uom

    items = (await db.execute(select(RecipeItem).options(selectinload(RecipeItem.material))
                              .where(RecipeItem.recipe_id == recipe_id, RecipeItem.is_optional.is_(False)))).scalars()
    need: dict = {}
    for item in items:
        m = item.material
        if m is None:
            continue
        raw = Decimal(item.quantity) * Decimal(quantity) * (1 + Decimal(item.loss_percentage or 0) / 100)
        try:
            qty = await convert_uom(db, raw, _uom(item.unit), _uom(m.uom))
        except Exception:      # no unique conversion: compare in the recipe unit (same as the MRP explosion)
            qty = raw
        prev = need.get(m.id)
        need[m.id] = (m, _q(qty) + (prev[1] if prev else Decimal("0")))
    return need


async def _usable_material(db: AsyncSession, material_id: uuid.UUID, warehouse_id: Optional[uuid.UUID]) -> Decimal:
    q = (select(Stock.quantity_available).outerjoin(Lot, Lot.id == Stock.lot_id)
         .where(Stock.stock_type == StockType.MATERIAL, Stock.material_id == material_id, Stock.is_blocked.is_(False),
                (Lot.id.is_(None)) | (Lot.is_quarantine.is_(False))))
    if warehouse_id:
        q = q.where(Stock.warehouse_id == warehouse_id)
    return sum((max(Decimal(v or 0), Decimal("0")) for v in (await db.execute(q)).scalars()), Decimal("0"))


async def _committed_material(db: AsyncSession, material_ids: set, exclude_order_id: Optional[uuid.UUID]) -> dict:
    """Material the other open (PLANNED / RELEASED, not yet issued) production orders need, per material."""
    out: dict = {m: Decimal("0") for m in material_ids}
    q = select(ProductionOrder).where(ProductionOrder.status.in_(_OPEN_PRODUCTION))
    if exclude_order_id:
        q = q.where(ProductionOrder.id != exclude_order_id)
    for po in (await db.execute(q)).scalars():
        for mid, (_m, qty) in (await _material_need(db, po.recipe_id, po.planned_quantity)).items():
            if mid in out:
                out[mid] += qty
    return out


async def _capacity_problem(db: AsyncSession, product_id: uuid.UUID, start: datetime, end: datetime,
                            new_qty: Decimal, exclude_order_id: Optional[uuid.UUID]) -> tuple[Optional[str], bool]:
    """(reason or None, capacity_modelled)."""
    routing = (await db.execute(select(Routing).where(Routing.product_id == product_id, Routing.is_active.is_(True))
                                .order_by(Routing.version.desc()).limit(1))).scalar_one_or_none()
    if routing is None:
        return None, False
    steps = list((await db.execute(select(RoutingStep, WorkCenter).join(WorkCenter, WorkCenter.id == RoutingStep.work_center_id)
                                   .where(RoutingStep.routing_id == routing.id))).all())
    wcs = {wc.id: wc for _s, wc in steps if wc.capacity and Decimal(wc.capacity) > 0}
    if not wcs:
        return None, False
    window_h = Decimal(str(max((end - start).total_seconds(), 0) / 3600))
    others = (await db.execute(select(ProductionOrder).where(
        ProductionOrder.status.in_(_ACTIVE_PRODUCTION), ProductionOrder.scheduled_start < end,
        ProductionOrder.scheduled_end > start))).scalars().all()
    for wc_id, wc in wcs.items():
        rate = Decimal(wc.capacity)
        load = new_qty / rate
        for po in others:
            if po.id == exclude_order_id:
                continue
            uses = (await db.execute(select(RoutingStep.id).join(Routing, Routing.id == RoutingStep.routing_id).where(
                Routing.product_id == po.product_id, Routing.is_active.is_(True), RoutingStep.work_center_id == wc_id)
                .limit(1))).first()
            if uses:
                load += Decimal(po.planned_quantity) / rate
        if load > window_h:
            return (f"Work center {wc.name} needs {load.quantize(Decimal('0.1'))} h between {start:%Y-%m-%d %H:%M} and "
                    f"{end:%Y-%m-%d %H:%M} but the window has {window_h.quantize(Decimal('0.1'))} h."), True
    return None, True


async def _plan_product(db: AsyncSession, so: SalesOrder, product_id: uuid.UUID, qty: Decimal,
                        user_id: Optional[uuid.UUID]) -> dict:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"backorder_production:{product_id}"})
    now = datetime.now(timezone.utc)
    q = (select(ProductionOrder).where(ProductionOrder.product_id == product_id,
                                       ProductionOrder.status == ProductionOrderStatus.PLANNED,
                                       ProductionOrder.scheduled_end >= now)
         .order_by(ProductionOrder.scheduled_end, ProductionOrder.order_no).limit(1)
         .with_for_update().execution_options(populate_existing=True))
    if so.warehouse_id:
        q = q.where(ProductionOrder.target_warehouse_id == so.warehouse_id)
    order = (await db.execute(q)).scalar_one_or_none()

    if order is not None:
        recipe_id, base = order.recipe_id, Decimal(order.planned_quantity)
        start, end, source_wh = order.scheduled_start, order.scheduled_end, order.source_warehouse_id
    else:
        today = now.date()
        recipe = (await db.execute(select(Recipe).where(
            Recipe.product_id == product_id, Recipe.status == RecipeStatus.APPROVED, Recipe.is_active.is_(True),
            (Recipe.valid_from.is_(None)) | (Recipe.valid_from <= today), (Recipe.valid_to.is_(None)) | (Recipe.valid_to >= today))
            .order_by(Recipe.version.desc()).limit(1))).scalar_one_or_none()
        if recipe is None:
            return {"ok": False, "reason": "No approved active recipe for this product: production cannot be planned."}
        target_wh = so.warehouse_id
        if target_wh is None:
            whs = (await db.execute(select(Warehouse.id).where(Warehouse.is_active.is_(True)).limit(2))).scalars().all()
            if len(whs) != 1:
                return {"ok": False, "reason": "The order names no warehouse: choose one to plan production for it."}
            target_wh = whs[0]
        recipe_id, base, source_wh = recipe.id, Decimal("0"), None
        start = datetime.combine(today + timedelta(days=1), time(6, 0), tzinfo=timezone.utc)
        end = start + timedelta(hours=8)

    new_total = base + qty
    need = await _material_need(db, recipe_id, new_total)
    committed = await _committed_material(db, set(need), order.id if order is not None else None)
    for mid, (m, required) in need.items():
        free = await _usable_material(db, mid, source_wh) - committed.get(mid, Decimal("0"))
        if free < required:
            return {"ok": False, "reason": f"Material {m.name} is short: {required} {_uom(m.uom)} needed for "
                                           f"{new_total} units, {max(free, Decimal('0'))} free after other planned production."}

    if order is None:          # a new order runs as long as its slowest work center needs (at least one shift)
        routing_hours = await _hours_needed(db, product_id, new_total)
        if routing_hours:
            end = start + timedelta(hours=max(8, math.ceil(routing_hours)))
    problem, modelled = await _capacity_problem(db, product_id, start, end, new_total, order.id if order is not None else None)
    if problem:
        return {"ok": False, "reason": f"Capacity is short: {problem}"}

    so_ref = f"{so.order_no}"
    if order is not None:
        was_approved = order.approved_by is not None
        order.planned_quantity = new_total
        note = f"+{qty} for sales order {so_ref} backorder ({base} -> {new_total})"
        if was_approved:
            order.approved_by = None
            order.approved_at = None
            note += "; approval cleared, approve again"
        order.notes = ((order.notes + "\n") if order.notes else "") + note
    else:
        product = await db.get(Product, product_id)
        order = ProductionOrder(order_no=f"PRD-BO-{uuid.uuid4().hex[:12].upper()}", product_id=product_id, recipe_id=recipe_id,
                                planned_quantity=new_total, uom=_uom(product.uom) or "PCS", status=ProductionOrderStatus.PLANNED,
                                target_warehouse_id=target_wh, scheduled_start=start, scheduled_end=end, created_by=user_id,
                                notes=f"Made for sales order {so_ref} backorder ({qty})")
        db.add(order)
        await db.flush()
    return {"ok": True, "order": order, "grown_from": base, "new_total": new_total, "capacity_checked": modelled}


async def _hours_needed(db: AsyncSession, product_id: uuid.UUID, qty: Decimal) -> Optional[float]:
    rates = (await db.execute(select(WorkCenter.capacity).join(RoutingStep, RoutingStep.work_center_id == WorkCenter.id)
                              .join(Routing, Routing.id == RoutingStep.routing_id)
                              .where(Routing.product_id == product_id, Routing.is_active.is_(True),
                                     WorkCenter.capacity > 0))).scalars().all()
    return max((float(qty) / float(r) for r in rates), default=None)


async def plan_backorders(db: AsyncSession, so: SalesOrder, user_id: Optional[uuid.UUID]) -> list[dict]:
    """Hand every line's unplanned backorder to production; returns one result per line that had a backorder."""
    lines = list((await db.execute(select(SOLine).where(SOLine.so_id == so.id).order_by(SOLine.product_id, SOLine.line_no)
                                   .with_for_update().execution_options(populate_existing=True))).scalars())
    results = []
    for line in lines:
        backorder = (Decimal(line.ordered_quantity) - max(Decimal(line.allocated_quantity), Decimal(line.shipped_quantity))
                     - Decimal(line.production_planned_qty or 0))
        if backorder <= 0:
            continue
        r = await _plan_product(db, so, line.product_id, backorder, user_id)
        if r["ok"]:
            po = r["order"]
            line.production_planned_qty = Decimal(line.production_planned_qty or 0) + backorder
            line.production_order_id = po.id
            line.production_plan_note = (f"{backorder} added to production order {po.order_no} "
                                         f"({r['grown_from']} -> {r['new_total']})"
                                         + ("" if r["capacity_checked"] else "; capacity not modelled for this product"))
        else:
            line.production_plan_note = r["reason"]
        results.append({"line_no": line.line_no, "backorder": float(backorder), "planned": r["ok"],
                        "production_order": r["order"].order_no if r["ok"] else None, "note": line.production_plan_note})
    await db.flush()
    return results


async def release_for_cancelled_order(db: AsyncSession, so: SalesOrder) -> None:
    """A cancelled order takes its backorder back out of a production order that has not been released yet."""
    lines = list((await db.execute(select(SOLine).where(SOLine.so_id == so.id, SOLine.production_planned_qty > 0)
                                   .with_for_update())).scalars())
    for line in lines:
        if not line.production_order_id:
            continue
        po = (await db.execute(select(ProductionOrder).where(ProductionOrder.id == line.production_order_id)
                               .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
        if po is None or po.status != ProductionOrderStatus.PLANNED:
            continue
        take = min(Decimal(line.production_planned_qty), Decimal(po.planned_quantity))
        po.planned_quantity = Decimal(po.planned_quantity) - take
        po.notes = ((po.notes + "\n") if po.notes else "") + f"-{take}: sales order {so.order_no} cancelled"
        if po.planned_quantity <= 0:
            po.planned_quantity = take          # keep the column positive; the order itself is cancelled
            po.status = ProductionOrderStatus.CANCELLED
        line.production_planned_qty = Decimal("0")
        line.production_plan_note = f"{take} taken back out of production order {po.order_no} (order cancelled)"
    await db.flush()
