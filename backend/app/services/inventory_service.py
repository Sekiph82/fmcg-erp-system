"""
Inventory business logic service.

All stock mutations go through here. Rules:
  - Stock cannot go negative (InsufficientStockError).
  - Every mutation writes an immutable StockMovement ledger row.
  - Stock rows are locked with SELECT FOR UPDATE before any write to prevent
    race conditions under concurrent requests.
  - Lots are auto-created when a lot_number is supplied on entry; reused on
    issue/transfer by matching lot_number + product_id.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional, List
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select, and_, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.inventory import Stock, Lot, StockMovement, MovementType, StockType, CostLayer, stock_quantities
from app.models.master import Product, Warehouse
from app.schemas.inventory import (
    StockEntryRequest,
    StockIssueRequest,
    StockTransferRequest,
    StockSummaryRead,
    MovementDetailRead,
    ValuationRow,
    ValuationSummary,
    AgingRow,
)
from app.services.inventory_locking import lot_identity, lock_inventory_identity, stock_identity


# ── Helpers ────────────────────────────────────────────────────────────────────

class InsufficientStockError(HTTPException):
    def __init__(self, available: Decimal, requested: Decimal, product: str, warehouse: str):
        super().__init__(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "INSUFFICIENT_STOCK",
                "message": f"Cannot issue {requested} units of '{product}' from '{warehouse}'. "
                           f"Only {available} available.",
                "available": float(available),
                "requested": float(requested),
            },
        )


async def _require_product(db: AsyncSession, product_id: uuid.UUID) -> Product:
    result = await db.execute(select(Product).where(Product.id == product_id, Product.is_active == True))  # noqa: E712
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail=f"Product {product_id} not found or inactive")
    return product


async def _require_warehouse(db: AsyncSession, warehouse_id: uuid.UUID) -> Warehouse:
    result = await db.execute(select(Warehouse).where(Warehouse.id == warehouse_id, Warehouse.is_active == True))  # noqa: E712
    warehouse = result.scalar_one_or_none()
    if not warehouse:
        raise HTTPException(status_code=404, detail=f"Warehouse {warehouse_id} not found or inactive")
    return warehouse


async def _get_or_create_lot(
    db: AsyncSession,
    product_id: uuid.UUID,
    lot_number: str,
    expiry_date: Optional[date] = None,
) -> Lot:
    await lock_inventory_identity(
        db, lot_identity(product_id=product_id, lot_number=lot_number)
    )
    result = await db.execute(
        select(Lot).where(Lot.product_id == product_id, Lot.lot_number == lot_number)
    )
    lot = result.scalar_one_or_none()
    if not lot:
        lot = Lot(
            product_id=product_id,
            lot_number=lot_number,
            expiry_date=expiry_date,
        )
        db.add(lot)
        await db.flush()
    return lot


async def _get_stock_for_update(
    db: AsyncSession,
    warehouse_id: uuid.UUID,
    product_id: uuid.UUID,
    lot_id: Optional[uuid.UUID],
    location_id: Optional[uuid.UUID] = None,
) -> Optional[Stock]:
    """Fetch the stock row with a row-level lock to prevent concurrent writes. location_id (M60) narrows it to one bin."""
    await lock_inventory_identity(db, stock_identity(
        stock_type=StockType.PRODUCT,
        warehouse_id=warehouse_id,
        product_id=product_id,
        lot_id=lot_id,
    ))
    filters = [
        Stock.warehouse_id == warehouse_id,
        Stock.product_id == product_id,
        Stock.stock_type == StockType.PRODUCT,
    ]
    if lot_id:
        filters.append(Stock.lot_id == lot_id)
    else:
        filters.append(Stock.lot_id.is_(None))
    if location_id:
        filters.append(Stock.location_id == location_id)

    result = await db.execute(
        select(Stock)
        .where(and_(*filters))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


def _upsert_stock(
    existing: Optional[Stock],
    warehouse_id: uuid.UUID,
    product_id: uuid.UUID,
    lot_id: Optional[uuid.UUID],
    delta: Decimal,
    location_id: Optional[uuid.UUID] = None,
) -> Stock:
    if existing:
        existing.quantity_on_hand += delta
        existing.quantity_available = existing.quantity_on_hand - existing.quantity_reserved
        return existing
    return Stock(
        stock_type=StockType.PRODUCT,
        warehouse_id=warehouse_id,
        product_id=product_id,
        lot_id=lot_id,
        location_id=location_id,
        quantity_on_hand=delta,
        quantity_reserved=Decimal("0"),
        quantity_available=delta,
    )


# ── Public operations ──────────────────────────────────────────────────────────

async def stock_entry(
    db: AsyncSession,
    req: StockEntryRequest,
    created_by_id: uuid.UUID,
) -> StockMovement:
    """Receive stock into a warehouse (IN / RECEIPT). An idempotency key makes a retry return the original movement."""
    if req.idempotency_key:
        done = await entry_issue_replay(db, req, created_by_id, MovementType.RECEIPT)
        if done is not None:
            return done
    product = await _require_product(db, req.product_id)
    warehouse = await _require_warehouse(db, req.warehouse_id)

    if req.quantity <= 0:
        raise HTTPException(status_code=422, detail="Quantity must be positive")

    lot_id: Optional[uuid.UUID] = None
    if req.lot_number:
        lot = await _get_or_create_lot(db, req.product_id, req.lot_number, req.expiry_date)
        lot_id = lot.id

    total_cost = (req.quantity * req.unit_cost) if req.unit_cost else None

    movement = StockMovement(
        reference_number=req.reference,
        movement_type=MovementType.RECEIPT,
        stock_type=StockType.PRODUCT,
        movement_date=date.today(),
        product_id=req.product_id,
        lot_id=lot_id,
        destination_warehouse_id=req.warehouse_id,
        destination_location_id=req.location_id,
        quantity=req.quantity,
        unit_cost=req.unit_cost,
        total_cost=total_cost,
        notes=req.notes,
        created_by_id=created_by_id,
        idempotency_key=req.idempotency_key,
    )
    db.add(movement)
    await db.flush()

    existing = await _get_stock_for_update(db, req.warehouse_id, req.product_id, lot_id, req.location_id)
    stock = _upsert_stock(existing, req.warehouse_id, req.product_id, lot_id, req.quantity, req.location_id)
    if not existing:
        db.add(stock)

    await db.flush()
    await db.refresh(movement)
    return movement


async def stock_issue(
    db: AsyncSession,
    req: StockIssueRequest,
    created_by_id: uuid.UUID,
) -> StockMovement:
    """Issue stock out of a warehouse (OUT / ISSUE). Validates available quantity. An idempotency key makes a retry return the original."""
    if req.idempotency_key:
        done = await entry_issue_replay(db, req, created_by_id, MovementType.ISSUE)
        if done is not None:
            return done
    product = await _require_product(db, req.product_id)
    warehouse = await _require_warehouse(db, req.warehouse_id)

    if req.quantity <= 0:
        raise HTTPException(status_code=422, detail="Quantity must be positive")

    lot_id: Optional[uuid.UUID] = None
    if req.lot_number:
        result = await db.execute(
            select(Lot).where(Lot.product_id == req.product_id, Lot.lot_number == req.lot_number)
        )
        lot = result.scalar_one_or_none()
        if not lot:
            raise HTTPException(status_code=404, detail=f"Lot '{req.lot_number}' not found for this product")
        lot_id = lot.id

    # Lock and check stock
    stock = await _get_stock_for_update(db, req.warehouse_id, req.product_id, lot_id, req.location_id)
    available = stock.quantity_available if stock else Decimal("0")
    if available < req.quantity:
        raise InsufficientStockError(available, req.quantity, product.name, warehouse.name)

    movement = StockMovement(
        reference_number=req.reference,
        movement_type=MovementType.ISSUE,
        stock_type=StockType.PRODUCT,
        movement_date=date.today(),
        product_id=req.product_id,
        lot_id=lot_id,
        source_warehouse_id=req.warehouse_id,
        source_location_id=req.location_id,
        quantity=req.quantity,
        notes=req.notes,
        created_by_id=created_by_id,
        idempotency_key=req.idempotency_key,
    )
    db.add(movement)

    stock.quantity_on_hand -= req.quantity
    stock.quantity_available = stock.quantity_on_hand - stock.quantity_reserved

    await db.flush()
    await db.refresh(movement)
    return movement


async def stock_transfer(
    db: AsyncSession,
    req: StockTransferRequest,
    created_by_id: uuid.UUID,
) -> StockMovement:
    """Transfer stock between two warehouses. Validates source quantity."""
    if req.idempotency_key:
        done = await transfer_replay(db, req, created_by_id)
        if done is not None:
            return done
    if req.from_warehouse_id == req.to_warehouse_id:
        raise HTTPException(status_code=422, detail="Source and destination warehouse must differ")

    product = await _require_product(db, req.product_id)
    from_wh = await _require_warehouse(db, req.from_warehouse_id)
    await _require_warehouse(db, req.to_warehouse_id)

    if req.quantity <= 0:
        raise HTTPException(status_code=422, detail="Quantity must be positive")

    lot_id: Optional[uuid.UUID] = None
    if req.lot_number:
        result = await db.execute(
            select(Lot).where(Lot.product_id == req.product_id, Lot.lot_number == req.lot_number)
        )
        lot = result.scalar_one_or_none()
        if not lot:
            raise HTTPException(status_code=404, detail=f"Lot '{req.lot_number}' not found for this product")
        lot_id = lot.id

    # Acquire both logical keys in stable order before locking existing rows.
    identities = sorted((
        stock_identity(
            stock_type=StockType.PRODUCT,
            warehouse_id=req.from_warehouse_id,
            product_id=req.product_id,
            lot_id=lot_id,
        ),
        stock_identity(
            stock_type=StockType.PRODUCT,
            warehouse_id=req.to_warehouse_id,
            product_id=req.product_id,
            lot_id=lot_id,
        ),
    ))
    for identity in identities:
        await lock_inventory_identity(db, identity)

    # Row locks are acquired in the same stable warehouse order to avoid inversions.
    if str(req.from_warehouse_id) <= str(req.to_warehouse_id):
        first_stock = await _get_stock_for_update(db, req.from_warehouse_id, req.product_id, lot_id)
        second_stock = await _get_stock_for_update(db, req.to_warehouse_id, req.product_id, lot_id)
        src_stock, dst_stock = first_stock, second_stock
    else:
        second_stock = await _get_stock_for_update(db, req.to_warehouse_id, req.product_id, lot_id)
        first_stock = await _get_stock_for_update(db, req.from_warehouse_id, req.product_id, lot_id)
        src_stock, dst_stock = first_stock, second_stock
    src_available = src_stock.quantity_available if src_stock else Decimal("0")
    if src_available < req.quantity:
        raise InsufficientStockError(src_available, req.quantity, product.name, from_wh.name)

    movement = StockMovement(
        reference_number=req.reference,
        movement_type=MovementType.TRANSFER,
        stock_type=StockType.PRODUCT,
        movement_date=date.today(),
        product_id=req.product_id,
        lot_id=lot_id,
        source_warehouse_id=req.from_warehouse_id,
        destination_warehouse_id=req.to_warehouse_id,
        quantity=req.quantity,
        notes=req.notes,
        created_by_id=created_by_id,
        idempotency_key=req.idempotency_key,
    )
    db.add(movement)

    # Deduct from source
    src_stock.quantity_on_hand -= req.quantity
    src_stock.quantity_available = src_stock.quantity_on_hand - src_stock.quantity_reserved

    # Add to destination
    dst = _upsert_stock(dst_stock, req.to_warehouse_id, req.product_id, lot_id, req.quantity)
    if not dst_stock:
        db.add(dst)

    await db.flush()
    await db.refresh(movement)
    return movement


async def entry_issue_replay(db: AsyncSession, req, created_by_id: uuid.UUID, kind) -> Optional[StockMovement]:
    """Receipt / issue already made with this idempotency key, else None; reusing the key for anything else is a 409."""
    done = (await db.execute(select(StockMovement).where(StockMovement.idempotency_key == req.idempotency_key))).scalar_one_or_none()
    if done is None:
        return None
    wh = done.destination_warehouse_id if kind == MovementType.RECEIPT else done.source_warehouse_id
    if not (done.movement_type == kind and done.created_by_id == created_by_id and done.product_id == req.product_id
            and wh == req.warehouse_id and Decimal(done.quantity) == Decimal(req.quantity)):
        raise HTTPException(status_code=409, detail="This idempotency key was already used for a different stock movement.")
    return done


async def transfer_replay(db: AsyncSession, req: StockTransferRequest, created_by_id: uuid.UUID) -> Optional[StockMovement]:
    """The movement already made with this idempotency key (a retry or double submit), else None.
    The key is bound to the user and the transfer it was first used for; reusing it for anything else is a 409."""
    from sqlalchemy.orm import selectinload
    done = (await db.execute(select(StockMovement).options(selectinload(StockMovement.lot))
                             .where(StockMovement.idempotency_key == req.idempotency_key))).scalar_one_or_none()
    if done is None:
        return None
    same = (done.movement_type == MovementType.TRANSFER and done.created_by_id == created_by_id
            and done.product_id == req.product_id and done.source_warehouse_id == req.from_warehouse_id
            and done.destination_warehouse_id == req.to_warehouse_id and Decimal(done.quantity) == Decimal(req.quantity)
            and (done.lot.lot_number if done.lot_id else None) == (req.lot_number or None))   # lot too (M48 review #8)
    if not same:
        raise HTTPException(status_code=409, detail="This idempotency key was already used for a different transfer.")
    return done


# ── Adjust / Delete stock record ──────────────────────────────────────────────

async def adjust_stock_record(
    db: AsyncSession,
    stock_id: uuid.UUID,
    new_quantity: Decimal,
    reason: str,
    reference: Optional[str],
    created_by_id: uuid.UUID,
) -> StockMovement:
    """
    Adjust a Stock record to a new quantity by creating an ADJUSTMENT movement.
    The delta can be positive (increase) or negative (decrease / write-off).
    Raises 422 if the adjustment would take stock below zero.
    """
    from sqlalchemy.orm import selectinload

    result = await db.execute(
        select(Stock).options(
            selectinload(Stock.product),
            selectinload(Stock.warehouse),
        ).where(Stock.id == stock_id).with_for_update()
    )
    stock = result.scalar_one_or_none()
    if not stock:
        raise HTTPException(status_code=404, detail="Stock record not found")

    new_qty = Decimal(str(new_quantity))
    if new_qty < 0:
        raise HTTPException(status_code=422, detail="New quantity cannot be negative")

    delta = new_qty - stock.quantity_on_hand

    if delta == 0:
        raise HTTPException(status_code=422, detail="New quantity is the same as current quantity — no adjustment needed")

    warehouse = stock.warehouse
    if not warehouse:
        raise HTTPException(status_code=422, detail="Stock record has no linked warehouse")

    ref = reference or f"ADJ-{stock_id}"
    movement = StockMovement(
        reference_number=ref,
        movement_type=MovementType.ADJUSTMENT,
        stock_type=stock.stock_type,
        movement_date=date.today(),
        product_id=stock.product_id,
        material_id=stock.material_id,
        lot_id=stock.lot_id,
        source_warehouse_id=stock.warehouse_id if delta < 0 else None,
        destination_warehouse_id=stock.warehouse_id if delta > 0 else None,
        quantity=abs(delta),
        notes=f"Stock adjustment: {reason}",
        created_by_id=created_by_id,
    )
    db.add(movement)

    stock.quantity_on_hand = new_qty
    stock.quantity_available = stock.quantity_on_hand - stock.quantity_reserved

    await db.flush()
    await db.refresh(movement)
    return movement


async def delete_stock_record(
    db: AsyncSession,
    stock_id: uuid.UUID,
    created_by_id: uuid.UUID,
) -> None:
    """
    Delete a Stock record.
    - Allowed only when quantity_on_hand == 0 (stock already cleared).
    - Returns structured 409 if stock still has quantity.
    """
    result = await db.execute(select(Stock).where(Stock.id == stock_id).with_for_update())
    stock = result.scalar_one_or_none()
    if not stock:
        raise HTTPException(status_code=404, detail="Stock record not found")

    from sqlalchemy import func as sqfunc
    movement_count = (await db.execute(
        select(sqfunc.count()).select_from(StockMovement).where(
            StockMovement.product_id == stock.product_id,
            (StockMovement.source_warehouse_id == stock.warehouse_id) |
            (StockMovement.destination_warehouse_id == stock.warehouse_id),
        )
    )).scalar_one()

    if stock.quantity_on_hand != 0:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "INVENTORY_RECORD_NOT_EMPTY",
                "message": (
                    f"This stock record cannot be deleted because it still has "
                    f"{stock.quantity_on_hand} units on hand. "
                    "Adjust the stock to zero first."
                ),
                "details": {
                    "stockId": str(stock_id),
                    "quantityOnHand": float(stock.quantity_on_hand),
                    "references": [
                        {
                            "module": "Stock Movements",
                            "count": movement_count,
                            "hint": "Issue or write off remaining stock first.",
                        }
                    ],
                },
            },
        )

    await db.delete(stock)
    await db.flush()


async def reverse_movement_record(
    db: AsyncSession,
    movement_id: uuid.UUID,
    created_by_id: uuid.UUID,
) -> StockMovement:
    """M57.S01.T009 (audit E11): the ledger is immutable, so a mistaken movement is undone by a reversal movement.

    The reversal has the same type, item, lot and warehouses with the negated quantity and cost (a storno), so every sum over
    the ledger nets to zero; `reversal_of_id` links it to the original (unique: reversed at most once). Stock goes back on the
    source side and comes off the destination side. Refused (409): a reversal itself, an already reversed movement, a movement
    with a posted journal (reverse its source document), a receipt whose FIFO cost layer was already consumed, or a result
    below zero. Before, the row was deleted and a decreasing ADJUSTMENT was reversed in the wrong direction."""
    movement = (await db.execute(select(StockMovement).where(StockMovement.id == movement_id).with_for_update())).scalar_one_or_none()
    if not movement:
        raise HTTPException(status_code=404, detail="Stock movement not found")

    def refuse(code: str, message: str):
        raise HTTPException(status_code=409, detail={"code": code, "message": message,
                                                     "details": {"movementId": str(movement_id)}})

    if movement.reversal_of_id:
        refuse("MOVEMENT_IS_A_REVERSAL", "This movement is itself a reversal and cannot be reversed.")
    if (await db.execute(select(StockMovement.id).where(StockMovement.reversal_of_id == movement_id))).first():
        refuse("MOVEMENT_ALREADY_REVERSED", "This movement has already been reversed.")
    if movement.journal_entry_id or getattr(movement.accounting_status, "value", None) == "POSTED":
        refuse("MOVEMENT_POSTED_TO_GL", "This movement is posted to the general ledger. Reverse its source document instead.")

    layers = (await db.execute(select(CostLayer).where(CostLayer.movement_id == movement_id).with_for_update())).scalars().all()
    if any(layer.qty_remaining != layer.qty_received for layer in layers):
        refuse("MOVEMENT_STOCK_ALREADY_CONSUMED", "Stock from this receipt was already issued. Reverse the later movements first.")

    async def shift(warehouse_id: Optional[uuid.UUID], delta: Decimal) -> None:
        if not warehouse_id:
            return
        filters = [Stock.warehouse_id == warehouse_id, Stock.stock_type == movement.stock_type,
                   Stock.lot_id == movement.lot_id if movement.lot_id else Stock.lot_id.is_(None)]
        filters.append(Stock.product_id == movement.product_id if movement.stock_type == StockType.PRODUCT
                       else Stock.material_id == movement.material_id)
        stock = (await db.execute(select(Stock).where(and_(*filters)).with_for_update())).scalars().first()
        new_qty = (stock.quantity_on_hand if stock else Decimal("0")) + delta
        if new_qty < 0:
            refuse("MOVEMENT_REVERSAL_WOULD_CAUSE_NEGATIVE_STOCK",
                   "Reversing this movement would bring stock below zero. Reverse or adjust dependent movements first.")
        if stock is None:
            stock = Stock(warehouse_id=warehouse_id, stock_type=movement.stock_type, product_id=movement.product_id,
                          material_id=movement.material_id, lot_id=movement.lot_id,
                          quantity_on_hand=Decimal("0"), quantity_reserved=Decimal("0"), quantity_available=Decimal("0"))
            db.add(stock)
        stock.quantity_on_hand = new_qty
        stock.quantity_available = stock.quantity_on_hand - (stock.quantity_reserved or 0)

    await shift(movement.source_warehouse_id, movement.quantity)          # stock goes back where it came from
    await shift(movement.destination_warehouse_id, -movement.quantity)    # and leaves where it arrived
    for layer in layers:
        layer.qty_remaining = Decimal("0")
        layer.total_value = Decimal("0")
        layer.is_exhausted = True

    reversal = StockMovement(
        reference_number=f"REV-{movement.reference_number}"[:100],
        movement_type=movement.movement_type, stock_type=movement.stock_type, movement_date=date.today(),
        product_id=movement.product_id, material_id=movement.material_id, lot_id=movement.lot_id,
        source_warehouse_id=movement.source_warehouse_id, destination_warehouse_id=movement.destination_warehouse_id,
        source_location_id=movement.source_location_id, destination_location_id=movement.destination_location_id,
        quantity=-movement.quantity, unit_cost=movement.unit_cost,
        total_cost=-movement.total_cost if movement.total_cost is not None else None,
        notes=f"Reversal of {movement.reference_number}", created_by_id=created_by_id, reversal_of_id=movement.id,
    )
    db.add(reversal)
    await db.flush()
    await db.refresh(reversal)
    return reversal


# ── Enriched queries ───────────────────────────────────────────────────────────

async def get_stock_summary(
    db: AsyncSession,
    warehouse_id: Optional[uuid.UUID] = None,
    product_id: Optional[uuid.UUID] = None,
    skip: int = 0,
    limit: int = 100,
) -> List[StockSummaryRead]:
    """Return stock rows joined with product, warehouse and lot names."""
    from sqlalchemy.orm import selectinload

    q = (
        select(Stock)
        .options(
            selectinload(Stock.product),
            selectinload(Stock.warehouse),
            selectinload(Stock.lot),
        )
        .where(Stock.stock_type == StockType.PRODUCT)
    )
    if warehouse_id:
        q = q.where(Stock.warehouse_id == warehouse_id)
    if product_id:
        q = q.where(Stock.product_id == product_id)

    result = await db.execute(q.offset(skip).limit(limit))
    rows: List[Stock] = list(result.scalars().all())

    out = []
    for s in rows:
        below_reorder = (
            s.product is not None
            and s.quantity_available < s.product.reorder_point
        )
        out.append(StockSummaryRead(
            id=s.id,
            stock_type=s.stock_type,
            product_id=s.product_id,
            product_sku=s.product.sku if s.product else None,
            product_name=s.product.name if s.product else None,
            warehouse_id=s.warehouse_id,
            warehouse_code=s.warehouse.code if s.warehouse else "",
            warehouse_name=s.warehouse.name if s.warehouse else "",
            lot_id=s.lot_id,
            lot_number=s.lot.lot_number if s.lot else None,
            expiry_date=s.lot.expiry_date if s.lot else None,
            is_blocked=bool(s.is_blocked),   # was never filled: blocked stock showed as unblocked
            quantity_on_hand=s.quantity_on_hand,
            quantity_reserved=s.quantity_reserved,
            quantity_available=s.quantity_available,
            quantity_quarantine=stock_quantities(s.quantity_on_hand, s.quantity_reserved, s.is_blocked,
                                                 bool(s.lot and s.lot.is_quarantine))["quarantine"],
            is_below_reorder=below_reorder,
        ))
    return out


async def get_movement_detail(
    db: AsyncSession,
    warehouse_id: Optional[uuid.UUID] = None,
    product_id: Optional[uuid.UUID] = None,
    skip: int = 0,
    limit: int = 100,
) -> List[MovementDetailRead]:
    from sqlalchemy.orm import selectinload

    q = (
        select(StockMovement)
        .options(
            selectinload(StockMovement.source_warehouse),
            selectinload(StockMovement.destination_warehouse),
            selectinload(StockMovement.created_by),
        )
        .order_by(StockMovement.movement_date.desc(), StockMovement.created_at.desc())
    )
    if warehouse_id:
        q = q.where(
            (StockMovement.source_warehouse_id == warehouse_id) |
            (StockMovement.destination_warehouse_id == warehouse_id)
        )
    if product_id:
        q = q.where(StockMovement.product_id == product_id)

    result = await db.execute(q.offset(skip).limit(limit))
    movements = list(result.scalars().all())

    # Bulk-fetch product names
    product_ids = {m.product_id for m in movements if m.product_id}
    products: dict[uuid.UUID, Product] = {}
    if product_ids:
        pr = await db.execute(select(Product).where(Product.id.in_(product_ids)))
        for p in pr.scalars():
            products[p.id] = p

    reversed_by = dict((await db.execute(select(StockMovement.reversal_of_id, StockMovement.id).where(
        StockMovement.reversal_of_id.in_([m.id for m in movements])))).all()) if movements else {}

    out = []
    for m in movements:
        product = products.get(m.product_id) if m.product_id else None
        out.append(MovementDetailRead(
            id=m.id,
            reference_number=m.reference_number,
            movement_type=m.movement_type,
            stock_type=m.stock_type,
            movement_date=m.movement_date,
            product_id=m.product_id,
            material_id=m.material_id,
            lot_id=m.lot_id,
            source_warehouse_id=m.source_warehouse_id,
            destination_warehouse_id=m.destination_warehouse_id,
            quantity=m.quantity,
            unit_cost=m.unit_cost,
            total_cost=m.total_cost,
            notes=m.notes,
            created_by_id=m.created_by_id,
            product_sku=product.sku if product else None,
            product_name=product.name if product else None,
            source_warehouse_name=m.source_warehouse.name if m.source_warehouse else None,
            destination_warehouse_name=m.destination_warehouse.name if m.destination_warehouse else None,
            created_by_username=m.created_by.username if m.created_by else None,
            reversal_of_id=m.reversal_of_id,
            reversed_by_id=reversed_by.get(m.id),
        ))
    return out


# ── Cost Layer management ──────────────────────────────────────────────────────

async def create_cost_layer(
    db: AsyncSession,
    *,
    stock_type: StockType,
    product_id: Optional[uuid.UUID],
    material_id: Optional[uuid.UUID],
    lot_id: Optional[uuid.UUID],
    warehouse_id: Optional[uuid.UUID],
    movement_id: Optional[uuid.UUID],
    receipt_date: date,
    qty: Decimal,
    unit_cost: Decimal,
) -> CostLayer:
    """Create a FIFO cost layer on goods receipt."""
    layer = CostLayer(
        stock_type=stock_type,
        product_id=product_id,
        material_id=material_id,
        lot_id=lot_id,
        warehouse_id=warehouse_id,
        movement_id=movement_id,
        receipt_date=receipt_date,
        qty_received=qty,
        qty_remaining=qty,
        unit_cost=unit_cost,
        total_value=qty * unit_cost,
        is_exhausted=False,
    )
    db.add(layer)
    await db.flush()
    return layer


async def consume_fifo_value(
    db: AsyncSession,
    *,
    stock_type: StockType,
    product_id: Optional[uuid.UUID],
    material_id: Optional[uuid.UUID],
    warehouse_id: Optional[uuid.UUID],
    qty_to_consume: Decimal,
) -> tuple[Decimal, Decimal]:
    """
    Consume cost layers FIFO order (oldest receipt first). Returns (quantity actually consumed, its cost value), so a
    caller short of layers sees the shortfall instead of an average that hides it. Layers are row-locked (M52.S01.T016):
    two concurrent consumers of the same product serialise and neither loses a decrement.
    """
    q = select(CostLayer).where(
        CostLayer.stock_type == stock_type,
        CostLayer.is_exhausted.is_(False),
    ).order_by(CostLayer.receipt_date.asc(), CostLayer.created_at.asc(), CostLayer.id.asc()).with_for_update()

    if product_id:
        q = q.where(CostLayer.product_id == product_id)
    if material_id:
        q = q.where(CostLayer.material_id == material_id)
    if warehouse_id:
        q = q.where(CostLayer.warehouse_id == warehouse_id)

    result = await db.execute(q.execution_options(populate_existing=True))
    layers = list(result.scalars().all())

    remaining = qty_to_consume
    total_cost_consumed = Decimal("0")

    for layer in layers:
        if remaining <= 0:
            break
        take = min(layer.qty_remaining, remaining)
        total_cost_consumed += take * layer.unit_cost
        layer.qty_remaining -= take
        layer.total_value = layer.qty_remaining * layer.unit_cost
        if layer.qty_remaining <= 0:
            layer.is_exhausted = True
        remaining -= take

    await db.flush()
    return qty_to_consume - remaining, total_cost_consumed


async def consume_fifo_layers(
    db: AsyncSession,
    *,
    stock_type: StockType,
    product_id: Optional[uuid.UUID],
    material_id: Optional[uuid.UUID],
    warehouse_id: Optional[uuid.UUID],
    qty_to_consume: Decimal,
) -> Decimal:
    """Weighted average cost of the consumed quantity (see consume_fifo_value)."""
    consumed, cost = await consume_fifo_value(db, stock_type=stock_type, product_id=product_id, material_id=material_id,
                                              warehouse_id=warehouse_id, qty_to_consume=qty_to_consume)
    return (cost / consumed).quantize(Decimal("0.0001")) if consumed > 0 else Decimal("0")


# ── Inventory Valuation Report ─────────────────────────────────────────────────

async def inventory_valuation_report(
    db: AsyncSession,
    warehouse_id: Optional[uuid.UUID] = None,
) -> ValuationSummary:
    """
    Compute inventory value for all active stocks using FIFO, WAC, and Standard cost.
    Returns all three side-by-side per stock line.
    """
    from sqlalchemy.orm import selectinload
    from app.models.master import Material

    q = select(Stock).options(
        selectinload(Stock.product),
        selectinload(Stock.material),
        selectinload(Stock.warehouse),
        selectinload(Stock.lot),
    )
    if warehouse_id:
        q = q.where(Stock.warehouse_id == warehouse_id)
    q = q.where(Stock.quantity_on_hand > 0)
    stocks = (await db.execute(q)).scalars().all()

    rows: list[ValuationRow] = []
    total_fifo = Decimal("0")

    # M52.S01.T005: one grouped query per item kind instead of one query per stock row (was N+1: 3,200 round trips, ~10 s)
    layers: dict = {}
    for key_col, kind in ((CostLayer.product_id, "p"), (CostLayer.material_id, "m")):
        for wid, item_id, val, qty_rem in (await db.execute(
            select(CostLayer.warehouse_id, key_col, func.coalesce(func.sum(CostLayer.total_value), 0),
                   func.coalesce(func.sum(CostLayer.qty_remaining), 0))
            .where(CostLayer.is_exhausted.is_(False), key_col.is_not(None))
            .group_by(CostLayer.warehouse_id, key_col)
        )).all():
            layers[(kind, wid, item_id)] = (val, qty_rem)

    for s in stocks:
        qty = Decimal(str(s.quantity_on_hand))
        is_product = s.stock_type == StockType.PRODUCT

        lr = layers.get(("p", s.warehouse_id, s.product_id) if is_product and s.product_id else ("m", s.warehouse_id, s.material_id), (0, 0))
        fifo_value = Decimal(str(lr[0]))
        layer_qty = Decimal(str(lr[1]))
        fifo_unit = (fifo_value / layer_qty).quantize(Decimal("0.0001")) if layer_qty > 0 else None
        fifo_total = (fifo_unit * qty) if fifo_unit else None

        # WAC: total layer value / total layer qty (same formula)
        wac_unit = fifo_unit  # same layers, same result
        wac_total = fifo_total

        # Standard cost
        std_unit = None
        if is_product and s.product:
            std_unit = Decimal(str(s.product.standard_cost)) if s.product.standard_cost else None
        elif s.material:
            std_unit = Decimal(str(s.material.standard_cost)) if s.material.standard_cost else None

        std_total = (std_unit * qty) if std_unit else None

        if fifo_total:
            total_fifo += fifo_total

        item = s.product if is_product else s.material
        rows.append(ValuationRow(
            stock_type=s.stock_type.value,
            item_id=s.product_id or s.material_id,
            item_sku=item.sku if item and hasattr(item, "sku") else (item.code if item else None),
            item_name=item.name if item else None,
            warehouse_id=s.warehouse_id,
            warehouse_name=s.warehouse.name if s.warehouse else None,
            lot_id=s.lot_id,
            lot_number=s.lot.lot_number if s.lot else None,
            qty_on_hand=qty,
            fifo_unit_cost=fifo_unit,
            fifo_total_value=fifo_total,
            wac_unit_cost=wac_unit,
            wac_total_value=wac_total,
            std_unit_cost=std_unit,
            std_total_value=std_total,
        ))

    return ValuationSummary(
        method="FIFO",
        total_value=total_fifo,
        item_count=len(rows),
        rows=rows,
    )


# ── Inventory Aging Report ─────────────────────────────────────────────────────

def _aging_bucket(days: int) -> str:
    if days <= 30:  return "0-30"
    if days <= 60:  return "31-60"
    if days <= 90:  return "61-90"
    if days <= 180: return "91-180"
    return "180+"


async def inventory_aging_report(
    db: AsyncSession,
    warehouse_id: Optional[uuid.UUID] = None,
) -> List[AgingRow]:
    """Return one row per active cost layer showing days held and value."""
    from app.models.master import Material

    q = select(CostLayer).where(
        CostLayer.is_exhausted.is_(False),
        CostLayer.qty_remaining > 0,
    ).order_by(CostLayer.receipt_date.asc())

    if warehouse_id:
        q = q.where(CostLayer.warehouse_id == warehouse_id)

    layers = (await db.execute(q)).scalars().all()

    if not layers:
        return []

    product_ids = {l.product_id for l in layers if l.product_id}
    material_ids = {l.material_id for l in layers if l.material_id}
    lot_ids = {l.lot_id for l in layers if l.lot_id}

    products = {}
    if product_ids:
        from app.models.master import Product as Prod
        pr = await db.execute(select(Prod).where(Prod.id.in_(product_ids)))
        products = {p.id: p for p in pr.scalars()}

    materials = {}
    if material_ids:
        from app.models.master import Material as Mat
        mr = await db.execute(select(Mat).where(Mat.id.in_(material_ids)))
        materials = {m.id: m for m in mr.scalars()}

    lots = {}
    if lot_ids:
        from app.models.inventory import Lot as LotModel
        lr = await db.execute(select(LotModel).where(LotModel.id.in_(lot_ids)))
        lots = {l.id: l for l in lr.scalars()}

    today = date.today()
    rows = []
    for layer in layers:
        days_held = (today - layer.receipt_date).days
        item = products.get(layer.product_id) if layer.product_id else materials.get(layer.material_id)
        lot = lots.get(layer.lot_id) if layer.lot_id else None
        rows.append(AgingRow(
            stock_type=layer.stock_type.value,
            item_id=layer.product_id or layer.material_id,
            item_sku=item.sku if item and hasattr(item, "sku") else (item.code if item else None),
            item_name=item.name if item else None,
            lot_id=layer.lot_id,
            lot_number=lot.lot_number if lot else None,
            receipt_date=layer.receipt_date,
            days_held=days_held,
            qty_remaining=layer.qty_remaining,
            unit_cost=layer.unit_cost,
            total_value=layer.total_value,
            aging_bucket=_aging_bucket(days_held),
        ))
    return rows
