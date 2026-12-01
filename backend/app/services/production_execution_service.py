"""
Production Execution Service — core lifecycle + work order generation + genealogy.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.production_execution import (
    ProdExecOrder, ExecWorkOrder, ExecOrderMaterial,
    BatchGenealogy, ExecSplitMergeLog,
)
from app.services.production_transition_history import (
    EXEC_PRODUCTION_ORDER,
    EXEC_WORK_ORDER,
    record_transition,
)


# ── Helpers ────────────────────────────────────────────────────────────────────

async def _next_order_no(db: AsyncSession) -> str:
    year = datetime.now(timezone.utc).year
    result = await db.execute(
        select(func.count()).select_from(ProdExecOrder)
        .where(ProdExecOrder.order_no.like(f"PO-{year}-%"))
    )
    seq = (result.scalar() or 0) + 1
    return f"PO-{year}-{seq:05d}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


LIFECYCLE_FLOW = {
    "DRAFT":       "PLANNED",
    "PLANNED":     "RELEASED",
    "RELEASED":    "IN_PROGRESS",
    "IN_PROGRESS": "COMPLETED",
    "COMPLETED":   "CLOSED",
}

EXECUTION_ORDER_TRANSITIONS = {
    "DRAFT": {"PLANNED", "CANCELLED"},
    "PLANNED": {"RELEASED", "CANCELLED"},
    "RELEASED": {"IN_PROGRESS", "CANCELLED"},
    "IN_PROGRESS": {"PAUSED", "COMPLETED"},
    "PAUSED": {"IN_PROGRESS", "COMPLETED"},
    "COMPLETED": {"CLOSED"},
    "CLOSED": set(),
    "CANCELLED": set(),
}


def _require_order_transition(order: ProdExecOrder, target: str) -> None:
    if target not in EXECUTION_ORDER_TRANSITIONS.get(order.status, set()):
        raise ValueError(f"Cannot transition order from {order.status} to {target}")


def _require_order_unapproved_for_planning_changes(order: ProdExecOrder) -> None:
    if order.status not in {"DRAFT", "PLANNED"}:
        raise ValueError(f"Planning changes are not allowed in status {order.status}")
    if order.approved_by is not None or order.approved_at is not None:
        raise ValueError("Planning changes are locked after approval; cancel and recreate the order to change its approved scope")

ORDER_EDITABLE_FIELDS = frozenset({
    "product_id", "bom_id", "routing_id", "product_name", "bom_code",
    "planned_qty", "uom", "batch_no", "source_type", "source_document_id", "production_order_id",
    "priority", "planned_start", "planned_end", "plant_id", "section_id",
    "line_id", "preferred_machine_id", "remarks",
})

WORK_ORDER_EDITABLE_FIELDS = frozenset({
    "operation_code", "step_sequence", "step_name", "work_center_id",
    "section_id", "line_id", "machine_id", "assigned_operator_id",
    "planned_qty", "setup_time_planned", "run_time_planned",
    "cleanup_time_planned", "dependency_work_order_id", "qc_required_flag", "notes",
})


async def _load_order(
    db: AsyncSession, order_id: uuid.UUID, *, for_update: bool = False
) -> ProdExecOrder:
    statement = (
        select(ProdExecOrder)
        .where(ProdExecOrder.id == order_id)
        .options(
            selectinload(ProdExecOrder.work_orders),
            selectinload(ProdExecOrder.materials),
            selectinload(ProdExecOrder.genealogy_links),
            selectinload(ProdExecOrder.ai_recs),
        )
    )
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    result = await db.execute(statement)
    order = result.scalar_one_or_none()
    if not order:
        raise ValueError(f"Production order {order_id} not found")
    return order


# ── Work order generation from routing ────────────────────────────────────────

async def _generate_work_orders(
    db: AsyncSession, order: ProdExecOrder, actor_id: uuid.UUID
) -> None:
    if not order.routing_id:
        return

    from app.models.production_advanced import RoutingStep
    steps_result = await db.execute(
        select(RoutingStep)
        .where(RoutingStep.routing_id == order.routing_id)
        .order_by(RoutingStep.step_number)
    )
    steps = steps_result.scalars().all()
    if not steps:
        return

    prev_wo_id: Optional[uuid.UUID] = None
    for step in steps:
        wo = ExecWorkOrder(
            production_order_id=order.id,
            operation_code=None,
            step_sequence=step.step_number,
            step_name=step.operation,
            work_center_id=step.work_center_id,
            planned_qty=order.planned_qty,
            setup_time_planned=Decimal(str(step.setup_time_minutes or 0)),
            run_time_planned=Decimal(str(step.standard_time_minutes or 0)),
            cleanup_time_planned=Decimal("0"),
            dependency_work_order_id=prev_wo_id,
            qc_required_flag=False,
            status="READY" if prev_wo_id is None else "PENDING",
        )
        db.add(wo)
        await db.flush()
        record_transition(
            db,
            entity_type=EXEC_WORK_ORDER,
            entity_id=wo.id,
            parent_entity_type=EXEC_PRODUCTION_ORDER,
            parent_entity_id=order.id,
            action="CREATED",
            actor_id=actor_id,
            to_status=wo.status,
        )
        prev_wo_id = wo.id


async def _populate_materials_from_bom(db: AsyncSession, order: ProdExecOrder) -> None:
    if not order.bom_id:
        return

    from app.models.bom import AdvancedBOMLine
    lines_result = await db.execute(
        select(AdvancedBOMLine)
        .where(AdvancedBOMLine.bom_id == order.bom_id)
        .order_by(AdvancedBOMLine.line_no)
    )
    lines = lines_result.scalars().all()

    scale_factor = float(order.planned_qty) / 1  # assume base_qty=1 for now; will use BOM base_qty

    # Fetch BOM base_qty for proper scaling
    from app.models.bom import AdvancedBOM
    bom_result = await db.execute(select(AdvancedBOM).where(AdvancedBOM.id == order.bom_id))
    bom = bom_result.scalar_one_or_none()
    if bom and bom.base_qty and float(bom.base_qty) > 0:
        scale_factor = float(order.planned_qty) / float(bom.base_qty)

    for line in lines:
        qty = Decimal(str(float(line.required_qty) * scale_factor))
        mat = ExecOrderMaterial(
            production_order_id=order.id,
            item_type=line.item_type,
            item_id=line.item_id,
            item_name=line.item_name,
            item_code=line.item_code,
            required_qty=qty,
            uom=line.required_uom,
            status="RESERVED",
            unit_cost=line.unit_cost,
            extended_cost=Decimal(str(float(line.unit_cost or 0) * float(qty))) if line.unit_cost else None,
        )
        db.add(mat)

    # Set planned material cost
    if lines:
        total_mat_cost = sum(
            float(line.unit_cost or 0) * float(line.required_qty or 0) * scale_factor
            for line in lines
        )
        order.planned_material_cost = Decimal(str(total_mat_cost))


# ── CRUD ────────────────────────────────────────────────────────────────────────

async def _check_production_link(db: AsyncSession, data: dict, order: Optional[ProdExecOrder] = None) -> None:
    """M57.S01.T019 (E3): readable refusals for the rules the DB trigger enforces for every writer."""
    current = order.production_order_id if order is not None else None
    if current is not None and "production_order_id" in data and data["production_order_id"] is None:
        raise ValueError("exec_order_link_immutable: this execution order stays linked to its production order")
    po_id = data.get("production_order_id") or current
    if po_id is None:
        return
    if current is not None and current != po_id:
        raise ValueError("exec_order_link_immutable: this execution order stays linked to its production order")
    from app.models.production import ProductionOrder
    po = await db.get(ProductionOrder, po_id)
    if po is None:
        raise ValueError("production_order_not_found")
    product_id = data.get("product_id", order.product_id if order is not None else None)
    if product_id is not None and po.product_id is not None and po.product_id != product_id:
        raise ValueError("exec_order_product_mismatch: the production order is for another product")


async def create_order(db: AsyncSession, data: dict, user_id: uuid.UUID) -> ProdExecOrder:
    await _check_production_link(db, data)
    order_no = await _next_order_no(db)
    batch_no = data.get("batch_no") or f"BATCH-{order_no}"

    order = ProdExecOrder(
        order_no=order_no,
        batch_no=batch_no,
        created_by=user_id,
        **{k: v for k, v in data.items() if k not in {"batch_no"}},
    )
    order.batch_no = batch_no
    db.add(order)
    await db.flush()
    await db.refresh(order, ["production_order_id"])   # filled by the E3 link trigger from source_document_id

    # Generate work orders from routing
    record_transition(
        db,
        entity_type=EXEC_PRODUCTION_ORDER,
        entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER,
        parent_entity_id=order.id,
        action="CREATED",
        actor_id=user_id,
        to_status=order.status,
    )
    await _generate_work_orders(db, order, user_id)

    # Populate materials from BOM
    await _populate_materials_from_bom(db, order)

    await db.commit()
    return await _load_order(db, order.id)


async def list_orders(
    db: AsyncSession,
    status: Optional[str] = None,
    product_id: Optional[uuid.UUID] = None,
    limit: int = 100,
    offset: int = 0,
) -> List[ProdExecOrder]:
    q = select(ProdExecOrder).order_by(ProdExecOrder.created_at.desc()).limit(limit).offset(offset)
    if status:
        q = q.where(ProdExecOrder.status == status)
    if product_id:
        q = q.where(ProdExecOrder.product_id == product_id)
    result = await db.execute(q)
    return result.scalars().all()


async def get_order(db: AsyncSession, order_id: uuid.UUID) -> ProdExecOrder:
    return await _load_order(db, order_id)


async def update_order(db: AsyncSession, order_id: uuid.UUID, data: dict) -> ProdExecOrder:
    forbidden = set(data) - ORDER_EDITABLE_FIELDS
    if forbidden:
        raise ValueError(f"Fields cannot be edited directly: {', '.join(sorted(forbidden))}")
    order = await _load_order(db, order_id, for_update=True)
    _require_order_unapproved_for_planning_changes(order)
    await _check_production_link(db, data, order)
    for k, v in data.items():
        setattr(order, k, v)
    await db.commit()
    return await _load_order(db, order_id)


# ── Lifecycle ──────────────────────────────────────────────────────────────────

async def advance_order(
    db: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    next_status = LIFECYCLE_FLOW.get(order.status)
    if not next_status:
        raise ValueError(f"Cannot advance order in status {order.status}")

    if next_status == "COMPLETED":
        raise ValueError("Use the complete endpoint with completion quantities to finish an order")
    if next_status == "RELEASED":
        return await release_order(db, order_id, user_id)
    if next_status == "IN_PROGRESS":
        return await start_order(db, order_id, user_id)
    if next_status == "CLOSED":
        return await close_order(db, order_id, user_id)

    # DRAFT -> PLANNED is the only status-only edge. Operational transitions
    # delegate to their dedicated guarded actions above.
    _require_order_transition(order, next_status)
    previous_status = order.status
    order.status = next_status
    record_transition(
        db,
        entity_type=EXEC_PRODUCTION_ORDER,
        entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER,
        parent_entity_id=order.id,
        action="PLANNED",
        actor_id=user_id,
        from_status=previous_status,
        to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, order_id)


async def release_order(
    db: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    _require_order_transition(order, "RELEASED")
    if order.approved_by is None or order.approved_at is None:
        raise ValueError("Cannot release: production order approval is required first")
    previous_status = order.status
    order.status = "RELEASED"
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="RELEASED", actor_id=user_id,
        from_status=previous_status, to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, order_id)


async def approve_order(
    db: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    if order.status != "PLANNED":
        raise ValueError("Only a planned production order can be approved")
    if order.approved_by is not None or order.approved_at is not None:
        raise ValueError("Production order approval has already been recorded")
    if order.created_by is None:
        raise ValueError("The order creator must be recorded before approval")
    if order.created_by == user_id:
        raise ValueError("The order creator cannot approve the same production order")
    order.approved_by = user_id
    order.approved_at = _now()
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="APPROVED", actor_id=user_id,
        from_status=order.status, to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, order_id)


async def start_order(
    db: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    _require_order_transition(order, "IN_PROGRESS")
    previous_status = order.status
    order.status = "IN_PROGRESS"
    order.actual_start = _now()
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="STARTED", actor_id=user_id,
        from_status=previous_status, to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, order_id)


async def pause_order(
    db: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    _require_order_transition(order, "PAUSED")
    previous_status = order.status
    order.status = "PAUSED"
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="PAUSED", actor_id=user_id,
        from_status=previous_status, to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, order_id)


async def resume_order(
    db: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    _require_order_transition(order, "IN_PROGRESS")
    previous_status = order.status
    order.status = "IN_PROGRESS"
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="RESUMED", actor_id=user_id,
        from_status=previous_status, to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, order_id)


async def complete_order(
    db: AsyncSession,
    order_id: uuid.UUID,
    user_id: uuid.UUID,
    completed_qty: Decimal,
    scrap_qty: Decimal = Decimal("0"),
    remarks: Optional[str] = None,
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    _require_order_transition(order, "COMPLETED")
    unfinished_work_order = await db.execute(
        select(ExecWorkOrder.id)
        .where(
            ExecWorkOrder.production_order_id == order.id,
            ExecWorkOrder.status != "COMPLETED",
        )
        .with_for_update()
        .limit(1)
    )
    if unfinished_work_order.scalar_one_or_none() is not None:
        raise ValueError(
            "All execution work orders must be completed before the production order can be completed"
        )
    order.completed_qty = completed_qty
    order.scrap_qty = scrap_qty
    previous_status = order.status
    order.status = "COMPLETED"
    order.actual_end = _now()
    if remarks:
        order.remarks = remarks
    await _accumulate_costs(db, order)
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="COMPLETED", actor_id=user_id,
        from_status=previous_status, to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, order_id)


async def close_order(
    db: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    _require_order_transition(order, "CLOSED")
    previous_status = order.status
    order.status = "CLOSED"
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="CLOSED", actor_id=user_id,
        from_status=previous_status, to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, order_id)


async def cancel_order(
    db: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    _require_order_transition(order, "CANCELLED")
    previous_status = order.status
    order.status = "CANCELLED"
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="CANCELLED", actor_id=user_id,
        from_status=previous_status, to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, order_id)


async def _accumulate_costs(db: AsyncSession, order: ProdExecOrder) -> None:
    """Sum up material costs from issued materials, time costs from work orders."""
    mats_result = await db.execute(
        select(ExecOrderMaterial).where(ExecOrderMaterial.production_order_id == order.id)
    )
    mats = mats_result.scalars().all()
    actual_mat_cost = sum(
        float(m.unit_cost or 0) * float(m.consumed_qty or m.issued_qty or 0)
        for m in mats
    )

    wos_result = await db.execute(
        select(ExecWorkOrder).where(ExecWorkOrder.production_order_id == order.id)
    )
    wos = wos_result.scalars().all()
    total_run_min = sum(
        float(wo.run_time_actual or wo.run_time_planned or 0)
        for wo in wos
    )
    LABOR_COST_PER_MIN = 2.5  # KES per minute — configurable
    actual_labor = total_run_min * LABOR_COST_PER_MIN

    order.actual_material_cost = Decimal(str(round(actual_mat_cost, 2)))
    order.actual_labor_cost = Decimal(str(round(actual_labor, 2)))
    order.total_actual_cost = Decimal(str(round(actual_mat_cost + actual_labor + float(order.overhead_cost or 0), 2)))
    if order.completed_qty and float(order.completed_qty) > 0:
        order.cost_per_uom = Decimal(str(round(float(order.total_actual_cost) / float(order.completed_qty), 4)))


# ── Split / Merge ──────────────────────────────────────────────────────────────

async def split_order(
    db: AsyncSession,
    order_id: uuid.UUID,
    split_qtys: List[Decimal],
    reason: Optional[str],
    user_id: uuid.UUID,
) -> List[ProdExecOrder]:
    order = await _load_order(db, order_id, for_update=True)
    _require_order_transition(order, "CANCELLED")
    if len(split_qtys) < 2 or any(qty <= 0 for qty in split_qtys):
        raise ValueError("A split requires at least two positive quantities")

    total = sum(float(q) for q in split_qtys)
    if abs(total - float(order.planned_qty)) > 0.001:
        raise ValueError(f"Split quantities {total} must sum to {order.planned_qty}")

    child_ids = []
    child_order_no_list = []
    for qty in split_qtys:
        child_no = await _next_order_no(db)
        child_batch = f"BATCH-{child_no}"
        child = ProdExecOrder(
            order_no=child_no,
            batch_no=child_batch,
            product_id=order.product_id,
            product_name=order.product_name,
            bom_id=order.bom_id,
            bom_code=order.bom_code,
            routing_id=order.routing_id,
            planned_qty=qty,
            uom=order.uom,
            source_type=order.source_type,
            production_order_id=order.production_order_id,
            priority=order.priority,
            planned_start=order.planned_start,
            planned_end=order.planned_end,
            plant_id=order.plant_id,
            section_id=order.section_id,
            line_id=order.line_id,
            preferred_machine_id=order.preferred_machine_id,
            parent_order_id=order.id,
            is_split=True,
            status="PLANNED",
            created_by=user_id,
        )
        db.add(child)
        await db.flush()
        record_transition(
            db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=child.id,
            parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=child.id,
            action="CREATED_BY_SPLIT", actor_id=user_id, to_status=child.status,
        )
        await _generate_work_orders(db, child, user_id)
        child_ids.append(child.id)
        child_order_no_list.append(str(child.id))

    # Log the split
    log = ExecSplitMergeLog(
        operation_type="SPLIT",
        source_order_id=order.id,
        result_order_ids=[str(cid) for cid in child_ids],
        source_qty=order.planned_qty,
        result_qtys=[float(q) for q in split_qtys],
        reason=reason,
        performed_by=user_id,
    )
    db.add(log)
    previous_status = order.status
    order.status = "CANCELLED"
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="SPLIT_SOURCE_CANCELLED", actor_id=user_id,
        from_status=previous_status, to_status=order.status,
    )
    await db.commit()

    results = []
    for cid in child_ids:
        results.append(await _load_order(db, cid))
    return results


async def merge_orders(
    db: AsyncSession,
    order_ids: List[uuid.UUID],
    reason: Optional[str],
    user_id: uuid.UUID,
) -> ProdExecOrder:
    if len(order_ids) < 2 or len(set(order_ids)) != len(order_ids):
        raise ValueError("At least two distinct production orders are required to merge")
    orders = []
    for oid in sorted(order_ids, key=str):
        o = await _load_order(db, oid, for_update=True)
        _require_order_transition(o, "CANCELLED")
        orders.append(o)

    merge_keys = {
        (
            o.product_id,
            o.uom,
            o.bom_id,
            o.routing_id,
            o.preferred_machine_id,
            o.plant_id,
            o.section_id,
            o.line_id,
            o.source_type,
            o.source_document_id,
            o.production_order_id,
            o.planned_start,
            o.planned_end,
        )
        for o in orders
    }
    if len(merge_keys) != 1:
        raise ValueError("Cannot merge orders with different product, UOM, BOM, routing, machine, scope, source, or schedule")

    total_qty = sum(float(o.planned_qty) for o in orders)
    new_no = await _next_order_no(db)
    merged = ProdExecOrder(
        order_no=new_no,
        batch_no=f"BATCH-{new_no}",
        product_id=orders[0].product_id,
        product_name=orders[0].product_name,
        bom_id=orders[0].bom_id,
        bom_code=orders[0].bom_code,
        routing_id=orders[0].routing_id,
        planned_qty=Decimal(str(total_qty)),
        uom=orders[0].uom,
        source_type=orders[0].source_type,
        source_document_id=orders[0].source_document_id,
        production_order_id=orders[0].production_order_id,
        priority=min(o.priority for o in orders),
        planned_start=orders[0].planned_start,
        planned_end=orders[0].planned_end,
        plant_id=orders[0].plant_id,
        section_id=orders[0].section_id,
        line_id=orders[0].line_id,
        preferred_machine_id=orders[0].preferred_machine_id,
        status="PLANNED",
        created_by=user_id,
    )
    db.add(merged)
    await db.flush()
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=merged.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=merged.id,
        action="CREATED_BY_MERGE", actor_id=user_id, to_status=merged.status,
    )
    await _generate_work_orders(db, merged, user_id)

    for source in orders:
        db.add(
            ExecSplitMergeLog(
                operation_type="MERGE",
                source_order_id=source.id,
                result_order_ids=[str(merged.id)],
                source_qty=source.planned_qty,
                result_qtys=[total_qty],
                reason=reason,
                performed_by=user_id,
            )
        )

    for o in orders:
        previous_status = o.status
        o.status = "CANCELLED"
        record_transition(
            db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=o.id,
            parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=o.id,
            action="MERGE_SOURCE_CANCELLED", actor_id=user_id,
            from_status=previous_status, to_status=o.status,
        )

    await db.commit()
    return await _load_order(db, merged.id)


# ── Rework ─────────────────────────────────────────────────────────────────────

async def create_rework_order(
    db: AsyncSession,
    order_id: uuid.UUID,
    qty: Decimal,
    reason: str,
    user_id: uuid.UUID,
) -> ProdExecOrder:
    order = await _load_order(db, order_id, for_update=True)
    if order.status not in {"COMPLETED", "CLOSED"}:
        raise ValueError("Rework can be created only from a completed or closed production order")
    if qty <= 0:
        raise ValueError("Rework quantity must be positive")
    new_no = await _next_order_no(db)
    rework = ProdExecOrder(
        order_no=new_no,
        batch_no=f"REWORK-{new_no}",
        product_id=order.product_id,
        product_name=order.product_name,
        bom_id=order.bom_id,
        bom_code=order.bom_code,
        routing_id=order.routing_id,
        planned_qty=qty,
        uom=order.uom,
        source_type="MANUAL",
        production_order_id=order.production_order_id,
        priority=1,
        plant_id=order.plant_id,
        section_id=order.section_id,
        line_id=order.line_id,
        preferred_machine_id=order.preferred_machine_id,
        parent_order_id=order.id,
        is_rework=True,
        rework_reason=reason,
        status="PLANNED",
        created_by=user_id,
    )
    db.add(rework)
    await db.flush()
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=rework.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=rework.id,
        action="REWORK_CREATED", actor_id=user_id, to_status=rework.status,
    )
    await _generate_work_orders(db, rework, user_id)
    order.rework_qty = (order.rework_qty or Decimal("0")) + qty
    record_transition(
        db, entity_type=EXEC_PRODUCTION_ORDER, entity_id=order.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=order.id,
        action="REWORK_ORDER_CREATED", actor_id=user_id,
        from_status=order.status, to_status=order.status,
    )
    await db.commit()
    return await _load_order(db, rework.id)


# ── Genealogy ──────────────────────────────────────────────────────────────────

async def _build_genealogy_node(
    db: AsyncSession,
    order: ProdExecOrder,
    depth: int = 0,
    visited: Optional[set] = None,
) -> dict:
    if visited is None:
        visited = set()
    if str(order.id) in visited or depth > 10:
        return {}
    visited.add(str(order.id))

    links_result = await db.execute(
        select(BatchGenealogy).where(BatchGenealogy.production_order_id == order.id)
    )
    links = links_result.scalars().all()

    children_result = await db.execute(
        select(ProdExecOrder)
        .where(ProdExecOrder.parent_order_id == order.id)
        .options(selectinload(ProdExecOrder.genealogy_links))
    )
    children = children_result.scalars().all()

    child_nodes = []
    for child in children:
        child_node = await _build_genealogy_node(db, child, depth + 1, visited)
        if child_node:
            child_nodes.append(child_node)

    return {
        "order_id": str(order.id),
        "order_no": order.order_no,
        "batch_no": order.batch_no,
        "product_name": order.product_name,
        "planned_qty": float(order.planned_qty),
        "completed_qty": float(order.completed_qty or 0),
        "status": order.status,
        "is_rework": order.is_rework,
        "is_split": order.is_split,
        "input_lots": [
            {"lot": g.input_lot_no, "item": g.input_item_name, "qty": float(g.input_qty or 0), "uom": g.input_uom}
            for g in links if g.input_lot_no
        ],
        "output_lots": [
            {"lot": g.output_lot_no, "item": g.output_item_name, "qty": float(g.output_qty or 0), "uom": g.output_uom}
            for g in links if g.output_lot_no
        ],
        "children": child_nodes,
    }


async def get_genealogy(db: AsyncSession, order_id: uuid.UUID) -> dict:
    order = await _load_order(db, order_id)
    root_node = await _build_genealogy_node(db, order)

    all_input_lots: List[str] = []
    all_output_lots: List[str] = []

    def _collect_lots(node: dict) -> None:
        for lot in node.get("input_lots", []):
            if lot.get("lot"):
                all_input_lots.append(lot["lot"])
        for lot in node.get("output_lots", []):
            if lot.get("lot"):
                all_output_lots.append(lot["lot"])
        for child in node.get("children", []):
            _collect_lots(child)

    _collect_lots(root_node)

    def _depth(node: dict) -> int:
        if not node.get("children"):
            return 0
        return 1 + max(_depth(c) for c in node["children"])

    return {
        "root": root_node,
        "all_input_lots": list(set(all_input_lots)),
        "all_output_lots": list(set(all_output_lots)),
        "depth": _depth(root_node),
    }


# ── Work Orders ────────────────────────────────────────────────────────────────

async def add_work_order(
    db: AsyncSession,
    order_id: uuid.UUID,
    data: dict,
    user_id: uuid.UUID,
) -> ExecWorkOrder:
    parent = await _load_order(db, order_id, for_update=True)
    _require_order_unapproved_for_planning_changes(parent)
    dependency_id = data.get("dependency_work_order_id")
    if dependency_id is not None:
        dependency_result = await db.execute(
            select(ExecWorkOrder).where(ExecWorkOrder.id == dependency_id)
        )
        dependency = dependency_result.scalar_one_or_none()
        if (
            dependency is None
            or dependency.production_order_id != order_id
            or dependency.step_sequence >= data.get("step_sequence", 0)
        ):
            raise ValueError("Work-order dependency must be an earlier step on the same production order")
    wo = ExecWorkOrder(production_order_id=order_id, **data, status="PENDING")
    db.add(wo)
    await db.flush()
    record_transition(
        db, entity_type=EXEC_WORK_ORDER, entity_id=wo.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=parent.id,
        action="CREATED", actor_id=user_id, to_status=wo.status,
    )
    await db.commit()
    await db.refresh(wo)
    return wo


async def start_work_order(
    db: AsyncSession, wo_id: uuid.UUID, user_id: uuid.UUID
) -> ExecWorkOrder:
    parent_id_result = await db.execute(
        select(ExecWorkOrder.production_order_id).where(ExecWorkOrder.id == wo_id)
    )
    parent_id = parent_id_result.scalar_one_or_none()
    if parent_id is None:
        raise ValueError("Work order not found")
    parent = await _load_order(db, parent_id, for_update=True)
    result = await db.execute(
        select(ExecWorkOrder)
        .where(ExecWorkOrder.id == wo_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    wo = result.scalar_one_or_none()
    if not wo:
        raise ValueError("Work order not found")
    if wo.production_order_id != parent.id:
        raise ValueError("Work order changed production order during transition")
    if parent.status != "IN_PROGRESS":
        raise ValueError("Production order must be IN_PROGRESS to start a work order")
    if wo.status not in {"READY", "PENDING"}:
        raise ValueError(f"Cannot start work order in status {wo.status}")
    if wo.dependency_work_order_id:
        predecessor_result = await db.execute(
            select(ExecWorkOrder)
            .where(ExecWorkOrder.id == wo.dependency_work_order_id)
            .execution_options(populate_existing=True)
        )
        predecessor = predecessor_result.scalar_one_or_none()
        if (
            predecessor is None
            or predecessor.production_order_id != wo.production_order_id
            or predecessor.status != "COMPLETED"
        ):
            raise ValueError("Preceding work order must be completed before this step can start")
    previous_status = wo.status
    wo.status = "IN_PROGRESS"
    wo.started_at = _now()
    record_transition(
        db, entity_type=EXEC_WORK_ORDER, entity_id=wo.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=parent.id,
        action="STARTED", actor_id=user_id,
        from_status=previous_status, to_status=wo.status,
    )
    await db.commit()
    await db.refresh(wo)
    return wo


async def complete_work_order(
    db: AsyncSession,
    wo_id: uuid.UUID,
    user_id: uuid.UUID,
    completed_qty: Decimal,
    scrap_qty: Decimal,
    rework_qty: Decimal,
    setup_time_actual: Optional[Decimal],
    run_time_actual: Optional[Decimal],
    cleanup_time_actual: Optional[Decimal],
    scrap_category: Optional[str],
    scrap_reason: Optional[str],
    qc_passed: Optional[bool],
    notes: Optional[str],
) -> ExecWorkOrder:
    parent_id_result = await db.execute(
        select(ExecWorkOrder.production_order_id).where(ExecWorkOrder.id == wo_id)
    )
    parent_id = parent_id_result.scalar_one_or_none()
    if parent_id is None:
        raise ValueError("Work order not found")
    parent = await _load_order(db, parent_id, for_update=True)
    result = await db.execute(
        select(ExecWorkOrder)
        .where(ExecWorkOrder.id == wo_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    wo = result.scalar_one_or_none()
    if not wo:
        raise ValueError("Work order not found")
    if wo.status != "IN_PROGRESS":
        raise ValueError(f"Work order must be IN_PROGRESS to complete (status={wo.status})")
    if wo.production_order_id != parent.id:
        raise ValueError("Work order changed production order during transition")
    if parent.status != "IN_PROGRESS":
        raise ValueError("Production order must be IN_PROGRESS to complete a work order")
    if wo.qc_required_flag and wo.qc_passed is not True:
        raise ValueError("Required in-process QC checkpoints must all pass before work-order completion")
    previous_status = wo.status
    wo.status = "COMPLETED"
    wo.completed_qty = completed_qty
    wo.scrap_qty = scrap_qty
    wo.rework_qty = rework_qty
    wo.setup_time_actual = setup_time_actual
    wo.run_time_actual = run_time_actual
    wo.cleanup_time_actual = cleanup_time_actual
    wo.scrap_category = scrap_category
    wo.scrap_reason = scrap_reason
    if not wo.qc_required_flag:
        wo.qc_passed = qc_passed
    wo.notes = notes
    wo.completed_at = _now()
    record_transition(
        db, entity_type=EXEC_WORK_ORDER, entity_id=wo.id,
        parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=parent.id,
        action="COMPLETED", actor_id=user_id,
        from_status=previous_status, to_status=wo.status,
    )

    # Unblock next work order in chain
    next_result = await db.execute(
        select(ExecWorkOrder)
        .where(ExecWorkOrder.dependency_work_order_id == wo_id)
        .where(ExecWorkOrder.status == "PENDING")
    )
    next_wos = next_result.scalars().all()
    for nwo in next_wos:
        previous_status = nwo.status
        nwo.status = "READY"
        record_transition(
            db, entity_type=EXEC_WORK_ORDER, entity_id=nwo.id,
            parent_entity_type=EXEC_PRODUCTION_ORDER, parent_entity_id=parent.id,
            action="READY", actor_id=user_id,
            from_status=previous_status, to_status=nwo.status,
        )

    await db.commit()
    await db.refresh(wo)
    return wo


async def update_work_order(db: AsyncSession, wo_id: uuid.UUID, data: dict) -> ExecWorkOrder:
    forbidden = set(data) - WORK_ORDER_EDITABLE_FIELDS
    if forbidden:
        raise ValueError(f"Fields cannot be edited directly: {', '.join(sorted(forbidden))}")
    parent_id_result = await db.execute(
        select(ExecWorkOrder.production_order_id).where(ExecWorkOrder.id == wo_id)
    )
    parent_id = parent_id_result.scalar_one_or_none()
    if parent_id is None:
        raise ValueError("Work order not found")
    parent = await _load_order(db, parent_id, for_update=True)
    result = await db.execute(
        select(ExecWorkOrder)
        .where(ExecWorkOrder.id == wo_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    wo = result.scalar_one_or_none()
    if not wo:
        raise ValueError("Work order not found")
    if wo.production_order_id != parent.id:
        raise ValueError("Work order changed production order during update")
    _require_order_unapproved_for_planning_changes(parent)
    if wo.status not in {"PENDING", "READY"}:
        raise ValueError(f"Work order in status {wo.status} cannot be edited")
    if "dependency_work_order_id" in data and data["dependency_work_order_id"] is not None:
        dependency_result = await db.execute(
            select(ExecWorkOrder).where(ExecWorkOrder.id == data["dependency_work_order_id"])
        )
        dependency = dependency_result.scalar_one_or_none()
        effective_sequence = data.get("step_sequence", wo.step_sequence)
        if (
            dependency is None
            or dependency.production_order_id != wo.production_order_id
            or dependency.id == wo.id
            or dependency.step_sequence >= effective_sequence
        ):
            raise ValueError("Work-order dependency must be an earlier step on the same production order")
        graph_result = await db.execute(
            select(ExecWorkOrder.id, ExecWorkOrder.dependency_work_order_id).where(
                ExecWorkOrder.production_order_id == wo.production_order_id
            )
        )
        dependencies = {work_order_id: predecessor_id for work_order_id, predecessor_id in graph_result}
        seen = set()
        cursor = dependency.id
        while cursor is not None:
            if cursor == wo.id or cursor in seen:
                raise ValueError("Work-order dependencies cannot contain a cycle")
            seen.add(cursor)
            cursor = dependencies.get(cursor)
    for k, v in data.items():
        setattr(wo, k, v)
    await db.commit()
    await db.refresh(wo)
    return wo


async def list_work_orders(
    db: AsyncSession,
    status: Optional[str] = None,
    work_center_id: Optional[uuid.UUID] = None,
    limit: int = 200,
) -> List[ExecWorkOrder]:
    q = select(ExecWorkOrder).order_by(ExecWorkOrder.created_at.desc()).limit(limit)
    if status:
        q = q.where(ExecWorkOrder.status == status)
    if work_center_id:
        q = q.where(ExecWorkOrder.work_center_id == work_center_id)
    result = await db.execute(q)
    return result.scalars().all()


# ── Materials ──────────────────────────────────────────────────────────────────

async def add_material(
    db: AsyncSession, order_id: uuid.UUID, data: dict,
) -> ExecOrderMaterial:
    order = await _load_order(db, order_id, for_update=True)
    _require_order_unapproved_for_planning_changes(order)
    work_order_id = data.get("work_order_id")
    if work_order_id is not None:
        work_order_result = await db.execute(
            select(ExecWorkOrder.id).where(
                ExecWorkOrder.id == work_order_id,
                ExecWorkOrder.production_order_id == order.id,
            )
        )
        if work_order_result.scalar_one_or_none() is None:
            raise ValueError("Material work order must belong to this production order")
    mat = ExecOrderMaterial(production_order_id=order_id, **data, status="RESERVED")
    db.add(mat)
    await db.commit()
    await db.refresh(mat)
    return mat


async def issue_material(
    db: AsyncSession,
    order_id: uuid.UUID,
    material_id: uuid.UUID,
    qty: Decimal,
    lot_no: Optional[str],
) -> ExecOrderMaterial:
    order = await _load_order(db, order_id, for_update=True)
    if order.status not in {"RELEASED", "IN_PROGRESS"}:
        raise ValueError("Materials can be issued only after order release and before completion")
    if not qty.is_finite() or qty <= 0:
        raise ValueError("Material issue quantity must be positive")
    result = await db.execute(
        select(ExecOrderMaterial)
        .where(ExecOrderMaterial.id == material_id, ExecOrderMaterial.production_order_id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    mat = result.scalar_one_or_none()
    if not mat:
        raise ValueError("Material not found on this order")
    mat.issued_qty = (mat.issued_qty or Decimal("0")) + qty
    mat.status = "ISSUED"
    if lot_no:
        lots = list(mat.lot_numbers or [])
        lots.append(lot_no)
        mat.lot_numbers = lots
    await db.commit()
    await db.refresh(mat)
    return mat


async def return_material(
    db: AsyncSession,
    order_id: uuid.UUID,
    material_id: uuid.UUID,
    qty: Decimal,
) -> ExecOrderMaterial:
    order = await _load_order(db, order_id, for_update=True)
    if order.status not in {"RELEASED", "IN_PROGRESS", "CANCELLED"}:
        raise ValueError("Materials can be returned only for a released, active, or cancelled order")
    if not qty.is_finite() or qty <= 0:
        raise ValueError("Material return quantity must be positive")
    result = await db.execute(
        select(ExecOrderMaterial)
        .where(ExecOrderMaterial.id == material_id, ExecOrderMaterial.production_order_id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    mat = result.scalar_one_or_none()
    if not mat:
        raise ValueError("Material not found")
    outstanding_qty = (
        (mat.issued_qty or Decimal("0"))
        - (mat.consumed_qty or Decimal("0"))
        - (mat.returned_qty or Decimal("0"))
    )
    if qty > outstanding_qty:
        raise ValueError("Material return quantity cannot exceed the unreturned issued quantity")
    mat.returned_qty = (mat.returned_qty or Decimal("0")) + qty
    settled_qty = (mat.consumed_qty or Decimal("0")) + mat.returned_qty
    if settled_qty >= (mat.issued_qty or Decimal("0")):
        mat.status = "CONSUMED" if (mat.consumed_qty or Decimal("0")) > 0 else "RETURNED"
    else:
        mat.status = "ISSUED"
    await db.commit()
    await db.refresh(mat)
    return mat


# ── Genealogy records ──────────────────────────────────────────────────────────

async def add_genealogy_link(
    db: AsyncSession, order_id: uuid.UUID, data: dict,
) -> BatchGenealogy:
    link = BatchGenealogy(production_order_id=order_id, **data)
    db.add(link)
    await db.commit()
    await db.refresh(link)
    return link


# ── Dashboard ──────────────────────────────────────────────────────────────────

async def get_dashboard(db: AsyncSession) -> dict:
    now = _now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    total = (await db.execute(select(func.count()).select_from(ProdExecOrder))).scalar() or 0

    by_status_result = await db.execute(
        select(ProdExecOrder.status, func.count())
        .group_by(ProdExecOrder.status)
    )
    by_status = dict(by_status_result.all())

    completed_today = (await db.execute(
        select(func.count()).select_from(ProdExecOrder)
        .where(ProdExecOrder.actual_end >= today_start)
        .where(ProdExecOrder.status == "COMPLETED")
    )).scalar() or 0

    delayed = (await db.execute(
        select(func.count()).select_from(ProdExecOrder)
        .where(ProdExecOrder.planned_end < now)
        .where(ProdExecOrder.status.in_(["RELEASED", "IN_PROGRESS", "PAUSED"]))
    )).scalar() or 0

    total_wo = (await db.execute(select(func.count()).select_from(ExecWorkOrder))).scalar() or 0
    pending_wo = (await db.execute(
        select(func.count()).select_from(ExecWorkOrder).where(ExecWorkOrder.status == "PENDING")
    )).scalar() or 0
    active_wo = (await db.execute(
        select(func.count()).select_from(ExecWorkOrder).where(ExecWorkOrder.status == "IN_PROGRESS")
    )).scalar() or 0

    total_scrap = (await db.execute(select(func.sum(ProdExecOrder.scrap_qty)))).scalar() or 0

    pending_ai = (await db.execute(
        select(func.count()).select_from(
            __import__("app.models.production_execution", fromlist=["ExecAIRec"]).ExecAIRec
        ).where(
            __import__("app.models.production_execution", fromlist=["ExecAIRec"]).ExecAIRec.status == "PENDING"
        )
    )).scalar() or 0

    recent_result = await db.execute(
        select(ProdExecOrder).order_by(ProdExecOrder.created_at.desc()).limit(10)
    )
    recent = recent_result.scalars().all()

    return {
        "total_orders": total,
        "draft_orders": by_status.get("DRAFT", 0),
        "released_orders": by_status.get("RELEASED", 0),
        "in_progress_orders": by_status.get("IN_PROGRESS", 0),
        "completed_today": completed_today,
        "delayed_orders": delayed,
        "total_work_orders": total_wo,
        "pending_work_orders": pending_wo,
        "active_work_orders": active_wo,
        "total_scrap_qty": float(total_scrap),
        "pending_ai_recs": pending_ai,
        "by_status": by_status,
        "recent_orders": recent,
    }
