"""Available-to-promise: what can be promised for a product, now and from planned supply.

free now      = on hand - reserved (unblocked product stock)
ahead         = open confirmed orders not yet reserved (they are ahead in the queue)
supply        = open production orders (scheduled end), confirmed production-plan lines not yet turned into an order
                (planned date) and open purchase-order lines (expected delivery), inside the horizon
promise date  = the first day on which free now - ahead + supply so far covers the quantity asked for
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.inventory import Stock, StockType
from app.models.sales import SalesOrder, SOLine, SOStatus

_OPEN = (SOStatus.CONFIRMED, SOStatus.ALLOCATED, SOStatus.PICKING)


def _day(v) -> Optional[date]:
    if v is None:
        return None
    return v.astimezone(timezone.utc).date() if isinstance(v, datetime) else v


async def free_now(db: AsyncSession, product_id: uuid.UUID, warehouse_id: Optional[uuid.UUID] = None) -> dict:
    q = select(func.coalesce(func.sum(Stock.quantity_on_hand), 0), func.coalesce(func.sum(Stock.quantity_reserved), 0),
               func.coalesce(func.sum(Stock.quantity_available), 0)).where(
        Stock.product_id == product_id, Stock.stock_type == StockType.PRODUCT, Stock.is_blocked.is_(False))
    if warehouse_id:
        q = q.where(Stock.warehouse_id == warehouse_id)
    on_hand, reserved, available = (await db.execute(q)).one()
    return {"on_hand": Decimal(on_hand), "reserved": Decimal(reserved), "available": Decimal(available)}


async def unreserved_open_demand(db: AsyncSession, product_id: uuid.UUID, warehouse_id: Optional[uuid.UUID] = None,
                                 exclude_so_id: Optional[uuid.UUID] = None,
                                 confirmed_before: Optional[datetime] = None) -> Decimal:
    """Open quantity of confirmed orders not covered by a reservation. With confirmed_before only the orders confirmed
    earlier count (first come, first served: they are served from new supply first)."""
    q = (select(func.coalesce(func.sum(func.greatest(
            SOLine.ordered_quantity - func.greatest(SOLine.allocated_quantity, SOLine.shipped_quantity), 0)), 0))
         .join(SalesOrder, SalesOrder.id == SOLine.so_id)
         .where(SOLine.product_id == product_id, SalesOrder.status.in_(_OPEN)))
    if warehouse_id:
        q = q.where((SalesOrder.warehouse_id == warehouse_id) | SalesOrder.warehouse_id.is_(None))
    if exclude_so_id:
        q = q.where(SalesOrder.id != exclude_so_id)
    if confirmed_before is not None:
        q = q.where(SalesOrder.confirmed_at < confirmed_before)
    return Decimal((await db.execute(q)).scalar() or 0)


async def planned_supply(db: AsyncSession, product_id: uuid.UUID, warehouse_id: Optional[uuid.UUID] = None,
                         horizon_days: int = 60) -> list[dict]:
    from app.models.procurement import POLine, POStatus, PurchaseOrder
    from app.models.production import (ProductionOrder, ProductionOrderStatus, ProductionPlan, ProductionPlanLine,
                                       ProductionPlanStatus)

    today = date.today()
    until = today + timedelta(days=horizon_days)
    out: list[dict] = []

    q = select(ProductionOrder).where(
        ProductionOrder.product_id == product_id,
        ProductionOrder.status.in_([ProductionOrderStatus.PLANNED, ProductionOrderStatus.RELEASED,
                                    ProductionOrderStatus.IN_PROGRESS]))
    if warehouse_id:
        q = q.where(ProductionOrder.target_warehouse_id == warehouse_id)
    for po in (await db.execute(q)).scalars():
        d = max(_day(po.scheduled_end) or today, today)
        if d <= until:
            out.append({"date": d, "quantity": Decimal(po.planned_quantity), "source": "production_order",
                        "ref": po.order_no, "status": po.status.value})

    has_order = select(ProductionOrder.id).where(ProductionOrder.plan_line_id == ProductionPlanLine.id).exists()
    q = (select(ProductionPlanLine, ProductionPlan)
         .join(ProductionPlan, ProductionPlan.id == ProductionPlanLine.plan_id)
         .where(ProductionPlanLine.product_id == product_id,
                ProductionPlan.status.in_([ProductionPlanStatus.CONFIRMED, ProductionPlanStatus.IN_PROGRESS]),
                ~has_order))
    if warehouse_id:
        q = q.where(ProductionPlanLine.target_warehouse_id == warehouse_id)
    for line, plan in (await db.execute(q)).all():
        d = max(_day(line.planned_date or plan.planned_date) or today, today)
        if d <= until:
            out.append({"date": d, "quantity": Decimal(line.target_quantity), "source": "production_plan",
                        "ref": plan.plan_no, "status": plan.status.value})

    q = (select(POLine, PurchaseOrder)
         .join(PurchaseOrder, PurchaseOrder.id == POLine.po_id)
         .where(POLine.product_id == product_id,
                PurchaseOrder.status.in_([POStatus.APPROVED, POStatus.ORDERED, POStatus.PARTIALLY_RECEIVED]),
                POLine.ordered_quantity > POLine.received_quantity))
    # a purchase order names no warehouse: its supply counts for every warehouse view
    for line, po in (await db.execute(q)).all():
        d = max(_day(po.expected_delivery_date) or today, today)
        if d <= until:
            out.append({"date": d, "quantity": Decimal(line.ordered_quantity - line.received_quantity),
                        "source": "purchase_order", "ref": po.po_no, "status": po.status.value})

    out.sort(key=lambda x: (x["date"], x["source"], x["ref"]))
    return out


async def promise(db: AsyncSession, product_id: uuid.UUID, quantity: Decimal,
                  warehouse_id: Optional[uuid.UUID] = None, horizon_days: int = 60,
                  exclude_so_id: Optional[uuid.UUID] = None, confirmed_before: Optional[datetime] = None) -> dict:
    """What can be promised for `quantity`: now, on a later date from planned supply, or not inside the horizon."""
    quantity = Decimal(quantity)
    stock = await free_now(db, product_id, warehouse_id)
    ahead = await unreserved_open_demand(db, product_id, warehouse_id, exclude_so_id, confirmed_before)
    supply = await planned_supply(db, product_id, warehouse_id, horizon_days)
    today = date.today()
    position = stock["available"] - ahead
    promise_date: Optional[date] = today if position >= quantity else None
    timeline = [{"date": today.isoformat(), "position": float(position)}]
    for s in supply:
        position += s["quantity"]
        timeline.append({"date": s["date"].isoformat(), "position": float(position)})
        if promise_date is None and position >= quantity:
            promise_date = s["date"]
    fill_now = max(min(stock["available"] - ahead, quantity), Decimal("0"))
    return {
        "product_id": str(product_id),
        "warehouse_id": str(warehouse_id) if warehouse_id else None,
        "requested": float(quantity),
        "on_hand": float(stock["on_hand"]),
        "reserved": float(stock["reserved"]),
        "free_now": float(stock["available"]),
        "ahead_in_queue": float(ahead),
        "can_fill_now": float(fill_now),
        "promise_date": promise_date.isoformat() if promise_date else None,
        "supply": [{**s, "date": s["date"].isoformat(), "quantity": float(s["quantity"])} for s in supply],
        "timeline": timeline,
        "horizon_days": horizon_days,
        "note": ("Fully available now." if promise_date == today else
                 f"Can be promised for {promise_date.isoformat()} from planned supply." if promise_date else
                 f"Not coverable inside {horizon_days} days: no planned production or purchase covers it."),
    }


async def availability_flags(db: AsyncSession, product_ids: list[uuid.UUID]) -> dict[str, dict]:
    """availability_flag for a page of products in a fixed number of queries (catalogue screens)."""
    from app.models.procurement import POLine, POStatus, PurchaseOrder
    from app.models.production import (ProductionOrder, ProductionOrderStatus, ProductionPlan, ProductionPlanLine,
                                       ProductionPlanStatus)

    if not product_ids:
        return {}
    free = {pid: Decimal(v) for pid, v in (await db.execute(
        select(Stock.product_id, func.coalesce(func.sum(Stock.quantity_available), 0))
        .where(Stock.product_id.in_(product_ids), Stock.stock_type == StockType.PRODUCT, Stock.is_blocked.is_(False))
        .group_by(Stock.product_id))).all()}
    ahead = {pid: Decimal(v) for pid, v in (await db.execute(
        select(SOLine.product_id, func.coalesce(func.sum(func.greatest(
            SOLine.ordered_quantity - func.greatest(SOLine.allocated_quantity, SOLine.shipped_quantity), 0)), 0))
        .join(SalesOrder, SalesOrder.id == SOLine.so_id)
        .where(SOLine.product_id.in_(product_ids), SalesOrder.status.in_(_OPEN))
        .group_by(SOLine.product_id))).all()}
    today = date.today()
    nxt: dict = {}

    def _keep(pid, d):
        d = max(_day(d) or today, today)
        if pid not in nxt or d < nxt[pid]:
            nxt[pid] = d

    for pid, d in (await db.execute(select(ProductionOrder.product_id, func.min(ProductionOrder.scheduled_end)).where(
            ProductionOrder.product_id.in_(product_ids),
            ProductionOrder.status.in_([ProductionOrderStatus.PLANNED, ProductionOrderStatus.RELEASED,
                                        ProductionOrderStatus.IN_PROGRESS])).group_by(ProductionOrder.product_id))).all():
        _keep(pid, d)
    has_order = select(ProductionOrder.id).where(ProductionOrder.plan_line_id == ProductionPlanLine.id).exists()
    for pid, d in (await db.execute(
            select(ProductionPlanLine.product_id, func.min(func.coalesce(ProductionPlanLine.planned_date, ProductionPlan.planned_date)))
            .join(ProductionPlan, ProductionPlan.id == ProductionPlanLine.plan_id)
            .where(ProductionPlanLine.product_id.in_(product_ids), ~has_order,
                   ProductionPlan.status.in_([ProductionPlanStatus.CONFIRMED, ProductionPlanStatus.IN_PROGRESS]))
            .group_by(ProductionPlanLine.product_id))).all():
        _keep(pid, d)
    for pid, d in (await db.execute(
            select(POLine.product_id, func.min(PurchaseOrder.expected_delivery_date))
            .join(PurchaseOrder, PurchaseOrder.id == POLine.po_id)
            .where(POLine.product_id.in_(product_ids), POLine.ordered_quantity > POLine.received_quantity,
                   PurchaseOrder.status.in_([POStatus.APPROVED, POStatus.ORDERED, POStatus.PARTIALLY_RECEIVED]))
            .group_by(POLine.product_id))).all():
        _keep(pid, d)
    out = {}
    for pid in product_ids:
        f = free.get(pid, Decimal("0")) - ahead.get(pid, Decimal("0"))
        out[str(pid)] = {"status": "in_stock" if f > 0 else "on_backorder",
                         "next_supply_date": nxt[pid].isoformat() if pid in nxt else None}
    return out
