"""M60 D2/D3/D4: pending stock adjustments with manager approval (count / in-warehouse transfer / scrap / sample draw).

Nothing is booked when an adjustment is entered (ecosystem command or handheld terminal). It waits for the responsible manager
(level 1: count and transfer -> warehouse_manager, scrap -> production_manager, sample draw and lab draws -> quality_manager) and,
when the difference is large, for the plant manager (level 2: factory_manager). Level 2 applies when |difference value| >= the
company's escalate_value_kes (default KES 25,000) or |difference| >= escalate_pct % of the book quantity (default 2 %); both are
company settings. A transfer moves stock inside the warehouse (no difference), so only the value threshold escalates it.
Booking happens on the last approval; a rejection leaves stock unchanged; a booking the stock can no longer bear (it moved in the
meantime) ends FAILED with the reason. Four eyes: nobody decides their own request, and level 2 is not decided by the level 1 person.
Every step is audited. Raw materials always need a lot.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

DEFAULTS = {"escalate_value_kes": 25000, "escalate_pct": 2}
REASON_KIND = {"COUNT": "COUNT", "TRANSFER": "TRANSFER", "SCRAP": "SCRAP", "SAMPLE_DRAW": "SAMPLE_DRAW",
               "LAB_SAMPLE": "SAMPLE_DRAW", "LAB_TRIAL": "SAMPLE_DRAW", "STABILITY": "SAMPLE_DRAW"}
L1_ROLE = {"COUNT": "warehouse_manager", "TRANSFER": "warehouse_manager", "SCRAP": "production_manager",
           "SAMPLE_DRAW": "quality_manager"}
L2_ROLE = "factory_manager"
PENDING = ("PENDING_1", "PENDING_2")
ZERO = Decimal(0)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def settings_get(db: AsyncSession) -> dict:
    from app.models.customer_intel import CISetting
    row = await db.get(CISetting, "stock_adjustment")
    return {**DEFAULTS, **({k: v for k, v in row.value.items() if k in DEFAULTS} if row else {})}


async def settings_put(db: AsyncSession, value: dict, user: str) -> dict:
    from app.models.customer_intel import CISetting
    clean = {}
    for k, v in value.items():
        if k in DEFAULTS:
            if type(v) not in (int, float) or v < 0:
                raise HTTPException(422, f"{k} must be a number of at least 0.")
            clean[k] = v
    row = await db.get(CISetting, "stock_adjustment")
    if row is None:
        db.add(CISetting(key="stock_adjustment", value=clean, updated_by=user))
    else:
        row.value, row.updated_by = {**row.value, **clean}, user
    await db.flush()
    return await settings_get(db)


def _roles(user) -> set[str]:
    return {str(r.name).lower() for r in (getattr(user, "roles", None) or []) if getattr(r, "is_active", True)}


def out(a) -> dict:
    return {"id": str(a.id), "number": a.number, "kind": a.kind, "reason_code": a.reason_code, "stock_type": a.stock_type,
            "item_id": str(a.product_id or a.material_id), "warehouse_id": str(a.warehouse_id),
            "location_id": str(a.location_id) if a.location_id else None,
            "to_location_id": str(a.to_location_id) if a.to_location_id else None,
            "lot_id": str(a.lot_id) if a.lot_id else None, "uom": a.uom, "book_quantity": str(a.book_quantity),
            "counted_quantity": str(a.counted_quantity) if a.counted_quantity is not None else None,
            "quantity": str(a.quantity), "delta": str(a.delta), "value_kes": str(a.value_kes), "level_required": a.level_required,
            "status": a.status, "reason": a.reason, "reference": a.reference, "source": a.source,
            "requested_by": str(a.requested_by) if a.requested_by else None,
            "requested_at": a.requested_at.isoformat() if a.requested_at else None,
            "awaiting_role": a.l1_role if a.status == "PENDING_1" else a.l2_role if a.status == "PENDING_2" else None,
            "l1_by": str(a.l1_by) if a.l1_by else None, "l2_by": str(a.l2_by) if a.l2_by else None,
            "rejected_reason": a.rejected_reason, "movement_id": str(a.movement_id) if a.movement_id else None, "error": a.error}


async def labelled(db: AsyncSession, rows) -> list[dict]:
    """out() plus the codes and names a screen shows (item, warehouse, bins, lot, requester)."""
    from app.models.inventory import Lot
    from app.models.master import Material, Product, Warehouse
    from app.models.user import User
    from app.models.wms import StorageLocation

    async def names(model, ids, *cols):
        ids = {i for i in ids if i}
        if not ids:
            return {}
        return {r[0]: r[1:] for r in (await db.execute(select(model.id, *cols).where(model.id.in_(ids)))).all()}
    prod = await names(Product, [a.product_id for a in rows], Product.sku, Product.name)
    mat = await names(Material, [a.material_id for a in rows], Material.code, Material.name)
    wh = await names(Warehouse, [a.warehouse_id for a in rows], Warehouse.code)
    loc = await names(StorageLocation, [i for a in rows for i in (a.location_id, a.to_location_id)], StorageLocation.code)
    lot = await names(Lot, [a.lot_id for a in rows], Lot.lot_number)
    usr = await names(User, [a.requested_by for a in rows], User.full_name)
    res = []
    for a in rows:
        code, name = (prod.get(a.product_id) or mat.get(a.material_id) or (None, None))
        res.append({**out(a), "item_code": code, "item_name": name, "warehouse_code": (wh.get(a.warehouse_id) or (None,))[0],
                    "location_code": (loc.get(a.location_id) or (None,))[0], "to_location_code": (loc.get(a.to_location_id) or (None,))[0],
                    "lot_number": (lot.get(a.lot_id) or (None,))[0], "requested_by_name": (usr.get(a.requested_by) or (None,))[0]})
    return res


async def _notify(db: AsyncSession, role: str, adj) -> None:
    from app.models.notifications import (Notification, NotificationChannel, NotificationPriority, NotificationStatus,
                                          NotificationType)
    from app.models.role import Role
    from app.models.user import User, user_role
    r = (await db.execute(select(Role).where(Role.name == role))).scalar_one_or_none()
    if r is None:
        return
    users = (await db.execute(select(User).join(user_role, user_role.c.user_id == User.id)
                              .where(user_role.c.role_id == r.id, User.is_active.is_(True)))).scalars().all()
    for u in users:
        db.add(Notification(user_id=str(u.id), user_name=u.full_name or u.username, title=f"Stock adjustment to approve: {adj.number}",
                            message=f"{adj.reason_code} {adj.quantity} {adj.uom} ({adj.stock_type.lower()}) needs your approval "
                                    f"(KES {adj.value_kes:,.2f}).", notification_type=NotificationType.APPROVAL_REQUIRED,
                            priority=NotificationPriority.HIGH, channel=NotificationChannel.IN_APP,
                            status=NotificationStatus.PENDING, reference_type="STOCK_ADJUSTMENT", reference_id=str(adj.id),
                            module="inventory"))


async def _audit(db, event: str, adj, actor, details: dict | None = None) -> None:
    from app.crud.audit import log_event
    await log_event(db, event_type=event, actor_id=getattr(actor, "id", actor), module="inventory", target_type="stock_adjustment",
                    target_id=str(adj.id), target_name=f"{adj.number} {adj.reason_code} {adj.status}"[:255],
                    details={"kind": adj.kind, "reason_code": adj.reason_code, "quantity": str(adj.quantity), "delta": str(adj.delta),
                             "value_kes": str(adj.value_kes), "level_required": adj.level_required, "source": adj.source,
                             **(details or {})})


async def request(db: AsyncSession, *, reason_code: str, item_kind: str, item, warehouse, location, to_location, lot,
                  quantity: Decimal, reason: str, reference: str | None, user, source: str, command_id=None):
    """Queue an adjustment (nothing is booked). `quantity` is in the item's stock unit: the counted quantity for COUNT, else the
    quantity moved/removed. Returns the adjustment, or None when a count equals the book quantity."""
    from app.models.stock_adjustment import StockAdjustment
    from app.services import ecosystem_stock as es
    kind = REASON_KIND.get(reason_code)
    if kind is None:
        raise HTTPException(422, "Unknown adjustment reason_code.")
    if quantity < 0 or (quantity == 0 and kind != "COUNT"):
        raise HTTPException(422, "The quantity must be greater than zero." if kind != "COUNT" else "A counted quantity cannot be negative.")
    if item_kind == "material" and lot is None:
        raise HTTPException(422, "A lot is mandatory on every raw-material movement.")
    if reason_code in ("LAB_TRIAL", "STABILITY") and not reference:
        raise HTTPException(422, f"{reason_code} needs the trial or study id in reference.")
    if not (reason or "").strip():
        raise HTTPException(422, "A reason is required.")
    if kind == "TRANSFER" and (location is None or to_location is None or location.id == to_location.id):
        raise HTTPException(422, "A transfer needs two different bins of the warehouse (from and to).")
    lot_id = lot.id if lot else None
    row = await es.stock_row(db, item_kind, warehouse.id, location.id if location else None, item.id, lot_id, lock=False)
    book = Decimal(row.quantity_on_hand) if row else ZERO
    if kind == "COUNT":
        delta, counted = quantity - book, quantity
        if delta == 0:
            return None
    else:
        avail = _movable(row, kind)
        if avail < quantity:
            raise HTTPException(422, f"Not enough stock in that warehouse/bin/lot: {avail} available, {quantity} requested.")
        delta, counted = -quantity, None
    cost = Decimal(getattr(item, "standard_cost", None) or 0)
    value = (abs(delta) * cost).quantize(Decimal("0.01"))
    cfg = await settings_get(db)
    big = value >= Decimal(str(cfg["escalate_value_kes"])) > 0 or (
        kind != "TRANSFER" and Decimal(str(cfg["escalate_pct"])) > 0
        and (book == 0 or abs(delta) * 100 >= Decimal(str(cfg["escalate_pct"])) * book))
    level = 2 if big else 1
    uom = getattr(item.uom, "value", item.uom)
    adj = StockAdjustment(
        id=uuid.uuid4(), number=f"ADJ-{uuid.uuid4().hex[:8].upper()}", kind=kind, reason_code=reason_code,
        stock_type="PRODUCT" if item_kind == "product" else "MATERIAL",
        product_id=item.id if item_kind == "product" else None, material_id=item.id if item_kind == "material" else None,
        warehouse_id=warehouse.id, location_id=location.id if location else None, to_location_id=to_location.id if to_location else None,
        lot_id=lot_id, uom=str(uom), book_quantity=book, counted_quantity=counted, quantity=abs(delta) if kind == "COUNT" else quantity,
        delta=delta, value_kes=value, level_required=level, status="PENDING_1", reason=reason.strip(), reference=reference,
        source=source, command_id=command_id, requested_by=getattr(user, "id", None), l1_role=L1_ROLE[kind],
        l2_role=L2_ROLE if level == 2 else None)
    db.add(adj)
    await db.flush()
    await _audit(db, "STOCK_ADJUSTMENT_REQUESTED", adj, user, {"book_quantity": str(book), "counted_quantity": str(counted)})
    await _notify(db, adj.l1_role, adj)
    return adj


def _movable(row, kind: str) -> Decimal:
    """What an adjustment may take from a stock row. Scrap and QC sample draws are exactly what happens to quarantined or blocked
    stock (INT-R021): on an unblocked row they may take everything not reserved; on a blocked row everything on hand, because
    nothing on it can ship and a WMS quarantine holds the whole row as reserved. A transfer keeps the available rule (a blocked row
    is not moved out of its block). The stored available quantity is never set here: the Stock listener and the database trigger
    keep a blocked row at 0."""
    if row is None:
        return ZERO
    if kind in ("SCRAP", "SAMPLE_DRAW"):
        if row.is_blocked:
            return max(Decimal(row.quantity_on_hand), ZERO)
        return max(Decimal(row.quantity_on_hand) - Decimal(row.quantity_reserved), ZERO)
    return Decimal(row.quantity_available)


async def _value(db: AsyncSession, adj, mv, signed_qty: Decimal, item) -> None:
    """INT-R021: the stock value moves with the quantity, as for every other stock movement. A decrease consumes the FIFO cost layers
    (this warehouse first, then the item's other layers, the rest at standard cost); a count surplus becomes a standard-cost layer.
    The movement carries the cost and the inventory/STOCK_ADJUSTMENT journal is posted (the cycle-count rule: expense / inventory).
    A missing rule is reported like every unposted event; a closed period refuses the booking (422)."""
    from app.models.inventory import StockType
    from app.services import inventory_service as inv
    st = StockType.PRODUCT if adj.stock_type == "PRODUCT" else StockType.MATERIAL
    qty = abs(Decimal(signed_qty))
    std = Decimal(getattr(item, "standard_cost", None) or 0)
    if signed_qty < 0:
        got, value = await inv.consume_fifo_value(db, stock_type=st, product_id=adj.product_id, material_id=adj.material_id,
                                                  warehouse_id=adj.warehouse_id, qty_to_consume=qty)
        if got < qty:
            more, more_value = await inv.consume_fifo_value(db, stock_type=st, product_id=adj.product_id, material_id=adj.material_id,
                                                            warehouse_id=None, qty_to_consume=qty - got)
            got, value = got + more, value + more_value
        value += (qty - got) * std
    else:
        value = qty * std
        await inv.create_cost_layer(db, stock_type=st, product_id=adj.product_id, material_id=adj.material_id, lot_id=adj.lot_id,
                                    warehouse_id=adj.warehouse_id, movement_id=mv.id, receipt_date=date.today(), qty=qty, unit_cost=std)
    value = value.quantize(Decimal("0.01"))
    mv.unit_cost, mv.total_cost = (value / qty).quantize(Decimal("0.0001")) if qty else ZERO, value
    from app.models.finance import OperationalPostingStatus
    mv.accounting_status = OperationalPostingStatus.NOT_REQUIRED if value == 0 else OperationalPostingStatus.PENDING
    await db.flush()
    if value == 0:
        return
    from app.models.finance import AccountingPostingRule, AccountType
    from app.services.sales_service import _post_sales_journal, _require_sales_account_types
    rule = (await db.execute(select(AccountingPostingRule).where(
        AccountingPostingRule.source_module == "inventory", AccountingPostingRule.source_event == "STOCK_ADJUSTMENT",
        AccountingPostingRule.is_active.is_(True)).order_by(AccountingPostingRule.priority).limit(1))).scalar_one_or_none()
    if rule is None:
        from app.services.posting_rules_catalog import missing_rule
        await missing_rule(db, "inventory", "STOCK_ADJUSTMENT", f"stock adjustment {adj.number}")
        return
    if not rule.debit_account_id or not rule.credit_account_id:
        raise HTTPException(422, "The stock adjustment rule needs the adjustment expense and inventory accounts.")
    await _require_sales_account_types(db, [(rule.debit_account_id, AccountType.EXPENSE, "stock adjustment expense"),
                                            (rule.credit_account_id, AccountType.ASSET, "inventory")])
    loss, stock = rule.debit_account_id, rule.credit_account_id
    out = signed_qty < 0
    what = {"SCRAP": "Scrap", "SAMPLE_DRAW": "Sample draw", "COUNT": "Count difference"}.get(adj.kind, adj.kind)
    je = await _post_sales_journal(
        db, source_event="STOCK_ADJUSTMENT", source_id=adj.id, source_ref=adj.number, entry_date=date.today(),
        description=f"{what} {adj.number}", amount=value, currency="KES",
        debit_lines=[(loss if out else stock, value, f"{what} {adj.number}")],
        credit_lines=[(stock if out else loss, value, f"{what} {adj.number}")],
        user_id=adj.l2_by or adj.l1_by, source_module="inventory", entry_prefix="AUTO-ADJ")
    # the movement is tied to its journal: a plain stock reversal would put the quantity back but leave the journal and the consumed
    # cost layers, so it is refused and the adjustment is undone by an opposite adjustment
    mv.journal_entry_id, mv.accounting_status = je.id, OperationalPostingStatus.POSTED
    await db.flush()


async def _book(db: AsyncSession, adj, user_id):
    """Post the adjustment to the ledger. Raises HTTPException when the stock cannot bear it now."""
    from app.models.inventory import MovementType, Stock, StockMovement, StockType
    from app.services import ecosystem_stock as es
    from app.services import inventory_service as inv
    kind = "product" if adj.stock_type == "PRODUCT" else "material"
    item_id = adj.product_id or adj.material_id
    st = StockType.PRODUCT if kind == "product" else StockType.MATERIAL

    async def row_at(loc, create=False):
        r = await es.stock_row(db, kind, adj.warehouse_id, loc, item_id, adj.lot_id)
        if r is None and create:
            r = Stock(stock_type=st, warehouse_id=adj.warehouse_id, product_id=adj.product_id, material_id=adj.material_id,
                      lot_id=adj.lot_id, location_id=loc, quantity_on_hand=ZERO, quantity_reserved=ZERO, quantity_available=ZERO)
            db.add(r)
            await db.flush()
        return r
    note = f"{adj.reason_code}: {adj.reason}" + (f" [{adj.reference}]" if adj.reference else "")
    if adj.kind == "COUNT":
        r = await row_at(adj.location_id, create=True)
        new = Decimal(r.quantity_on_hand) + Decimal(adj.delta)
        if new < 0:
            raise HTTPException(422, "The count difference would take the stock below zero (stock changed since the count).")
        mv = await inv.adjust_stock_record(db, r.id, new, note, adj.number, user_id)
        await _value(db, adj, mv, Decimal(adj.delta), await _item(db, adj))
        return mv.id
    src = await row_at(adj.location_id)
    qty = Decimal(adj.quantity)
    if src is None or _movable(src, adj.kind) < qty:
        raise HTTPException(422, "Not enough stock any more for this adjustment (stock changed since it was entered).")
    src.quantity_on_hand = Decimal(src.quantity_on_hand) - qty
    src.quantity_reserved = min(Decimal(src.quantity_reserved), src.quantity_on_hand)   # scrapped held stock takes its hold with it
    src.quantity_available = src.quantity_on_hand - Decimal(src.quantity_reserved)
    mv = StockMovement(reference_number=adj.number, stock_type=st, movement_date=date.today(), product_id=adj.product_id,
                       material_id=adj.material_id, lot_id=adj.lot_id, quantity=qty, notes=note, created_by_id=user_id)
    if adj.kind == "TRANSFER":
        dst = await row_at(adj.to_location_id, create=True)
        dst.quantity_on_hand = Decimal(dst.quantity_on_hand) + qty
        dst.quantity_available = dst.quantity_on_hand - Decimal(dst.quantity_reserved)
        mv.movement_type = MovementType.TRANSFER
        mv.source_warehouse_id = mv.destination_warehouse_id = adj.warehouse_id
        mv.source_location_id, mv.destination_location_id = adj.location_id, adj.to_location_id
    else:
        mv.movement_type = MovementType.WRITE_OFF if adj.kind == "SCRAP" else MovementType.ISSUE
        mv.source_warehouse_id, mv.source_location_id = adj.warehouse_id, adj.location_id
    db.add(mv)
    await db.flush()
    if adj.kind != "TRANSFER":                 # a bin-to-bin transfer keeps its value; scrap and samples leave the books
        await _value(db, adj, mv, -qty, await _item(db, adj))
    return mv.id


async def _item(db: AsyncSession, adj):
    from app.models.master import Material, Product
    return await db.get(Product, adj.product_id) if adj.product_id else await db.get(Material, adj.material_id)


async def _finish_command(db: AsyncSession, adj) -> None:
    """The decision becomes the stored command_result: a resend of the command's idempotency key learns the outcome."""
    if not adj.command_id:
        return
    if adj.status == "APPROVED":
        res, status = {"command_id": str(adj.command_id), "status": "applied", "entity": "stock_balance",
                       "record_id": str(adj.movement_id)}, "applied"
    else:
        why = (adj.rejected_reason or adj.error or "Not approved.")[:500]
        res, status = {"command_id": str(adj.command_id), "status": "rejected",
                       "error": {"error": why, "code": "forbidden" if adj.status == "REJECTED" else "validation_failed",
                                 "detail": why, "retryable": False, "correlation_id": str(adj.command_id)}}, "rejected"
    await db.execute(text("UPDATE sync_commands SET status = :s, result = CAST(:r AS jsonb), decision = :d, decided_at = now() "
                          "WHERE id = :i"), {"s": status, "r": json.dumps(res), "i": adj.command_id,
                                             "d": "approved" if adj.status == "APPROVED" else "rejected"})


async def decide(db: AsyncSession, adj_id, user, approve: bool, note: str = ""):
    from app.models.stock_adjustment import StockAdjustment
    adj = (await db.execute(select(StockAdjustment).where(StockAdjustment.id == adj_id).with_for_update()
                            .execution_options(populate_existing=True))).scalar_one_or_none()
    if adj is None:
        raise HTTPException(404, "Stock adjustment not found")
    if adj.status not in PENDING:
        raise HTTPException(409, f"This adjustment is already {adj.status.lower()}.")
    level = 1 if adj.status == "PENDING_1" else 2
    role = adj.l1_role if level == 1 else adj.l2_role
    if not (getattr(user, "is_superuser", False) or role in _roles(user)):
        raise HTTPException(403, f"This step needs the {role} role.")
    if adj.requested_by and adj.requested_by == user.id:
        raise HTTPException(403, "Someone other than the requester must decide.")
    if level == 2 and adj.l1_by == user.id:
        raise HTTPException(403, "The plant manager step needs a different person than the level 1 approver.")
    now = _now()
    if not approve:
        if not note.strip():
            raise HTTPException(422, "A rejection needs a reason.")
        adj.status, adj.rejected_reason = "REJECTED", note.strip()
        if level == 1:
            adj.l1_by, adj.l1_at, adj.l1_note = user.id, now, note
        else:
            adj.l2_by, adj.l2_at, adj.l2_note = user.id, now, note
        await _audit(db, "STOCK_ADJUSTMENT_REJECTED", adj, user, {"level": level, "note": note})
        await _finish_command(db, adj)
        return adj
    if level == 1:
        adj.l1_by, adj.l1_at, adj.l1_note = user.id, now, note
        if adj.level_required == 2:
            adj.status = "PENDING_2"
            await _audit(db, "STOCK_ADJUSTMENT_LEVEL1_APPROVED", adj, user, {"note": note})
            await _notify(db, adj.l2_role, adj)
            return adj
    else:
        adj.l2_by, adj.l2_at, adj.l2_note = user.id, now, note
    try:
        async with db.begin_nested():
            adj.movement_id = await _book(db, adj, user.id)
        adj.status = "APPROVED"
        await _audit(db, "STOCK_ADJUSTMENT_BOOKED", adj, user, {"level": level, "movement_id": str(adj.movement_id)})
    except HTTPException as exc:
        adj.status, adj.error = "FAILED", str(exc.detail)[:500]
        await _audit(db, "STOCK_ADJUSTMENT_FAILED", adj, user, {"level": level, "error": adj.error})
    await _finish_command(db, adj)
    return adj


async def listing(db: AsyncSession, user, scope: str = "to_decide", status: str | None = None, limit: int = 200):
    from app.models.stock_adjustment import StockAdjustment as A
    q = select(A)
    if scope == "mine":
        q = q.where(A.requested_by == user.id)
    elif scope == "to_decide":
        q = q.where(A.status.in_(PENDING), A.requested_by.is_distinct_from(user.id))     # never one's own request
        if not getattr(user, "is_superuser", False):
            roles = list(_roles(user)) or [""]
            q = q.where(((A.status == "PENDING_1") & A.l1_role.in_(roles)) | ((A.status == "PENDING_2") & A.l2_role.in_(roles)))
    if status:
        q = q.where(A.status == status.upper())
    return (await db.execute(q.order_by(A.requested_at.desc()).limit(limit))).scalars().all()
