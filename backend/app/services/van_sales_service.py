"""Van Sales / Mobile POS service — route sales, stock, payments, offline sync."""
from __future__ import annotations
import secrets

import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import select, and_, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from fastapi import HTTPException

from app.models.van_sales import (
    Van, VanStock, VanStockMovement, VanVisit, VanSalesTxn,
    VanSalesTxnLine, VanPayment, VanReconciliation, VSAIRecommendation,
    VanStatus, TxnType, TxnStatus, PaymentStatus, VisitStatus,
    ReconciliationStatus, VSAIAgentType, VSAIRecStatus,
)
from app.models.sales import Customer
from app.schemas.van_sales import (
    VanCreate, VanUpdate, StockLoadRequest,
    VisitCreate, VisitCheckIn, TxnCreate, PaymentCreate,
    ReconciliationCreate, SyncPayload, SyncResult, VSAIRecAck,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _D(v) -> Decimal:
    return Decimal(str(v)) if v is not None else Decimal("0")


def _gen_txn_no(prefix: str = "VS") -> str:
    ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    rnd = secrets.token_hex(4).upper()
    return f"{prefix}-{ts}-{rnd}"


def _gen_receipt_no() -> str:
    return f"RCP-{datetime.utcnow().strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}"


# ── Van CRUD ──────────────────────────────────────────────────────────────────

async def list_vans(
    db: AsyncSession, status: Optional[str] = None, skip: int = 0, limit: int = 50
) -> List[Van]:
    q = select(Van)
    if status:
        q = q.where(Van.status == status)
    result = await db.execute(q.order_by(Van.van_code).offset(skip).limit(limit))
    return result.scalars().all()


async def get_van(db: AsyncSession, van_id: uuid.UUID) -> Optional[Van]:
    return await db.get(Van, van_id)


async def create_van(db: AsyncSession, payload: VanCreate) -> Van:
    v = Van(**payload.model_dump())
    db.add(v)
    await db.commit()
    await db.refresh(v)
    return v


async def update_van(db: AsyncSession, van: Van, payload: VanUpdate) -> Van:
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(van, field, value)
    await db.commit()
    await db.refresh(van)
    return van


# ── Van Stock ─────────────────────────────────────────────────────────────────

async def get_van_stock(db: AsyncSession, van_id: uuid.UUID) -> List[VanStock]:
    result = await db.execute(
        select(VanStock).where(VanStock.van_id == van_id).order_by(VanStock.created_at)
    )
    return result.scalars().all()


async def load_stock(
    db: AsyncSession, van: Van, payload: StockLoadRequest, user_id: Optional[uuid.UUID]
) -> List[VanStock]:
    # day start (owner 2026-12-07): what is loaded leaves the van's home warehouse; day end brings the rest back
    if van.warehouse_id is None:
        raise HTTPException(409, "This van has no home warehouse: set it before loading stock.")
    from app.schemas.inventory import StockIssueRequest
    from app.services import inventory_service as inv
    updated: list[VanStock] = []
    for line in payload.lines:
        await inv.stock_issue(db, StockIssueRequest(product_id=line.item_id, warehouse_id=van.warehouse_id, quantity=line.quantity,
                                                    lot_number=await _lot_number(db, line.batch_id), reference=f"VANLOAD-{van.van_code}",
                                                    notes=f"Loaded on van {van.van_code}"), user_id)
        existing = await db.execute(
            select(VanStock).where(
                VanStock.van_id == van.id,
                VanStock.item_id == line.item_id,
                VanStock.batch_id == line.batch_id,
            ).order_by(VanStock.id).with_for_update().execution_options(populate_existing=True)
        )
        vs = existing.scalars().first()
        if vs:
            vs.quantity += line.quantity
        else:
            vs = VanStock(
                van_id=van.id,
                item_id=line.item_id,
                batch_id=line.batch_id,
                quantity=line.quantity,
                uom=line.uom,
                unit_cost=line.unit_cost,
            )
            db.add(vs)

        mov = VanStockMovement(
            van_id=van.id,
            item_id=line.item_id,
            batch_id=line.batch_id,
            movement_type="LOAD",
            quantity=line.quantity,
            reference_no=f"LOAD-{datetime.utcnow().strftime('%Y%m%d')}",
            moved_by=user_id,
            notes=payload.notes,
        )
        db.add(mov)
        updated.append(vs)

    await db.commit()
    return updated


async def _lot_number(db: AsyncSession, lot_id: Optional[uuid.UUID]) -> Optional[str]:
    if lot_id is None:
        return None
    from app.models.inventory import Lot
    lot = await db.get(Lot, lot_id)
    return lot.lot_number if lot else None


CASH_CUSTOMER_CODE = "CASH-STREET"


async def cash_customer(db: AsyncSession) -> Customer:
    """The one customer record for street buyers who pay on the spot (owner 2026-12-07): their sales count as cash due."""
    c = (await db.execute(select(Customer).where(Customer.code == CASH_CUSTOMER_CODE))).scalars().first()
    if c is None:
        c = Customer(code=CASH_CUSTOMER_CODE, name="Cash customer (street sales)", currency="KES")
        db.add(c)
        await db.flush()
    return c


class VanStockShortage(Exception):
    """A van sale needs more than the van holds (not a ValueError: sync counts ValueError as a duplicate)."""


async def _deduct_van_stock(
    db: AsyncSession, van_id: uuid.UUID, item_id: uuid.UUID,
    batch_id: Optional[uuid.UUID], qty: Decimal, txn_no: str
) -> None:
    # lock the van's stock row: two sales on one van at the same moment are applied one after the other, and a sale
    # above what the van holds is refused instead of being clamped to zero (which hid the shortage)
    result = await db.execute(
        select(VanStock).where(
            VanStock.van_id == van_id,
            VanStock.item_id == item_id,
            VanStock.batch_id.is_(None) if batch_id is None else VanStock.batch_id == batch_id,
        ).order_by(VanStock.id).with_for_update().execution_options(populate_existing=True)
    )
    vs = result.scalars().first()
    held = (vs.quantity - (vs.reserved_qty or Decimal("0"))) if vs else Decimal("0")
    if held < qty:
        raise VanStockShortage(f"Van holds {max(held, Decimal('0'))} of item {item_id}; the sale needs {qty}. "
                               "Load the van or record the count difference first.")
    vs.quantity = vs.quantity - qty
    mov = VanStockMovement(
        van_id=van_id, item_id=item_id, batch_id=batch_id,
        movement_type="SALE", quantity=-qty, reference_no=txn_no,
    )
    db.add(mov)


async def _add_van_stock(
    db: AsyncSession, van_id: uuid.UUID, item_id: uuid.UUID,
    batch_id: Optional[uuid.UUID], qty: Decimal, txn_no: str, uom: str
) -> None:
    result = await db.execute(
        select(VanStock).where(
            VanStock.van_id == van_id,
            VanStock.item_id == item_id,
            VanStock.batch_id == batch_id,
        ).order_by(VanStock.id).with_for_update().execution_options(populate_existing=True)
    )
    vs = result.scalars().first()
    if vs:
        vs.quantity += qty
    else:
        vs = VanStock(van_id=van_id, item_id=item_id, batch_id=batch_id, quantity=qty, uom=uom)
        db.add(vs)
    mov = VanStockMovement(
        van_id=van_id, item_id=item_id, batch_id=batch_id,
        movement_type="RETURN", quantity=qty, reference_no=txn_no,
    )
    db.add(mov)


# ── Visits ────────────────────────────────────────────────────────────────────

async def list_visits(
    db: AsyncSession, van_id: uuid.UUID, route_date: Optional[date] = None
) -> List[VanVisit]:
    q = select(VanVisit).where(VanVisit.van_id == van_id)
    if route_date:
        q = q.where(VanVisit.route_date == route_date)
    result = await db.execute(q.order_by(VanVisit.sequence_no.nullslast(), VanVisit.planned_time))
    return result.scalars().all()


async def create_visit(
    db: AsyncSession, van: Van, payload: VisitCreate
) -> VanVisit:
    if payload.offline_id:
        existing = await db.execute(
            select(VanVisit).where(VanVisit.offline_id == payload.offline_id)
        )
        if existing.scalars().first():
            raise ValueError(f"Visit with offline_id {payload.offline_id} already exists")

    visit = VanVisit(
        van_id=van.id,
        route_id=van.route_id,
        customer_id=payload.customer_id,
        route_date=payload.route_date,
        sequence_no=payload.sequence_no,
        planned_time=payload.planned_time,
        offline_id=payload.offline_id,
        notes=payload.notes,
        status=VisitStatus.PLANNED.value,
    )
    db.add(visit)
    await db.commit()
    await db.refresh(visit)
    return visit


async def check_in_visit(
    db: AsyncSession, visit: VanVisit, payload: VisitCheckIn
) -> VanVisit:
    if visit.status != VisitStatus.PLANNED.value:
        raise ValueError(f"Visit is {visit.status}; only a PLANNED visit can be checked in")
    visit.status = VisitStatus.CHECKED_IN.value
    visit.check_in_time = datetime.utcnow()
    if payload.gps_lat is not None:
        visit.gps_lat, visit.gps_lng = payload.gps_lat, payload.gps_lng
        visit.gps_accuracy_m = payload.gps_accuracy_m
    await db.commit()
    await db.refresh(visit)
    return visit


async def check_out_visit(
    db: AsyncSession, visit: VanVisit, notes: Optional[str] = None
) -> VanVisit:
    visit.status = VisitStatus.COMPLETED.value
    visit.check_out_time = datetime.utcnow()
    if notes:
        visit.notes = notes
    await db.commit()
    await db.refresh(visit)
    return visit


async def mark_missed_visit(
    db: AsyncSession, visit: VanVisit, reason: Optional[str]
) -> VanVisit:
    visit.status = VisitStatus.MISSED.value
    visit.missed_reason = reason
    await db.commit()
    await db.refresh(visit)
    return visit


# ── Transactions ──────────────────────────────────────────────────────────────

def _calc_lines(lines_data: list) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    subtotal = discount_total = tax_total = grand_total = Decimal("0")
    for l in lines_data:
        qty = _D(l.quantity)
        price = _D(l.unit_price)
        disc_pct = _D(l.discount_pct)
        tax_pct = _D(l.tax_pct)

        gross = qty * price
        disc_amt = gross * disc_pct / 100
        taxable = gross - disc_amt
        tax_amt = taxable * tax_pct / 100
        line_total = taxable + tax_amt

        subtotal += gross
        discount_total += disc_amt
        tax_total += tax_amt
        grand_total += line_total

    return subtotal, discount_total, tax_total, grand_total


async def create_transaction(
    db: AsyncSession, van: Van, payload: TxnCreate, user_id: Optional[uuid.UUID]
) -> VanSalesTxn:
    # Dedup by offline_id
    if payload.offline_id:
        existing = await db.execute(
            select(VanSalesTxn).where(VanSalesTxn.offline_id == payload.offline_id)
        )
        if existing.scalars().first():
            raise ValueError(f"Transaction with offline_id {payload.offline_id} already synced")

    subtotal, discount_total, tax_total, grand_total = _calc_lines(payload.lines)

    txn = VanSalesTxn(
        txn_no=_gen_txn_no("VS" if payload.txn_type == "SALE" else "VR"),
        van_id=van.id,
        route_id=van.route_id,
        customer_id=payload.customer_id,
        visit_id=payload.visit_id,
        driver_id=user_id,
        txn_type=payload.txn_type,
        txn_datetime=_naive_utc(payload.txn_datetime),
        status=TxnStatus.CONFIRMED.value,
        payment_status=PaymentStatus.UNPAID.value,
        subtotal=subtotal,
        discount_amount=discount_total,
        tax_amount=tax_total,
        total_amount=grand_total,
        paid_amount=Decimal("0"),
        balance_due=grand_total,
        price_list_id=payload.price_list_id,
        offline_id=payload.offline_id,
        device_id=payload.device_id,
        notes=payload.notes,
    )
    db.add(txn)
    await db.flush()

    for lp in payload.lines:
        qty = _D(lp.quantity)
        price = _D(lp.unit_price)
        disc_pct = _D(lp.discount_pct)
        tax_pct = _D(lp.tax_pct)
        gross = qty * price
        disc_amt = gross * disc_pct / 100
        taxable = gross - disc_amt
        tax_amt = taxable * tax_pct / 100
        line_total = taxable + tax_amt

        line = VanSalesTxnLine(
            txn_id=txn.id,
            item_id=lp.item_id,
            batch_id=lp.batch_id,
            uom=lp.uom,
            quantity=qty,
            unit_price=price,
            discount_pct=disc_pct,
            discount_amt=disc_amt,
            tax_pct=tax_pct,
            tax_amt=tax_amt,
            line_total=line_total,
            return_reason=lp.return_reason,
            notes=lp.notes,
        )
        db.add(line)

    # Adjust van stock, rows in one fixed order so two transactions on one van cannot deadlock
    for lp in sorted(payload.lines, key=lambda x: (str(x.item_id), str(x.batch_id or ""))):
        if payload.txn_type == TxnType.SALE.value:
            await _deduct_van_stock(db, van.id, lp.item_id, lp.batch_id, _D(lp.quantity), txn.txn_no)
        elif payload.txn_type == TxnType.RETURN.value:
            await _add_van_stock(db, van.id, lp.item_id, lp.batch_id, _D(lp.quantity), txn.txn_no, lp.uom)

    await db.commit()
    await db.refresh(txn)
    return txn


async def list_transactions(
    db: AsyncSession, van_id: uuid.UUID, route_date: Optional[date] = None,
    skip: int = 0, limit: int = 100
) -> List[VanSalesTxn]:
    q = select(VanSalesTxn).options(
        selectinload(VanSalesTxn.lines),
        selectinload(VanSalesTxn.payments),
    ).where(VanSalesTxn.van_id == van_id)
    if route_date:
        q = q.where(route_day(VanSalesTxn.txn_datetime, route_date))
    result = await db.execute(q.order_by(VanSalesTxn.txn_datetime.desc()).offset(skip).limit(limit))
    return result.scalars().all()


async def get_transaction(db: AsyncSession, txn_id: uuid.UUID) -> Optional[VanSalesTxn]:
    result = await db.execute(
        select(VanSalesTxn).options(
            selectinload(VanSalesTxn.lines),
            selectinload(VanSalesTxn.payments),
        ).where(VanSalesTxn.id == txn_id)
    )
    return result.scalars().first()


# ── Payments ──────────────────────────────────────────────────────────────────

ROUTE_TZ = ZoneInfo("Africa/Nairobi")   # a route day is a Kenyan business day; txn times are stored as naive UTC


def route_day_start(d: date) -> datetime:
    """Naive UTC start of the Nairobi calendar day d."""
    return datetime.combine(d, time(0), ROUTE_TZ).astimezone(timezone.utc).replace(tzinfo=None)


def route_day(col, d: date):
    """col (naive UTC) falls on the Nairobi calendar day d: a sale at 01:00 Nairobi time belongs to that day, not to the UTC day before."""
    start = route_day_start(d)
    return and_(col >= start, col < start + timedelta(days=1))


def _naive_utc(v: datetime) -> datetime:
    """The van tables use naive UTC DateTime columns; browsers send ISO times with "Z"."""
    return v.astimezone(timezone.utc).replace(tzinfo=None) if v.tzinfo is not None else v


async def payment_by_offline_id(db: AsyncSession, offline_id: Optional[str]) -> Optional[VanPayment]:
    if not offline_id:
        return None
    return (await db.execute(select(VanPayment).where(VanPayment.offline_id == offline_id))).scalars().first()


async def add_payment(
    db: AsyncSession, txn: VanSalesTxn, payload: PaymentCreate, user_id: Optional[uuid.UUID]
) -> VanPayment:
    """Idempotent on payload.offline_id: a resend returns the payment already booked (same txn) and changes nothing."""
    existing = await payment_by_offline_id(db, payload.offline_id)
    if existing is not None:
        if existing.txn_id != txn.id:
            raise ValueError("Payment offline_id already used for another transaction")
        return existing
    payment = VanPayment(
        txn_id=txn.id,
        method=payload.method,
        amount=payload.amount,
        reference_no=payload.reference_no,
        collected_at=_naive_utc(payload.collected_at),
        collected_by=user_id,
        receipt_no=_gen_receipt_no(),
        notes=payload.notes,
        offline_id=payload.offline_id,
    )
    db.add(payment)

    txn.paid_amount = (txn.paid_amount or Decimal("0")) + payload.amount
    txn.balance_due = max(Decimal("0"), (txn.total_amount or Decimal("0")) - txn.paid_amount)
    if txn.balance_due == 0:
        txn.payment_status = PaymentStatus.PAID.value
    elif txn.paid_amount > 0:
        txn.payment_status = PaymentStatus.PARTIAL.value

    await db.commit()
    await db.refresh(payment)
    return payment


# ── Reconciliation ────────────────────────────────────────────────────────────

async def create_reconciliation(
    db: AsyncSession, van: Van, payload: ReconciliationCreate, user_id: Optional[uuid.UUID]
) -> VanReconciliation:
    """Driver's day end: counted stock and cash in. sold = loaded - remaining; cash due = sales - returns - M-Pesa - credit
    (credit = what named customers still owe or paid on account; a cash-customer sale is always cash)."""
    route_date = payload.route_date
    txns = (await db.execute(
        select(VanSalesTxn).options(selectinload(VanSalesTxn.lines), selectinload(VanSalesTxn.payments)).where(
            VanSalesTxn.van_id == van.id, route_day(VanSalesTxn.txn_datetime, route_date),
            VanSalesTxn.status != TxnStatus.CANCELLED.value))).scalars().all()
    cash_id = (await cash_customer(db)).id
    sales = [t for t in txns if t.txn_type == TxnType.SALE.value]
    total_sales = sum((_D(t.total_amount) for t in sales), Decimal("0"))
    total_returns = sum((_D(t.total_amount) for t in txns if t.txn_type == TxnType.RETURN.value), Decimal("0"))
    pays = [p for t in txns for p in t.payments]
    total_cash = sum((_D(p.amount) for p in pays if p.method == "CASH"), Decimal("0"))
    total_mpesa = sum((_D(p.amount) for p in pays if p.method == "MPESA"), Decimal("0"))
    total_credit = (sum((_D(p.amount) for p in pays if p.method == "CREDIT"), Decimal("0"))
                    + sum((_D(t.balance_due) for t in sales if t.customer_id != cash_id), Decimal("0")))
    cash_due = total_sales - total_returns - total_mpesa - total_credit

    sales_qty: dict[str, float] = {}
    returns_qty: dict[str, float] = {}
    for t in txns:
        for l in t.lines:
            bucket = sales_qty if t.txn_type == TxnType.SALE.value else returns_qty if t.txn_type == TxnType.RETURN.value else None
            if bucket is not None:
                bucket[str(l.item_id)] = bucket.get(str(l.item_id), 0) + float(l.quantity)
    book: dict[str, float] = {}
    for vs in (await db.execute(select(VanStock).where(VanStock.van_id == van.id))).scalars():
        book[str(vs.item_id)] = book.get(str(vs.item_id), 0) + float(vs.quantity)
    counted = {k: float(v) for k, v in (payload.closing_stock or book).items()}
    if any(v < 0 for v in counted.values()) or set(counted) - set(book):
        raise HTTPException(422, "Counted stock must be zero or more, for products that are on this van.")
    counted = {k: counted.get(k, 0.0) for k in book}          # a product left out of the count is counted as none left
    loaded = {k: book[k] + sales_qty.get(k, 0) - returns_qty.get(k, 0) for k in set(book) | set(sales_qty)}
    missing = {k: round(book[k] - counted[k], 3) for k in book if round(book[k] - counted[k], 3) != 0}
    counted_cash = payload.cash_counted
    recon = VanReconciliation(
        van_id=van.id, route_date=route_date, status=ReconciliationStatus.SUBMITTED.value,
        opening_stock=loaded, closing_stock=counted, sales_qty=sales_qty, returns_qty=returns_qty, discrepancy=missing,
        total_sales=total_sales, total_cash=total_cash, total_mpesa=total_mpesa, total_credit=total_credit, total_returns=total_returns,
        cash_due=cash_due, cash_counted=counted_cash, cash_variance=None if counted_cash is None else counted_cash - cash_due,
        submitted_by=user_id, notes=payload.notes)
    db.add(recon)
    await db.commit()
    await db.refresh(recon)
    return recon


async def _rules(db: AsyncSession) -> dict:
    from app.models.finance import AccountingPostingRule
    out = {}
    for r in (await db.execute(select(AccountingPostingRule).where(
            AccountingPostingRule.source_module == "van_sales", AccountingPostingRule.is_active.is_(True))
            .order_by(AccountingPostingRule.priority, AccountingPostingRule.id))).scalars():
        out.setdefault(r.source_event, r)
    return out


async def _unit_cost(db: AsyncSession, product_id: uuid.UUID, warehouse_id: uuid.UUID, qty: Decimal) -> Decimal:
    """FIFO value of qty from the van's warehouse layers (then any warehouse), the rest at standard cost (as invoice COGS)."""
    from app.models.inventory import StockType
    from app.models.master import Product
    from app.services.inventory_service import consume_fifo_value
    got, value = await consume_fifo_value(db, stock_type=StockType.PRODUCT, product_id=product_id, material_id=None,
                                          warehouse_id=warehouse_id, qty_to_consume=qty)
    if got < qty:
        more, more_value = await consume_fifo_value(db, stock_type=StockType.PRODUCT, product_id=product_id, material_id=None,
                                                    warehouse_id=None, qty_to_consume=qty - got)
        got, value = got + more, value + more_value
    if got < qty:
        p = await db.get(Product, product_id)
        value += (qty - got) * Decimal((p.standard_cost or 0) if p else 0)
    return value.quantize(Decimal("0.01"))


async def approve_reconciliation(
    db: AsyncSession, recon: VanReconciliation, user_id: Optional[uuid.UUID]
) -> VanReconciliation:
    """Manager approves the day end: counted stock goes back to the van's warehouse, missing stock is written off, and one
    journal books sales (cash due, M-Pesa, credit / revenue, VAT), cost of goods sold, stock and cash shortages."""
    if recon.status != ReconciliationStatus.SUBMITTED.value:
        raise HTTPException(409, f"Only a submitted day end can be approved (this one is {recon.status}).")
    van = await db.get(Van, recon.van_id)
    if van.warehouse_id is None:
        raise HTTPException(409, "This van has no home warehouse: set it before closing the day.")
    from app.schemas.inventory import StockEntryRequest
    from app.services import inventory_service as inv
    counted = {k: Decimal(str(v)) for k, v in (recon.closing_stock or {}).items()}
    for vs in (await db.execute(select(VanStock).where(VanStock.van_id == van.id).order_by(VanStock.created_at))).scalars():
        back = min(_D(vs.quantity), counted.get(str(vs.item_id), Decimal("0")))
        counted[str(vs.item_id)] = counted.get(str(vs.item_id), Decimal("0")) - back
        if back > 0:
            await inv.stock_entry(db, StockEntryRequest(product_id=vs.item_id, warehouse_id=van.warehouse_id, quantity=back,
                                                        lot_number=await _lot_number(db, vs.batch_id), reference=f"VANEND-{van.van_code}",
                                                        notes=f"Day-end return from van {van.van_code}"), user_id)
        if vs.quantity:
            db.add(VanStockMovement(van_id=van.id, item_id=vs.item_id, batch_id=vs.batch_id, movement_type="RECONCILE",
                                    quantity=-_D(vs.quantity), reference_id=recon.id, reference_no=f"VANEND-{van.van_code}",
                                    moved_by=user_id, notes=f"{back} back to warehouse, {_D(vs.quantity) - back} missing"))
        vs.quantity = Decimal("0")
    recon.journal_entry_id = await _post_day_end(db, recon, van, user_id)
    recon.status = ReconciliationStatus.APPROVED.value
    recon.approved_by = user_id
    recon.approved_at = datetime.utcnow()
    await db.commit()
    await db.refresh(recon)
    return recon


async def _post_day_end(db: AsyncSession, recon: VanReconciliation, van: Van, user_id) -> Optional[uuid.UUID]:
    from app.models.van_sales import VanSalesTxn as T
    from app.services.posting_rules_catalog import missing_rule
    from app.services.sales_service import _post_sales_journal
    txns = (await db.execute(select(T).where(T.van_id == van.id, route_day(T.txn_datetime, recon.route_date),
                                             T.status != TxnStatus.CANCELLED.value))).scalars().all()
    sign = {TxnType.SALE.value: 1, TxnType.RETURN.value: -1}
    tax = sum((_D(t.tax_amount) * sign.get(t.txn_type, 0) for t in txns), Decimal("0"))
    gross = _D(recon.total_sales) - _D(recon.total_returns)
    counted = _D(recon.cash_counted) if recon.cash_counted is not None else _D(recon.cash_due)
    variance = counted - _D(recon.cash_due)
    cogs = Decimal("0")
    for k, q in (recon.sales_qty or {}).items():
        net = Decimal(str(q)) - Decimal(str((recon.returns_qty or {}).get(k, 0)))
        if net > 0:
            cogs += await _unit_cost(db, uuid.UUID(k), van.warehouse_id, net)
    shrink = Decimal("0")
    for k, q in (recon.discrepancy or {}).items():
        if Decimal(str(q)) > 0:
            shrink += await _unit_cost(db, uuid.UUID(k), van.warehouse_id, Decimal(str(q)))
    need = {"VAN_DAY_END": gross != 0, "VAN_CREDIT_SALES": _D(recon.total_credit) > 0, "VAN_COGS": cogs > 0,
            "VAN_STOCK_SHORTAGE": shrink > 0, "VAN_CASH_DIFFERENCE": variance != 0}
    rules = await _rules(db)
    for ev, needed in need.items():
        if needed and ev not in rules:
            await missing_rule(db, "van_sales", ev, f"van day end {van.van_code} {recon.route_date}")
            return None
    dr: list = []
    cr: list = []
    if gross:
        r = rules["VAN_DAY_END"]
        dr += [(r.debit_account_id, counted, f"Cash handed in by {van.van_code}"), (r.clearing_account_id, _D(recon.total_mpesa), "M-Pesa collections"),
               *([(rules["VAN_CREDIT_SALES"].debit_account_id, _D(recon.total_credit), "Van credit sales")] if _D(recon.total_credit) > 0 else [])]
        cr += [(r.credit_account_id, gross - tax, "Van sales"), (r.tax_account_id, tax, "Output tax")]
    elif counted:
        dr.append((rules["VAN_DAY_END"].debit_account_id, counted, f"Cash handed in by {van.van_code}"))
    if variance:
        r = rules["VAN_CASH_DIFFERENCE"]   # the driver's account: a shortage is owed by the driver, an overage to them until settled
        (dr if variance < 0 else cr).append((r.debit_account_id, abs(variance), "Cash short" if variance < 0 else "Cash over"))
    if cogs:
        dr.append((rules["VAN_COGS"].debit_account_id, cogs, "Cost of van sales"))
        cr.append((rules["VAN_COGS"].credit_account_id, cogs, "Stock sold from van"))
    if shrink:
        dr.append((rules["VAN_STOCK_SHORTAGE"].debit_account_id, shrink, "Stock missing at van day end"))
        cr.append((rules["VAN_STOCK_SHORTAGE"].credit_account_id, shrink, "Stock missing at van day end"))
    dr = [x for x in dr if x[1] > 0]
    cr = [x for x in cr if x[1] > 0]
    if not dr:
        return None
    je = await _post_sales_journal(db, source_event="VAN_DAY_END", source_id=recon.id, source_ref=f"{van.van_code} {recon.route_date}",
                                   entry_date=recon.route_date, description=f"Van day end {van.van_code} {recon.route_date}",
                                   amount=sum(x[1] for x in dr), currency="KES", debit_lines=dr, credit_lines=cr, user_id=user_id,
                                   source_module="van_sales", entry_prefix="AUTO-VAN")
    return je.id


async def list_reconciliations(
    db: AsyncSession, van_id: uuid.UUID, skip: int = 0, limit: int = 30
) -> List[VanReconciliation]:
    result = await db.execute(
        select(VanReconciliation)
        .where(VanReconciliation.van_id == van_id)
        .order_by(VanReconciliation.route_date.desc())
        .offset(skip).limit(limit)
    )
    return result.scalars().all()


# ── Offline Sync ──────────────────────────────────────────────────────────────

async def process_sync(
    db: AsyncSession, van: Van, payload: SyncPayload, user_id: Optional[uuid.UUID]
) -> SyncResult:
    result = SyncResult()

    # Sync visits
    for vp in payload.visits:
        try:
            await create_visit(db, van, vp)
            result.visits_created += 1
        except ValueError:
            result.duplicates_skipped += 1
        except Exception as e:
            await db.rollback()
            result.errors.append(f"visit: {e}")

    # Sync transactions
    txn_id_map: dict[str, uuid.UUID] = {}
    for tp in payload.transactions:
        tp.device_id = payload.device_id or tp.device_id
        try:
            txn = await create_transaction(db, van, tp, user_id)
            if tp.offline_id:
                txn_id_map[tp.offline_id] = txn.id
            result.txns_created += 1
        except ValueError:
            result.duplicates_skipped += 1
        except Exception as e:
            await db.rollback()
            result.errors.append(f"txn: {e}")

    # Sync payments. A payment's txn is found by this batch's map, else by the sale's offline_id already on the server
    # (a resend after a lost response), else by txn_id; it must be a txn of this van. The payment's own offline_id
    # makes the resend a no-op instead of a second payment.
    for pp in payload.payments:
        try:
            offline_txn_id = pp.get("offline_txn_id")
            server_txn_id = txn_id_map.get(offline_txn_id) if offline_txn_id else None
            if not server_txn_id and offline_txn_id:
                prior = (await db.execute(select(VanSalesTxn.id).where(
                    VanSalesTxn.offline_id == offline_txn_id, VanSalesTxn.van_id == van.id))).scalars().first()
                server_txn_id = prior
            if not server_txn_id and pp.get("txn_id"):
                server_txn_id = uuid.UUID(str(pp["txn_id"]))
            if not server_txn_id:
                result.errors.append(f"payment: could not resolve txn for offline_txn_id={offline_txn_id}")
                continue
            txn = await get_transaction(db, server_txn_id)
            if not txn or txn.van_id != van.id:
                result.errors.append(f"payment: txn {server_txn_id} not found on this van")
                continue
            collected = pp["collected_at"]
            if isinstance(collected, str):
                collected = datetime.fromisoformat(collected)
            pc = PaymentCreate(
                method=pp["method"],
                amount=Decimal(str(pp["amount"])),
                reference_no=pp.get("reference_no"),
                collected_at=collected,
                notes=pp.get("notes"),
                offline_id=pp.get("offline_id"),
            )
            if await payment_by_offline_id(db, pc.offline_id) is not None:
                await add_payment(db, txn, pc, user_id)  # same txn check; returns the existing row
                result.duplicates_skipped += 1
                continue
            await add_payment(db, txn, pc, user_id)
            result.payments_created += 1
        except Exception as e:
            await db.rollback()
            result.errors.append(f"payment: {e}")

    return result


# ── Reports ───────────────────────────────────────────────────────────────────

async def report_van_summary(db: AsyncSession, van_id: uuid.UUID, days: int = 30) -> Dict:
    cutoff = date.today() - timedelta(days=days)
    result = await db.execute(
        select(
            func.count().label("txn_count"),
            func.sum(VanSalesTxn.total_amount).label("total_sales"),
            func.sum(VanSalesTxn.paid_amount).label("total_collected"),
        ).where(
            VanSalesTxn.van_id == van_id,
            VanSalesTxn.txn_type == TxnType.SALE.value,
            VanSalesTxn.status != TxnStatus.CANCELLED.value,
            func.date(VanSalesTxn.txn_datetime) >= cutoff,
        )
    )
    row = result.first()
    return {
        "txn_count": row.txn_count or 0,
        "total_sales": float(row.total_sales or 0),
        "total_collected": float(row.total_collected or 0),
        "days": days,
    }


async def report_route_performance(db: AsyncSession, days: int = 30) -> List[Dict]:
    cutoff = date.today() - timedelta(days=days)
    result = await db.execute(
        select(
            VanSalesTxn.route_id,
            func.count().label("txn_count"),
            func.sum(VanSalesTxn.total_amount).label("total_sales"),
        ).where(
            VanSalesTxn.txn_type == TxnType.SALE.value,
            VanSalesTxn.status != TxnStatus.CANCELLED.value,
            func.date(VanSalesTxn.txn_datetime) >= cutoff,
        ).group_by(VanSalesTxn.route_id)
    )
    return [{"route_id": str(r.route_id), "txn_count": r.txn_count, "total_sales": float(r.total_sales or 0)} for r in result.all()]


async def report_driver_performance(db: AsyncSession, days: int = 30) -> List[Dict]:
    cutoff = date.today() - timedelta(days=days)
    result = await db.execute(
        select(
            VanSalesTxn.driver_id,
            func.count().label("txn_count"),
            func.sum(VanSalesTxn.total_amount).label("total_sales"),
        ).where(
            VanSalesTxn.txn_type == TxnType.SALE.value,
            VanSalesTxn.status != TxnStatus.CANCELLED.value,
            func.date(VanSalesTxn.txn_datetime) >= cutoff,
        ).group_by(VanSalesTxn.driver_id)
    )
    return [{"driver_id": str(r.driver_id), "txn_count": r.txn_count, "total_sales": float(r.total_sales or 0)} for r in result.all()]


# ── AI Agents ─────────────────────────────────────────────────────────────────

async def run_ai_agents(db: AsyncSession) -> List[VSAIRecommendation]:
    recs: list[VSAIRecommendation] = []
    today = date.today()
    cutoff = today - timedelta(days=14)

    # Agent 1 — Route Optimizer: vans with >20% missed visits
    visit_q = await db.execute(
        select(
            VanVisit.van_id,
            func.count().label("total"),
            func.sum(
                (VanVisit.status == VisitStatus.MISSED.value).cast(Integer) if False
                else func.cast(VanVisit.status == VisitStatus.MISSED.value, Integer)
            ).label("missed"),
        ).where(VanVisit.route_date >= cutoff)
        .group_by(VanVisit.van_id)
    )
    for row in visit_q.all():
        if row.total and row.missed and (row.missed / row.total) > 0.2:
            rec = VSAIRecommendation(
                agent_type=VSAIAgentType.ROUTE_OPTIMIZER.value,
                severity="WARNING",
                title=f"Van has {row.missed}/{row.total} missed visits in 14 days",
                body=(
                    f"This van missed {row.missed} of {row.total} planned visits in the last 14 days "
                    f"({round(row.missed/row.total*100)}%). Review route sequencing, visit windows, "
                    "and driver capacity. Consider rebalancing the route."
                ),
                van_id=row.van_id,
                data={"missed": int(row.missed), "total": int(row.total)},
            )
            db.add(rec)
            recs.append(rec)

    # Agent 2 — Sales Assistant: vans with zero sales in 3 days
    active_vans_q = await db.execute(
        select(Van).where(Van.status == VanStatus.ACTIVE.value)
    )
    active_vans = active_vans_q.scalars().all()
    three_days_ago = today - timedelta(days=3)

    for van in active_vans:
        recent_q = await db.execute(
            select(func.count()).select_from(VanSalesTxn).where(
                VanSalesTxn.van_id == van.id,
                VanSalesTxn.txn_type == TxnType.SALE.value,
                func.date(VanSalesTxn.txn_datetime) >= three_days_ago,
            )
        )
        count = recent_q.scalar_one()
        if count == 0:
            rec = VSAIRecommendation(
                agent_type=VSAIAgentType.SALES_ASSISTANT.value,
                severity="WARNING",
                title=f"Van {van.van_code} has no sales in 3 days",
                body=(
                    f"Van {van.van_code} has had zero sales transactions in the last 3 days. "
                    "Check if the driver is executing the route. Review upcoming customer visits "
                    "and push priority reorder customers to the top of the route."
                ),
                van_id=van.id,
                data={"days_inactive": 3},
            )
            db.add(rec)
            recs.append(rec)

    # Agent 3 — Risk Monitor: large discounts (>15%)
    high_disc_q = await db.execute(
        select(VanSalesTxnLine.txn_id, func.avg(VanSalesTxnLine.discount_pct).label("avg_disc"))
        .join(VanSalesTxn, VanSalesTxn.id == VanSalesTxnLine.txn_id)
        .where(func.date(VanSalesTxn.txn_datetime) >= cutoff)
        .group_by(VanSalesTxnLine.txn_id)
        .having(func.avg(VanSalesTxnLine.discount_pct) > 15)
    )
    flagged = high_disc_q.all()
    if flagged:
        rec = VSAIRecommendation(
            agent_type=VSAIAgentType.RISK_MONITOR.value,
            severity="WARNING",
            title=f"{len(flagged)} transactions with avg discount >15% in 14 days",
            body=(
                f"{len(flagged)} van sales transactions in the last 14 days have average line discounts "
                "exceeding 15%. Review whether these discounts are authorized or indicate pricing abuse. "
                "Consider adding approval workflows for discounts above threshold."
            ),
            data={"flagged_count": len(flagged), "threshold_pct": 15},
        )
        db.add(rec)
        recs.append(rec)

    if recs:
        await db.commit()
    return recs


async def list_ai_recs(
    db: AsyncSession, agent_type: Optional[str] = None, status: Optional[str] = None
) -> List[VSAIRecommendation]:
    q = select(VSAIRecommendation)
    if agent_type:
        q = q.where(VSAIRecommendation.agent_type == agent_type)
    if status:
        q = q.where(VSAIRecommendation.status == status)
    result = await db.execute(q.order_by(VSAIRecommendation.created_at.desc()).limit(100))
    return result.scalars().all()


async def ack_ai_rec(
    db: AsyncSession, rec_id: uuid.UUID, payload: VSAIRecAck
) -> Optional[VSAIRecommendation]:
    rec = await db.get(VSAIRecommendation, rec_id)
    if rec:
        rec.status = payload.status
        await db.commit()
        await db.refresh(rec)
    return rec
