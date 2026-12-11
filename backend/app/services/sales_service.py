"""
Sales & Distribution business logic service.

Workflow:
  DRAFT → CONFIRMED → ALLOCATED → PICKING → SHIPPED → INVOICED

  confirm_so:          DRAFT → CONFIRMED
  allocate_so:         CONFIRMED → ALLOCATED  (reserves stock)
  create_shipment:     creates Shipment from SO (caller must have CONFIRMED/ALLOCATED)
  start_picking:       PICKING status on shipment
  pick_line:           marks line is_picked = True
  dispatch_shipment:   issues stock (ISSUE movement), updates SO status to SHIPPED/INVOICED
  invoice_from_ship:   creates Invoice from dispatched shipment quantities
  record_payment:      updates paid_amount, sets PAID/PARTIALLY_PAID/OVERDUE
  update_overdue:      sweeps invoices past due date → OVERDUE
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional, List
import uuid

from fastapi import HTTPException
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.sales import (
    SalesOrder, SOLine, Shipment, ShipmentLine,
    Invoice, InvoiceLine, Payment,
    SOStatus, ShipmentStatus, InvoiceStatus,
)
from app.models.inventory import Stock, StockMovement, MovementType, StockType
from app.models.finance import (
    AccountingPostingRule,
    AccountType,
    ChartOfAccount,
    JournalEntry,
    JournalLine,
    JournalStatus,
)


# ── Guards ────────────────────────────────────────────────────────────────────

def _assert_so(so: SalesOrder, *statuses: SOStatus) -> None:
    if so.status not in statuses:
        raise HTTPException(422, f"SO is {so.status}; requires: {[s.value for s in statuses]}")


def _assert_ship(s: Shipment, *statuses: ShipmentStatus) -> None:
    if s.status not in statuses:
        raise HTTPException(422, f"Shipment is {s.status}; requires: {[s.value for s in statuses]}")


async def _lock_sales_order_for_update(db: AsyncSession, so: SalesOrder) -> SalesOrder:
    result = await db.execute(
        select(SalesOrder)
        .where(SalesOrder.id == so.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked_so = result.scalar_one_or_none()
    if locked_so is None:
        raise HTTPException(404, "Sales order not found")
    return locked_so


async def _active_posting_rule(
    db: AsyncSession, source_event: str
) -> Optional[AccountingPostingRule]:
    result = await db.execute(
        select(AccountingPostingRule)
        .where(
            AccountingPostingRule.source_module == "sales",
            AccountingPostingRule.source_event == source_event,
            AccountingPostingRule.is_active.is_(True),
        )
        .order_by(AccountingPostingRule.priority, AccountingPostingRule.created_at, AccountingPostingRule.id)
        .limit(1)
    )
    rule = result.scalar_one_or_none()
    if rule is None:
        # refused once finance approved the rule set; before that the document is issued without a ledger entry
        from app.services.posting_rules_catalog import missing_rule

        await missing_rule(db, "sales", source_event, f"sales/{source_event}")
    return rule


async def _require_sales_account_types(
    db: AsyncSession, expected: list[tuple[Optional[uuid.UUID], AccountType, str]]
) -> None:
    required = [(account_id, account_type, label) for account_id, account_type, label in expected if account_id]
    ids = {account_id for account_id, _, _ in required}
    accounts = {
        account.id: account
        for account in (await db.execute(select(ChartOfAccount).where(ChartOfAccount.id.in_(ids)))).scalars().all()
    } if ids else {}
    for account_id, account_type, label in required:
        account = accounts.get(account_id)
        if account is None or account.account_type != account_type:
            raise HTTPException(422, f"Configured {label} account must exist and have type {account_type.value}")


async def _post_sales_journal(
    db: AsyncSession,
    *,
    source_event: str,
    source_id: uuid.UUID,
    source_ref: str,
    entry_date: date,
    description: str,
    amount: Decimal,
    currency: str,
    debit_lines: list[tuple[uuid.UUID, Decimal, str]],
    credit_lines: list[tuple[uuid.UUID, Decimal, str]],
    user_id: uuid.UUID,
    source_module: str = "sales",
    entry_prefix: str = "AUTO-SLS",
) -> JournalEntry:
    """Post one configured, balanced journal in the source transaction (sales by default; payroll, expenses, POS,
    stock counts and supplier payments reuse it). Ledger refusals (closed period, inactive/control account) -> 422."""
    try:
        return await _post_journal_unchecked(
            db, source_event=source_event, source_id=source_id, source_ref=source_ref, entry_date=entry_date,
            description=description, amount=amount, currency=currency, debit_lines=debit_lines,
            credit_lines=credit_lines, user_id=user_id, source_module=source_module, entry_prefix=entry_prefix)
    except ValueError as exc:
        raise HTTPException(422, f"Cannot post to the ledger: {exc}") from exc


async def _post_journal_unchecked(
    db: AsyncSession, *, source_event: str, source_id: uuid.UUID, source_ref: str, entry_date: date, description: str,
    amount: Decimal, currency: str, debit_lines: list[tuple[uuid.UUID, Decimal, str]],
    credit_lines: list[tuple[uuid.UUID, Decimal, str]], user_id: uuid.UUID, source_module: str, entry_prefix: str,
) -> JournalEntry:
    from app.services.finance_service import (
        assert_journal_lines_postable,
        assert_posting_period_open,
        get_or_create_operational_posting_event,
        mark_journal_posted,
        mark_operational_posting_posted,
        validate_journal_lines_balance,
    )
    from app.models.finance import OperationalPostingStatus

    event, batch, _ = await get_or_create_operational_posting_event(
        db,
        source_module=source_module,
        source_event=source_event,
        source_id=source_id,
        event_date=entry_date,
        source_ref=source_ref,
        amount=amount,
        currency=currency,
        created_by_id=user_id,
    )
    if event.status == OperationalPostingStatus.POSTED and event.journal_entry_id:
        existing = await db.get(JournalEntry, event.journal_entry_id)
        if existing is not None:
            return existing
    if event.status != OperationalPostingStatus.PENDING:
        raise HTTPException(409, f"Posting event {source_module}/{source_event}/{source_id} already exists but is not posted")

    lines_data = [
        {"account_id": account_id, "description": line_description, "debit": debit, "credit": Decimal("0"), "currency": currency}
        for account_id, debit, line_description in debit_lines if debit > 0
    ] + [
        {"account_id": account_id, "description": line_description, "debit": Decimal("0"), "credit": credit, "currency": currency}
        for account_id, credit, line_description in credit_lines if credit > 0
    ]
    validate_journal_lines_balance(lines_data)
    await assert_journal_lines_postable(db, lines_data)
    await assert_posting_period_open(db, entry_date)

    entry = JournalEntry(
        entry_no=f"{entry_prefix}-{source_id.hex}",
        entry_date=entry_date,
        description=description[:255],
        source_module=source_module,
        source_event=source_event,
        source_id=source_id,
        source_ref=source_ref[:100],
        status=JournalStatus.DRAFT,
        is_posted=False,
        posting_batch_id=batch.id,
        created_by_id=user_id,
    )
    entry.lines = [JournalLine(**line_data) for line_data in lines_data]
    db.add(entry)
    await db.flush()
    await mark_journal_posted(db, entry, user_id)
    await mark_operational_posting_posted(
        db, event, batch, journal_entry_id=entry.id, posted_by_id=user_id
    )
    return entry


async def _post_invoice_to_gl(db: AsyncSession, invoice: Invoice, user_id: uuid.UUID) -> Optional[JournalEntry]:
    rule = await _active_posting_rule(db, "SALES_INVOICE_ISSUED")
    if rule is None:
        return None
    if not rule.debit_account_id or not rule.credit_account_id:
        raise HTTPException(422, "Invoice posting rule must configure the receivables debit and revenue credit accounts")
    if invoice.subtotal < 0 or invoice.tax_amount < 0 or invoice.total_amount <= 0:
        raise HTTPException(422, "Invoice totals must be positive and non-negative by component before posting")
    if invoice.total_amount != invoice.subtotal + invoice.tax_amount:
        raise HTTPException(422, "Invoice total does not equal subtotal plus tax; refusing to post")
    if invoice.tax_amount > 0 and not rule.tax_account_id:
        raise HTTPException(422, "Invoice posting rule must configure a tax liability account when invoice tax is non-zero")
    if invoice.tax_amount == 0 and rule.tax_account_id is None:
        tax_lines: list[tuple[uuid.UUID, Decimal, str]] = []
    else:
        tax_lines = [(rule.tax_account_id, invoice.tax_amount, f"Tax on invoice {invoice.invoice_no}")]
    await _require_sales_account_types(
        db,
        [
            (rule.debit_account_id, AccountType.ASSET, "receivables debit"),
            (rule.credit_account_id, AccountType.REVENUE, "revenue credit"),
            (rule.tax_account_id if invoice.tax_amount > 0 else None, AccountType.LIABILITY, "tax liability"),
        ],
    )
    return await _post_sales_journal(
        db,
        source_event="SALES_INVOICE_ISSUED",
        source_id=invoice.id,
        source_ref=invoice.invoice_no,
        entry_date=invoice.invoice_date,
        description=f"Sales invoice {invoice.invoice_no}",
        amount=invoice.total_amount,
        currency=invoice.currency,
        debit_lines=[(rule.debit_account_id, invoice.total_amount, f"Receivable for invoice {invoice.invoice_no}")],
        credit_lines=[
            (rule.credit_account_id, invoice.subtotal, f"Revenue for invoice {invoice.invoice_no}"),
            *tax_lines,
        ],
        user_id=user_id,
    )


async def _post_cogs_to_gl(db: AsyncSession, shipment: Shipment, user_id: uuid.UUID) -> Optional[JournalEntry]:
    """Cost of the goods invoiced from a shipment leaves finished-goods stock at FIFO cost (Dr COGS / Cr FG inventory),
    booked with the invoice (the revenue point). Once per shipment; nothing without an active sales/SALES_COGS rule or without
    cost layers. The unit cost is kept on the SO line (cost_price) so a later return restocks at the cost it left at."""
    from app.models.inventory import StockType
    import logging
    from app.models.master import Product
    from app.services.inventory_service import consume_fifo_value

    existing = (await db.execute(select(JournalEntry).where(
        JournalEntry.source_event == "SALES_COGS", JournalEntry.source_id == shipment.id))).scalars().first()
    if existing is not None:
        return existing
    rule = (await db.execute(select(AccountingPostingRule).where(
        AccountingPostingRule.source_module == "sales", AccountingPostingRule.source_event == "SALES_COGS",
        AccountingPostingRule.is_active.is_(True)).order_by(AccountingPostingRule.priority, AccountingPostingRule.id).limit(1))).scalar_one_or_none()
    if rule is None:       # not refused even when finance approved an older rule set: invoicing must not stop for a missing COGS rule
        return None
    if not rule.debit_account_id or not rule.credit_account_id:
        raise HTTPException(422, "COGS posting rule must configure the cost of goods sold debit and finished-goods credit accounts")
    await _require_sales_account_types(db, [(rule.debit_account_id, AccountType.EXPENSE, "cost of goods sold"),
                                            (rule.credit_account_id, AccountType.ASSET, "finished-goods inventory")])
    total = Decimal("0")
    flags: list[str] = []
    lines = (await db.execute(select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id))).scalars().all()
    for sl in lines:
        qty = Decimal(sl.quantity)
        got, value = await consume_fifo_value(db, stock_type=StockType.PRODUCT, product_id=sl.product_id, material_id=None,
                                              warehouse_id=shipment.warehouse_id, qty_to_consume=qty)
        if got < qty:      # stock moved by transfer keeps the cost of its original layer: take the rest from other warehouses
            more, more_value = await consume_fifo_value(db, stock_type=StockType.PRODUCT, product_id=sl.product_id,
                                                        material_id=None, warehouse_id=None, qty_to_consume=qty - got)
            if more > 0:
                flags.append(f"{more} of {sl.product_id} costed from layers of another warehouse")
            got, value = got + more, value + more_value
        if got < qty:      # still short (no layer at all, e.g. stock without a costed receipt): standard cost, flagged
            product = await db.get(Product, sl.product_id)
            std = Decimal(product.standard_cost or 0) if product is not None else Decimal("0")
            flags.append(f"{qty - got} of {sl.product_id} costed at standard cost {std}" if std > 0
                         else f"{qty - got} of {sl.product_id} has no cost layer or standard cost: not costed")
            value += (qty - got) * std
        if flags:
            logging.getLogger(__name__).warning("COGS shipment %s: %s", shipment.shipment_no, "; ".join(flags))
        if value <= 0:
            continue
        total += value.quantize(Decimal("0.01"))             # the booked value is exactly what was consumed or estimated
        if sl.so_line_id:
            so_line = await db.get(SOLine, sl.so_line_id)
            if so_line is not None:
                so_line.cost_price = (value / qty).quantize(Decimal("0.0001"))
    if total <= 0:
        return None
    return await _post_sales_journal(
        db, source_event="SALES_COGS", source_id=shipment.id, source_ref=shipment.shipment_no, entry_date=date.today(),
        description=(f"Cost of goods sold, shipment {shipment.shipment_no}" + (" [estimated: " + "; ".join(flags) + "]" if flags else ""))[:255], amount=total, currency="KES",
        debit_lines=[(rule.debit_account_id, total, f"COGS {shipment.shipment_no}")],
        credit_lines=[(rule.credit_account_id, total, f"Finished goods shipped {shipment.shipment_no}")],
        user_id=user_id, entry_prefix="AUTO-COGS")


async def _post_customer_payment_to_gl(
    db: AsyncSession, payment: Payment, invoice: Invoice, user_id: uuid.UUID
) -> JournalEntry:
    from app.models.finance import OperationalPostingEvent, OperationalPostingStatus

    method = (payment.method or "cash").strip().lower()
    if method not in {"cash", "bank", "mpesa"}:
        raise HTTPException(422, "Customer payment method must be cash, bank, or mpesa")
    source_event = f"CUSTOMER_PAYMENT_RECEIVED_{method.upper()}"
    rule = await _active_posting_rule(db, source_event)
    if rule is None:
        return None
    if not rule.clearing_account_id or not rule.credit_account_id:
        raise HTTPException(422, "Payment posting rule must configure a clearing debit and receivables credit account")
    invoice_event = (await db.execute(
        select(OperationalPostingEvent).where(
            OperationalPostingEvent.source_module == "sales",
            OperationalPostingEvent.source_event == "SALES_INVOICE_ISSUED",
            OperationalPostingEvent.source_id == str(invoice.id),
        )
    )).scalar_one_or_none()
    if (
        invoice_event is None
        or invoice_event.status != OperationalPostingStatus.POSTED
        or invoice_event.journal_entry_id is None
    ):
        raise HTTPException(409, "Invoice has no posted receivables journal to settle")
    invoice_journal = (await db.execute(
        select(JournalEntry)
        .options(selectinload(JournalEntry.lines))
        .where(JournalEntry.id == invoice_event.journal_entry_id)
    )).scalar_one_or_none()
    invoice_receivables_accounts = {
        line.account_id for line in (invoice_journal.lines if invoice_journal else []) if line.debit > 0
    }
    if (
        invoice_journal is None
        or not invoice_journal.is_posted
        or invoice_journal.status != JournalStatus.POSTED
        or len(invoice_receivables_accounts) != 1
        or rule.credit_account_id not in invoice_receivables_accounts
    ):
        raise HTTPException(422, "Payment posting rule must credit the same receivables account debited by the invoice")
    await _require_sales_account_types(
        db,
        [
            (rule.clearing_account_id, AccountType.ASSET, "payment clearing debit"),
            (rule.credit_account_id, AccountType.ASSET, "receivables credit"),
        ],
    )
    return await _post_sales_journal(
        db,
        source_event=source_event,
        source_id=payment.id,
        source_ref=payment.reference or str(payment.id),
        entry_date=payment.payment_date,
        description=f"Customer payment for invoice {invoice.invoice_no}",
        amount=payment.amount,
        currency=invoice.currency,
        debit_lines=[(rule.clearing_account_id, payment.amount, f"{method.upper()} receipt {payment.reference or payment.id}")],
        credit_lines=[(rule.credit_account_id, payment.amount, f"Receivable settlement for invoice {invoice.invoice_no}")],
        user_id=user_id,
    )


# ── SO Lifecycle ──────────────────────────────────────────────────────────────

async def confirm_so(db: AsyncSession, so: SalesOrder, user_id: uuid.UUID) -> SalesOrder:
    _assert_so(so, SOStatus.DRAFT)
    if not so.lines:
        raise HTTPException(422, "Sales order must have at least one line")
    from app.services import discount_approval_service as disc

    disc.ensure_approved(so, "confirm it")
    # Credit limit check. The customer row is locked so two orders of one customer confirmed at the same moment are
    # checked one after the other, and exposure counts confirmed-but-not-invoiced orders, not only unpaid invoices.
    if so.customer and so.customer.credit_limit is not None:
        from app.models.sales import Customer

        await db.execute(select(Customer.id).where(Customer.id == so.customer_id).with_for_update())
        order_value = sum(
            l.ordered_quantity * l.unit_price * (1 - l.discount_pct) * (1 + l.tax_rate)
            for l in so.lines
        )
        outstanding = await _get_customer_outstanding(db, so.customer_id)
        outstanding += await _get_customer_open_order_value(db, so.customer_id, exclude_so_id=so.id)
        if outstanding + order_value > so.customer.credit_limit:
            available = max(so.customer.credit_limit - outstanding, Decimal("0"))
            raise HTTPException(
                422,
                f"Credit limit exceeded. Limit: {so.customer.credit_limit}, "
                f"Outstanding: {outstanding:.2f}, Order: {order_value:.2f}, "
                f"Available: {available:.2f}"
            )
    so.status = SOStatus.CONFIRMED
    so.confirmed_by_id = user_id
    so.confirmed_at = datetime.now(timezone.utc)
    await db.flush()
    # An order that names its warehouse reserves the free stock at confirmation, first come first served; what is
    # not free stays open as a backorder for a later allocate.
    if so.warehouse_id:
        try:
            so = await allocate_so(db, so, so.warehouse_id, user_id, allow_partial=True)
        except HTTPException as exc:
            if not (isinstance(exc.detail, dict) and exc.detail.get("error") == "INSUFFICIENT_STOCK"):
                raise
    # What stock could not cover goes to production when recipe materials and capacity allow (line keeps the reason
    # when not).
    from app.services import backorder_production_service
    await backorder_production_service.plan_backorders(db, so, user_id)
    return so


async def _get_customer_open_order_value(db: AsyncSession, customer_id: uuid.UUID,
                                         exclude_so_id: Optional[uuid.UUID] = None) -> Decimal:
    """Value of confirmed orders not yet invoiced: the unshipped part of open orders plus dispatched shipments that
    have no invoice yet."""
    from sqlalchemy import func

    gross = SOLine.unit_price * (1 - SOLine.discount_pct) * (1 + SOLine.tax_rate)
    open_statuses = [SOStatus.CONFIRMED, SOStatus.ALLOCATED, SOStatus.PICKING, SOStatus.SHIPPED]
    q1 = (select(func.coalesce(func.sum(func.greatest(SOLine.ordered_quantity - SOLine.shipped_quantity, 0) * gross), 0))
          .join(SalesOrder, SalesOrder.id == SOLine.so_id)
          .where(SalesOrder.customer_id == customer_id, SalesOrder.status.in_(open_statuses)))
    q2 = (select(func.coalesce(func.sum(ShipmentLine.quantity * gross), 0))
          .join(SOLine, SOLine.id == ShipmentLine.so_line_id)
          .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
          .join(SalesOrder, SalesOrder.id == Shipment.so_id)
          .where(SalesOrder.customer_id == customer_id, SalesOrder.status.in_(open_statuses),
                 Shipment.status.in_([ShipmentStatus.DISPATCHED, ShipmentStatus.DELIVERED]),
                 ~select(Invoice.id).where(Invoice.shipment_id == Shipment.id).exists()))
    if exclude_so_id is not None:
        q1 = q1.where(SalesOrder.id != exclude_so_id)
        q2 = q2.where(SalesOrder.id != exclude_so_id)
    return Decimal((await db.execute(q1)).scalar() or 0) + Decimal((await db.execute(q2)).scalar() or 0)


async def _get_customer_outstanding(db: AsyncSession, customer_id: uuid.UUID) -> Decimal:
    result = await db.execute(
        select(Invoice).where(
            and_(
                Invoice.customer_id == customer_id,
                Invoice.status.notin_([InvoiceStatus.PAID, InvoiceStatus.CANCELLED]),
            )
        )
    )
    invs = result.scalars().all()
    return sum(max(i.total_amount - i.paid_amount, Decimal("0")) for i in invs)


async def allocate_so(
    db: AsyncSession,
    so: SalesOrder,
    warehouse_id: uuid.UUID,
    user_id: uuid.UUID,
    allow_partial: bool = False,
) -> SalesOrder:
    """Reserve stock for the order's open quantity. All-or-nothing by default; with allow_partial the free stock is
    reserved and the rest stays open as a backorder (the order stays CONFIRMED until every line is reserved, and a
    later allocate tops it up). An order reserves from one warehouse."""
    # Serialize allocation attempts for the same order before reading its lines.
    # Stock-row locks alone protect competing orders but do not prevent two stale
    # requests for this same order from reserving the same line twice.
    so = await _lock_sales_order_for_update(db, so)
    _assert_so(so, SOStatus.CONFIRMED)

    # Re-load with product info
    lines_result = await db.execute(
        select(SOLine)
        .where(SOLine.so_id == so.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    lines = list(lines_result.scalars().all())
    if so.warehouse_id and so.warehouse_id != warehouse_id and any(l.allocated_quantity > 0 for l in lines):
        raise HTTPException(422, "This order already holds stock reserved in another warehouse; "
                                 "allocate the rest from that warehouse.")

    reserved_any = False
    # lock stock rows product by product in one fixed order, so two orders sharing products cannot deadlock
    for line in sorted(lines, key=lambda x: (str(x.product_id), x.line_no)):
        qty_needed = line.ordered_quantity - line.allocated_quantity
        if qty_needed <= 0:
            continue

        filters = [
            Stock.warehouse_id == warehouse_id,
            Stock.product_id == line.product_id,
            Stock.stock_type == StockType.PRODUCT,
            Stock.is_blocked == False,  # noqa: E712
        ]
        result = await db.execute(
            select(Stock)
            .where(and_(*filters))
            .order_by(Stock.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        stocks = list(result.scalars().all())
        available = sum(s.quantity_available for s in stocks)

        if allow_partial:
            qty_needed = min(qty_needed, max(available, Decimal("0")))
            if qty_needed <= 0:
                continue
        elif available < qty_needed:
            raise HTTPException(
                422,
                detail={
                    "error": "INSUFFICIENT_STOCK",
                    "message": f"Insufficient stock for line {line.line_no}. "
                               f"Need {qty_needed}, available {available}.",
                    "available": float(available),
                    "required": float(qty_needed),
                }
            )

        remaining = qty_needed
        for stock in stocks:
            if remaining <= 0:
                break
            alloc = min(stock.quantity_available, remaining)
            stock.quantity_reserved += alloc
            stock.quantity_available -= alloc
            remaining -= alloc

        line.allocated_quantity += qty_needed
        reserved_any = True

    if allow_partial and not reserved_any and all(l.allocated_quantity <= 0 for l in lines):
        raise HTTPException(422, detail={
            "error": "INSUFFICIENT_STOCK",
            "message": "No free stock for any line of this order in this warehouse; nothing was reserved.",
        })
    if reserved_any or any(l.allocated_quantity > 0 for l in lines):
        so.warehouse_id = warehouse_id
    if all(l.allocated_quantity >= l.ordered_quantity for l in lines):
        so.status = SOStatus.ALLOCATED
    await db.flush()
    return so


async def cancel_so(db: AsyncSession, so: SalesOrder) -> SalesOrder:
    so = await _lock_sales_order_for_update(db, so)
    _assert_so(so, SOStatus.DRAFT, SOStatus.CONFIRMED, SOStatus.ALLOCATED)
    # Release any reservation (a partly reserved order is still CONFIRMED)
    if so.status in (SOStatus.CONFIRMED, SOStatus.ALLOCATED) and so.warehouse_id:
        await _release_so_allocation(db, so)
    if so.status in (SOStatus.CONFIRMED, SOStatus.ALLOCATED):
        from app.services import backorder_production_service
        await backorder_production_service.release_for_cancelled_order(db, so)
    so.status = SOStatus.CANCELLED
    await db.flush()
    return so


async def _release_so_allocation(db: AsyncSession, so: SalesOrder) -> None:
    lines_result = await db.execute(
        select(SOLine)
        .where(SOLine.so_id == so.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    lines = list(lines_result.scalars().all())
    for line in lines:
        if line.allocated_quantity <= 0:
            continue
        result = await db.execute(
            select(Stock)
            .where(
                and_(
                    Stock.warehouse_id == so.warehouse_id,
                    Stock.product_id == line.product_id,
                    Stock.stock_type == StockType.PRODUCT,
                )
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        stocks = list(result.scalars().all())
        remaining = line.allocated_quantity
        for stock in stocks:
            release = min(stock.quantity_reserved, remaining)
            stock.quantity_reserved -= release
            stock.quantity_available = stock.quantity_on_hand - stock.quantity_reserved
            remaining -= release
            if remaining <= 0:
                break
        line.allocated_quantity = Decimal("0")
    await db.flush()


# ── Shipment Lifecycle ────────────────────────────────────────────────────────

async def check_shipment_lines(db: AsyncSession, so: SalesOrder, lines: list[dict]) -> None:
    """A shipment may only carry products of its order, in positive quantities, and never more than the order still
    has to ship (ordered - shipped - already on open shipments). The order row is locked so two shipments created at
    the same moment cannot both claim the same remainder. Lines without so_line_id are matched to the order's line
    for that product."""
    from sqlalchemy import func

    await _lock_sales_order_for_update(db, so)
    so_lines = list((await db.execute(select(SOLine).where(SOLine.so_id == so.id).order_by(SOLine.line_no))).scalars())
    by_id = {l.id: l for l in so_lines}
    open_qty = dict((await db.execute(
        select(ShipmentLine.so_line_id, func.coalesce(func.sum(ShipmentLine.quantity), 0))
        .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .where(Shipment.so_id == so.id,
               Shipment.status.in_([ShipmentStatus.PENDING, ShipmentStatus.PICKING, ShipmentStatus.PACKED]),
               ShipmentLine.so_line_id.is_not(None))
        .group_by(ShipmentLine.so_line_id)
    )).all())
    claimed: dict = {}
    for ld in lines:
        if Decimal(ld["quantity"]) <= 0:
            raise HTTPException(422, "Shipment line quantity must be greater than zero")
        sol = by_id.get(ld.get("so_line_id")) if ld.get("so_line_id") else None
        if ld.get("so_line_id") and sol is None:
            raise HTTPException(422, "Shipment line refers to a line of another order")
        if sol is None:
            sol = next((l for l in so_lines if l.product_id == ld["product_id"]), None)
            if sol is None:
                raise HTTPException(422, f"Product {ld['product_id']} is not on this order")
            ld["so_line_id"] = sol.id
        if sol.product_id != ld["product_id"]:
            raise HTTPException(422, f"Shipment line product does not match order line {sol.line_no}")
        claimed[sol.id] = claimed.get(sol.id, Decimal("0")) + Decimal(ld["quantity"])
    for sid, qty in claimed.items():
        sol = by_id[sid]
        on_open = Decimal(open_qty.get(sid, 0))
        left = max(sol.ordered_quantity - sol.shipped_quantity - on_open, Decimal("0"))
        if qty > left:
            line_no, ordered, shipped = sol.line_no, sol.ordered_quantity, sol.shipped_quantity
            raise HTTPException(422, detail={
                "error": "OVER_SHIPMENT",
                "message": f"Order line {line_no} has {left} left to ship (ordered {ordered}, shipped {shipped}, "
                           f"on open shipments {on_open}); this shipment asks for {qty}.",
            })

async def start_picking(db: AsyncSession, shipment: Shipment) -> Shipment:
    locked = (await db.execute(select(Shipment.status).where(Shipment.id == shipment.id).with_for_update())).scalar_one()
    if locked != ShipmentStatus.PENDING:   # a second click / another user got here first
        raise HTTPException(409, "Picking has already started for this shipment.")
    _assert_ship(shipment, ShipmentStatus.PENDING)
    shipment.status = ShipmentStatus.PICKING
    await create_floor_pick_tasks(db, shipment)
    await db.flush()
    return shipment


async def create_floor_pick_tasks(db: AsyncSession, shipment: Shipment) -> int:
    """One scan-picking task per shipment line on the Warehouse Floor screen (M39 hand-off: sales → warehouse).
    The task points at a bin holding the line's product/lot in the shipment's warehouse (most available first); with
    no bin known the picker may scan any bin. Completing the task by scan marks the shipment line picked."""
    from sqlalchemy import func

    from app.models.wms import PickingTask, PickingTaskStatus

    made = 0
    for n, line in enumerate(sorted(shipment.lines or [], key=lambda l: str(l.id)), start=1):
        task_no = f"PK-{shipment.shipment_no}-{n}"[:50]   # one task per shipment line
        exists = (await db.execute(select(func.count()).select_from(PickingTask).where(PickingTask.task_no == task_no))).scalar()
        if exists or line.is_picked:
            continue
        q = select(Stock.location_id).where(Stock.warehouse_id == shipment.warehouse_id, Stock.product_id == line.product_id,
                                            Stock.location_id.is_not(None), Stock.is_blocked.is_(False),
                                            Stock.quantity_available > 0)
        if line.lot_id:
            q = q.where(Stock.lot_id == line.lot_id)
        from app.models.inventory import Lot
        q = q.outerjoin(Lot, Lot.id == Stock.lot_id)   # FEFO: earliest-expiry bin first, then most stock
        bin_id = (await db.execute(q.order_by(Lot.expiry_date.asc().nulls_last(), Stock.quantity_available.desc()).limit(1))).scalar()
        db.add(PickingTask(task_no=task_no, warehouse_id=shipment.warehouse_id,
                           shipment_id=shipment.id, product_id=line.product_id, lot_id=line.lot_id,
                           from_location_id=bin_id, requested_qty=line.quantity, unit=line.unit or "PCS",
                           status=PickingTaskStatus.PENDING, fefo_enforced=True))
        made += 1
    return made


async def pick_line(
    db: AsyncSession,
    line: ShipmentLine,
    user_id: uuid.UUID,
) -> ShipmentLine:
    line.is_picked = True
    line.picked_by_id = user_id
    line.picked_at = datetime.now(timezone.utc)
    await db.flush()
    # Check if all lines are picked → auto-advance to PACKED
    result = await db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == line.shipment_id)
    )
    all_lines = list(result.scalars().all())
    if all_lines and all(l.is_picked for l in all_lines):
        ship_result = await db.execute(
            select(Shipment).where(Shipment.id == line.shipment_id)
        )
        ship = ship_result.scalar_one_or_none()
        if ship and ship.status == ShipmentStatus.PICKING:
            ship.status = ShipmentStatus.PACKED
    await db.flush()
    return line


async def dispatch_shipment(
    db: AsyncSession,
    shipment: Shipment,
    dispatched_date: Optional[date],
    user_id: uuid.UUID,
) -> Shipment:
    today = date.today()
    dispatch_date = dispatched_date or today

    # Lock and refresh the shipment before validating its transition so a retry
    # cannot dispatch a stale PENDING object twice. Keep the global mutation order
    # shipment -> sales order -> stock to serialize with cancellation/allocation.
    result = await db.execute(
        select(Shipment)
        .options(selectinload(Shipment.lines))
        .where(Shipment.id == shipment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    shipment = result.scalar_one_or_none()
    if shipment is None:
        raise HTTPException(404, "Shipment not found")
    _assert_ship(shipment, ShipmentStatus.PENDING, ShipmentStatus.PICKING, ShipmentStatus.PACKED)

    so_result = await db.execute(
        select(SalesOrder)
        .where(SalesOrder.id == shipment.so_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    so = so_result.scalar_one_or_none()
    if so is None:
        raise HTTPException(404, "Sales order not found")

    from app.services.qms_service import (
        DISPATCH_GATE_TARGET_MODULE,
        DISPATCH_GATE_TRIGGER_EVENT,
        ensure_dispatch_quality_gates_pass,
        lock_quality_gate_scope,
    )

    await lock_quality_gate_scope(db, DISPATCH_GATE_TARGET_MODULE, DISPATCH_GATE_TRIGGER_EVENT)
    try:
        await ensure_dispatch_quality_gates_pass(db, shipment, today, actor_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    for line in sorted(shipment.lines, key=lambda x: (str(x.product_id), str(x.lot_id or ""))):
        # ISSUE stock movement. Lock every usable row of the product in the warehouse (rows in a fixed order so two
        # dispatches cannot deadlock); the line may only consume this order's own reservation plus free stock, never
        # stock reserved for another order.
        stock_result = await db.execute(
            select(Stock)
            .where(and_(
                Stock.warehouse_id == shipment.warehouse_id,
                Stock.product_id == line.product_id,
                Stock.stock_type == StockType.PRODUCT,
                Stock.is_blocked == False,  # noqa: E712
            ))
            .order_by(Stock.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        all_rows = list(stock_result.scalars().all())
        stocks = [s for s in all_rows if not line.lot_id or s.lot_id == line.lot_id]
        total_on_hand = sum(s.quantity_on_hand for s in stocks)
        if total_on_hand < line.quantity:
            raise HTTPException(
                422,
                f"Insufficient on-hand stock for shipment line (product {line.product_id}). "
                f"On hand: {total_on_hand}, required: {line.quantity}"
            )

        so_line = None
        if line.so_line_id:
            so_line = (await db.execute(
                select(SOLine).where(SOLine.id == line.so_line_id).with_for_update()
                .execution_options(populate_existing=True)
            )).scalar_one_or_none()
        own = Decimal("0")
        if so_line is not None:
            own = max(min(so_line.allocated_quantity - so_line.shipped_quantity, line.quantity), Decimal("0"))
        # release this order's reservation (rows the line ships from first), then the rows must hold the line freely
        release = own
        for stock in stocks + [s for s in all_rows if s not in stocks]:
            if release <= 0:
                break
            r = min(stock.quantity_reserved, release)
            stock.quantity_reserved -= r
            release -= r
        free = sum(max(s.quantity_on_hand - s.quantity_reserved, Decimal("0")) for s in stocks)
        if free < line.quantity:
            product_id, quantity, more_free = line.product_id, line.quantity, max(free - own, Decimal("0"))
            raise HTTPException(
                422,
                detail={
                    "error": "STOCK_RESERVED_FOR_OTHER_ORDERS",
                    "message": f"Shipment line for product {product_id} needs {quantity}; this order holds "
                               f"{own} reserved and only {more_free} more is free. "
                               "The rest is reserved for other orders. Allocate the order first.",
                    "required": float(line.quantity),
                    "free": float(free),
                },
            )

        remaining = line.quantity
        for stock in stocks:
            if remaining <= 0:
                break
            deduct = min(max(stock.quantity_on_hand - stock.quantity_reserved, Decimal("0")), remaining)
            stock.quantity_on_hand -= deduct
            stock.quantity_available = max(stock.quantity_on_hand - stock.quantity_reserved, Decimal("0"))
            remaining -= deduct
        for stock in all_rows:
            stock.quantity_available = max(stock.quantity_on_hand - stock.quantity_reserved, Decimal("0"))

        movement = StockMovement(
            reference_number=shipment.shipment_no,
            movement_type=MovementType.ISSUE,
            stock_type=StockType.PRODUCT,
            movement_date=dispatch_date,
            product_id=line.product_id,
            lot_id=line.lot_id,
            source_warehouse_id=shipment.warehouse_id,
            quantity=line.quantity,
            notes=f"Shipment {shipment.shipment_no} dispatch",
            created_by_id=user_id,
        )
        db.add(movement)
        await db.flush()
        line.stock_movement_id = movement.id

        # Update SO line shipped_quantity
        if line.so_line_id:
            so_line_result = await db.execute(
                select(SOLine)
                .where(SOLine.id == line.so_line_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            so_line = so_line_result.scalar_one_or_none()
            if so_line:
                so_line.shipped_quantity += line.quantity

    shipment.status = ShipmentStatus.DISPATCHED
    shipment.dispatched_date = dispatch_date
    shipment.dispatched_by_id = user_id

    # Record the dispatch on the traceability ledger so forward trace and recall
    # customer impact see which customer received which lot.
    traced_lines = [line for line in shipment.lines if line.lot_id is not None]
    if traced_lines:
        from app.models.traceability import TraceEvent, TraceEventLine, TraceEventType, TraceItemStage

        trace_event = TraceEvent(
            trace_event_type=TraceEventType.shipment,
            event_datetime=datetime.now(timezone.utc),
            reference_number=shipment.shipment_no,
            source_document_type="shipment",
            source_document_id=shipment.id,
            warehouse_id=shipment.warehouse_id,
            performed_by_id=user_id,
            notes=f"Dispatch of shipment {shipment.shipment_no}",
        )
        db.add(trace_event)
        await db.flush()
        for line in traced_lines:
            db.add(TraceEventLine(
                event_id=trace_event.id,
                product_id=line.product_id,
                source_lot_id=line.lot_id,
                quantity=line.quantity,
                uom=line.unit,
                source_stage=TraceItemStage.finished_good,
                dest_stage=TraceItemStage.shipped,
                movement_reason="customer dispatch",
                linked_customer_id=so.customer_id,
                linked_shipment_id=shipment.id,
            ))

    # Persist the increments in this transaction before refreshing cached lines;
    # this session disables autoflush, so populate_existing would otherwise erase
    # the just-computed shipped_quantity values from the identity map.
    await db.flush()

    # Update SO status
    so_lines_result = await db.execute(
        select(SOLine)
        .where(SOLine.so_id == shipment.so_id)
        .execution_options(populate_existing=True)
    )
    so_lines = list(so_lines_result.scalars().all())
    all_shipped = all(l.shipped_quantity >= l.ordered_quantity for l in so_lines)
    if all_shipped:
        so.status = SOStatus.SHIPPED
    else:
        so.status = SOStatus.PICKING  # Partial shipment

    await db.flush()
    return shipment


# ── Invoice lifecycle ─────────────────────────────────────────────────────────

async def invoice_from_shipment(
    db: AsyncSession,
    shipment: Shipment,
    invoice_no: str,
    invoice_date: date,
    due_date: date,
    user_id: uuid.UUID,
    notes: Optional[str] = None,
) -> Invoice:
    _assert_ship(shipment, ShipmentStatus.DISPATCHED)
    # M52.S01.T003: serialise per shipment; a replay with the same invoice number returns the ORIGINAL invoice, any other
    # attempt is refused (the DB also has a unique index on invoices.shipment_id)
    await db.execute(select(Shipment.id).where(Shipment.id == shipment.id).with_for_update())
    existing = (await db.execute(select(Invoice).where(Invoice.shipment_id == shipment.id).limit(1))).scalars().first()
    if existing is not None:
        if existing.invoice_no == invoice_no:
            return existing
        raise HTTPException(422, "Shipment already has an invoice")
    if (await db.execute(select(Invoice.id).where(Invoice.so_id == shipment.so_id, Invoice.shipment_id.is_(None)).limit(1))).first():
        raise HTTPException(422, "The order was invoiced as a whole when it was paid (marketplace order)")

    # Load SO for customer and pricing
    so_result = await db.execute(
        select(SalesOrder)
        .options(selectinload(SalesOrder.lines).selectinload(SOLine.product))
        .where(SalesOrder.id == shipment.so_id)
    )
    so = so_result.scalar_one()

    lines_data = []
    subtotal = Decimal("0")
    tax_total = Decimal("0")

    # Load shipment lines with product
    ship_lines_result = await db.execute(
        select(ShipmentLine)
        .options(selectinload(ShipmentLine.product))
        .where(ShipmentLine.shipment_id == shipment.id)
    )
    ship_lines = list(ship_lines_result.scalars().all())

    for sl in ship_lines:
        # Find matching SO line for pricing
        so_line = next((l for l in so.lines if l.id == sl.so_line_id), None)
        unit_price = so_line.unit_price if so_line else Decimal("0")
        discount_pct = so_line.discount_pct if so_line else Decimal("0")
        tax_rate = so_line.tax_rate if so_line else Decimal("0")
        net_price = unit_price * (1 - discount_pct)
        line_subtotal = (sl.quantity * net_price).quantize(Decimal("0.01"))
        line_tax = (line_subtotal * tax_rate).quantize(Decimal("0.01"))
        line_total = line_subtotal + line_tax
        subtotal += line_subtotal
        tax_total += line_tax

        lines_data.append(InvoiceLine(
            product_id=sl.product_id,
            description=sl.product.name if sl.product else None,
            so_line_id=sl.so_line_id,
            quantity=sl.quantity,
            unit=sl.unit,
            unit_price=unit_price,
            discount_pct=discount_pct,
            tax_rate=tax_rate,
            line_total=line_total,
        ))

    subtotal = subtotal.quantize(Decimal("0.01"))
    tax_total = tax_total.quantize(Decimal("0.01"))
    total_amount = subtotal + tax_total

    invoice = Invoice(
        invoice_no=invoice_no,
        so_id=shipment.so_id,
        shipment_id=shipment.id,
        customer_id=so.customer_id,
        invoice_date=invoice_date,
        due_date=due_date,
        status=InvoiceStatus.ISSUED,
        currency=so.currency,
        subtotal=subtotal,
        tax_amount=tax_total,
        total_amount=total_amount,
        paid_amount=Decimal("0"),
        notes=notes,
        created_by_id=user_id,
    )
    db.add(invoice)
    await db.flush()

    for il in lines_data:
        il.invoice_id = invoice.id
        db.add(il)

    await _post_invoice_to_gl(db, invoice, user_id)
    await _post_cogs_to_gl(db, shipment, user_id)

    # Mark SO as INVOICED if fully shipped
    so_result2 = await db.execute(select(SalesOrder).where(SalesOrder.id == so.id).with_for_update())
    so2 = so_result2.scalar_one()
    if so2.status == SOStatus.SHIPPED:
        so2.status = SOStatus.INVOICED

    await db.flush()
    await db.refresh(invoice)
    return invoice


async def record_payment(
    db: AsyncSession,
    invoice: Invoice,
    amount: Decimal,
    payment_date: date,
    reference: Optional[str],
    notes: Optional[str],
    user_id: uuid.UUID,
    method: str = "cash",
    idempotency_key: Optional[str] = None,
) -> Payment:
    # M52.S01.T016: ONLY an explicit Idempotency-Key dedupes (stored in its own column, scoped to invoice + user). A free-text reference
    # ("cash", "Payment link ...", collection numbers) legitimately repeats and is never a dedupe key. Under the invoice row lock
    # below, a replay with the same key returns the ORIGINAL payment instead of booking a second one.
    idempotency_key = (idempotency_key or "").strip()[:100] or None
    locked_result = await db.execute(
        select(Invoice)
        .where(Invoice.id == invoice.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    invoice = locked_result.scalar_one_or_none()
    if invoice is None:
        raise HTTPException(404, "Invoice not found")
    if idempotency_key:
        prior = (await db.execute(select(Payment).where(Payment.invoice_id == invoice.id, Payment.created_by_id == user_id,
                                                        Payment.idempotency_key == idempotency_key).limit(1))).scalars().first()
        if prior is not None:
            if prior.amount != amount:
                raise HTTPException(409, "This Idempotency-Key was already used on the invoice with a different amount")
            return prior
    if invoice.status == InvoiceStatus.PAID:
        raise HTTPException(422, "Invoice already fully paid")
    if invoice.status == InvoiceStatus.CANCELLED:
        raise HTTPException(422, "Invoice is cancelled")
    if amount <= 0:
        raise HTTPException(422, "Customer payment amount must be greater than zero")
    outstanding_before_payment = invoice.total_amount - invoice.paid_amount
    if amount > outstanding_before_payment:
        raise HTTPException(422, "Customer payment cannot exceed the invoice outstanding balance")
    normalized_method = (method or "cash").strip().lower()
    if normalized_method not in {"cash", "bank", "mpesa"}:
        raise HTTPException(422, "Customer payment method must be cash, bank, or mpesa")

    payment = Payment(
        invoice_id=invoice.id,
        payment_date=payment_date,
        amount=amount,
        method=normalized_method,
        reference=reference,
        notes=notes,
        created_by_id=user_id,
        idempotency_key=idempotency_key,
    )
    db.add(payment)
    await db.flush()

    await _post_customer_payment_to_gl(db, payment, invoice, user_id)

    invoice.paid_amount += amount
    outstanding = invoice.total_amount - invoice.paid_amount
    if outstanding <= Decimal("0.005"):
        invoice.status = InvoiceStatus.PAID
        from app.services.customer_feedback_service import award_invoice_points
        await award_invoice_points(db, invoice)  # loyalty: once per paid invoice, enrolled customers only
    elif invoice.paid_amount > 0:
        invoice.status = InvoiceStatus.PARTIALLY_PAID
    await db.flush()
    return payment


async def sync_overdue_invoices(db: AsyncSession) -> int:
    """Mark past-due ISSUED/PARTIALLY_PAID invoices as OVERDUE."""
    from sqlalchemy import update
    today = date.today()
    result = await db.execute(
        select(Invoice).where(
            Invoice.due_date < today,
            Invoice.status.in_([InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID]),
        )
    )
    invoices = list(result.scalars().all())
    for inv in invoices:
        inv.status = InvoiceStatus.OVERDUE
    await db.flush()
    return len(invoices)


# ── Customer Statement ─────────────────────────────────────────────────────────

def _age_bucket(days_overdue: Optional[int]) -> str:
    if days_overdue is None or days_overdue <= 0:
        return "CURRENT"
    if days_overdue <= 30:
        return "1-30"
    if days_overdue <= 60:
        return "31-60"
    if days_overdue <= 90:
        return "61-90"
    return "90+"


async def get_customer_statement(db: AsyncSession, customer_id: uuid.UUID) -> dict:
    from app.models.sales import Customer, SalesOrder
    from app.schemas.sales import (
        StatementInvoiceRow, AgedBalanceSummary, CustomerStatement,
    )

    cust_result = await db.execute(select(Customer).where(Customer.id == customer_id))
    customer = cust_result.scalar_one_or_none()
    if not customer:
        return None

    inv_result = await db.execute(
        select(Invoice)
        .options(selectinload(Invoice.so))
        .where(
            and_(
                Invoice.customer_id == customer_id,
                Invoice.status != InvoiceStatus.CANCELLED,
            )
        )
        .order_by(Invoice.due_date)
    )
    invoices = inv_result.scalars().all()

    today = date.today()
    rows = []
    aged = AgedBalanceSummary()

    for inv in invoices:
        if inv.status == InvoiceStatus.PAID:
            continue
        outstanding = max(inv.total_amount - inv.paid_amount, Decimal("0"))
        delta = (today - inv.due_date).days
        days_overdue = delta if delta > 0 else None
        bucket = _age_bucket(days_overdue)

        rows.append(StatementInvoiceRow(
            invoice_id=inv.id,
            invoice_no=inv.invoice_no,
            so_no=inv.so.order_no if inv.so else None,
            invoice_date=inv.invoice_date,
            due_date=inv.due_date,
            total_amount=inv.total_amount,
            paid_amount=inv.paid_amount,
            outstanding_balance=outstanding,
            status=inv.status,
            days_overdue=days_overdue,
            age_bucket=bucket,
        ))

        if bucket == "CURRENT":
            aged.current += outstanding
        elif bucket == "1-30":
            aged.days_1_30 += outstanding
        elif bucket == "31-60":
            aged.days_31_60 += outstanding
        elif bucket == "61-90":
            aged.days_61_90 += outstanding
        else:
            aged.days_90_plus += outstanding

    aged.total_outstanding = aged.current + aged.days_1_30 + aged.days_31_60 + aged.days_61_90 + aged.days_90_plus

    credit_used = aged.total_outstanding
    credit_available = (customer.credit_limit - credit_used) if customer.credit_limit else None

    return CustomerStatement(
        customer_id=customer.id,
        customer_name=customer.name,
        customer_code=customer.code,
        credit_limit=customer.credit_limit,
        credit_used=credit_used,
        credit_available=credit_available,
        as_of_date=today,
        invoices=rows,
        aged_balance=aged,
    )


async def get_credit_check(
    db: AsyncSession, customer_id: uuid.UUID, order_value: Decimal
) -> dict:
    from app.models.sales import Customer
    from app.schemas.sales import CreditCheckResult

    cust_result = await db.execute(select(Customer).where(Customer.id == customer_id))
    customer = cust_result.scalar_one_or_none()
    if not customer:
        return None

    outstanding = await _get_customer_outstanding(db, customer_id)
    credit_limit = customer.credit_limit
    if credit_limit is None:
        return CreditCheckResult(
            customer_id=customer.id,
            customer_name=customer.name,
            credit_limit=None,
            credit_used=outstanding,
            credit_available=None,
            order_value=order_value,
            would_exceed=False,
            can_confirm=True,
            message="No credit limit set for this customer",
        )

    would_exceed = outstanding + order_value > credit_limit
    credit_available = max(credit_limit - outstanding, Decimal("0"))
    return CreditCheckResult(
        customer_id=customer.id,
        customer_name=customer.name,
        credit_limit=credit_limit,
        credit_used=outstanding,
        credit_available=credit_available,
        order_value=order_value,
        would_exceed=would_exceed,
        can_confirm=not would_exceed,
        message=(
            f"Credit available: {credit_available:.2f}. Order would exceed limit by "
            f"{(outstanding + order_value - credit_limit):.2f}"
            if would_exceed
            else f"Within limit. Credit available after order: "
                 f"{max(credit_available - order_value, Decimal('0')):.2f}"
        ),
    )


# ── Order Margin ──────────────────────────────────────────────────────────────

async def get_order_margin(db: AsyncSession, so_id: uuid.UUID) -> dict:
    from app.schemas.sales import OrderMarginLineRow, OrderMarginSummary

    result = await db.execute(
        select(SalesOrder)
        .options(
            selectinload(SalesOrder.lines).selectinload(SOLine.product),
            selectinload(SalesOrder.customer),
        )
        .where(SalesOrder.id == so_id)
    )
    so = result.scalar_one_or_none()
    if not so:
        return None

    lines_out = []
    total_revenue = Decimal("0")
    total_cost = Decimal("0")
    lines_with_cost = 0
    lines_without_cost = 0

    for l in (so.lines or []):
        net_price = l.unit_price * (1 - l.discount_pct)
        line_revenue = l.ordered_quantity * net_price * (1 + l.tax_rate)
        total_revenue += line_revenue

        if l.cost_price is not None:
            line_cost = l.ordered_quantity * l.cost_price
            total_cost += line_cost
            gross_margin_pct = ((net_price - l.cost_price) / net_price * 100) if net_price else None
            lines_with_cost += 1
        else:
            line_cost = None
            gross_margin_pct = None
            lines_without_cost += 1

        lines_out.append(OrderMarginLineRow(
            line_no=l.line_no,
            product_id=l.product_id,
            product_name=l.product.name if l.product else None,
            ordered_quantity=l.ordered_quantity,
            unit=l.unit,
            unit_price=l.unit_price,
            discount_pct=l.discount_pct,
            net_price=net_price.quantize(Decimal("0.0001")),
            cost_price=l.cost_price,
            line_revenue=line_revenue.quantize(Decimal("0.01")),
            line_cost=line_cost.quantize(Decimal("0.01")) if line_cost is not None else None,
            gross_margin_pct=gross_margin_pct.quantize(Decimal("0.01")) if gross_margin_pct is not None else None,
        ))

    gross_profit = (total_revenue - total_cost) if lines_with_cost > 0 else None
    gross_margin_pct = (gross_profit / total_revenue * 100).quantize(Decimal("0.01")) if (gross_profit is not None and total_revenue > 0) else None

    return OrderMarginSummary(
        so_id=so.id,
        order_no=so.order_no,
        customer_name=so.customer.name if so.customer else None,
        total_revenue=total_revenue.quantize(Decimal("0.01")),
        total_cost=total_cost.quantize(Decimal("0.01")) if lines_with_cost > 0 else None,
        gross_profit=gross_profit.quantize(Decimal("0.01")) if gross_profit is not None else None,
        gross_margin_pct=gross_margin_pct,
        lines_with_cost=lines_with_cost,
        lines_without_cost=lines_without_cost,
        lines=lines_out,
    )
