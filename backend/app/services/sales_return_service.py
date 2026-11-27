"""Approved customer return -> stock, credit note and ledger (M52.S01.T015).

Called when a SUBMITTED return is approved (returns_mgmt). With an original sales order:
  * credit note number from the `credit_note` number series (created on first use), stored on the return;
  * credit applied to the order's invoice as a Payment(method="credit_note"), so the AR sub-ledger (paid_amount / status) falls by
    the same amount as the ledger; refused when the credit exceeds what is still outstanding (a refund is not modelled);
  * ledger, rule sales/SALES_CREDIT_NOTE: Dr sales revenue + Dr VAT output / Cr receivables, once per return;
  * RESALEABLE lines go back into finished-goods stock (a QUALITY_ISSUE return is received blocked, for QC) at the cost they
    left at (SO line cost_price from SALES_COGS): Dr finished-goods stock / Cr cost of goods sold, once per return, with a new
    FIFO cost layer; DAMAGED/EXPIRED lines are not restocked (their COGS stays as the loss).
Without an original order the return is only approved (no invoice to credit), as before.
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from app.models.finance import AccountType
from app.models.inventory import MovementType, Stock, StockMovement, StockType
from app.models.returns_mgmt import ReturnCondition, ReturnOrder, ReturnReason, ReturnStatus
from app.models.sales import Invoice, InvoiceLine, InvoiceStatus, Payment, Shipment, ShipmentLine, SOLine
from app.models.utilities import NumberSeries

Q = Decimal("0.01")


async def _credit_note_no(db) -> str:
    from app.services.utilities_service import get_next_number

    if (await db.execute(select(NumberSeries.id).where(NumberSeries.module == "credit_note"))).first() is None:
        db.add(NumberSeries(module="credit_note", label="Credit notes", prefix="CN-", padding=6, current_number=0, is_active=True))
        await db.flush()
    return (await get_next_number(db, "credit_note")).number


async def process_approved_return(db, ret: ReturnOrder, user_id: uuid.UUID):
    from app.services import cpq_service
    from app.services.sales_service import _active_posting_rule, _post_sales_journal, _require_sales_account_types

    if not ret.original_so_id or not ret.lines:
        return None
    check = await cpq_service.verify_credit_note(db, ret.id)
    if not check["ok"]:
        raise HTTPException(422, f"Return cannot be credited: {check['issues']}")
    invs = (await db.execute(select(Invoice).where(Invoice.so_id == ret.original_so_id, Invoice.status != InvoiceStatus.CANCELLED)
                             .order_by(Invoice.invoice_date, Invoice.created_at, Invoice.id).with_for_update())).scalars().all()
    inv_lines: dict = {}        # product -> [(invoice, invoice line)] oldest invoice first
    for inv in invs:
        for il in (await db.execute(select(InvoiceLine).where(InvoiceLine.invoice_id == inv.id).order_by(InvoiceLine.id))).scalars():
            inv_lines.setdefault(il.product_id, []).append((inv, il))
    subtotal = tax = Decimal("0")
    invoice = None
    for line in ret.lines:
        hit = await _pick_invoice_line(db, line, inv_lines.get(line.product_id) or [])
        if hit is None:
            raise HTTPException(422, "Returned product is not on an invoice of the original order")
        if invoice is not None and hit[0].id != invoice.id:
            raise HTTPException(422, "A return can credit one invoice only; split it per invoice")
        invoice, il = hit
        net = (Decimal(line.quantity) * Decimal(il.unit_price) * (1 - Decimal(il.discount_pct or 0))).quantize(Q)
        subtotal += net
        tax += (net * Decimal(il.tax_rate or 0)).quantize(Q)
    total = subtotal + tax
    outstanding = invoice.total_amount - invoice.paid_amount
    if outstanding < total <= outstanding + Decimal("0.05"):    # per-line rounding of several partial returns: never above what is owed
        tax = max(tax - (total - outstanding), Decimal("0"))
        total = subtotal + tax
        if total > outstanding:
            subtotal -= total - outstanding
            total = outstanding
    if total > outstanding:
        raise HTTPException(422, f"Credit {total} exceeds the {outstanding} still outstanding on {invoice.invoice_no}; "
                                 "refund the customer instead (not modelled)")
    # ledger first: a refusal (closed period, mandatory rule missing) leaves nothing half done
    rule = await _active_posting_rule(db, "SALES_CREDIT_NOTE")
    cn_no = await _credit_note_no(db)
    if rule is not None:
        if not rule.debit_account_id or not rule.credit_account_id or (tax > 0 and not rule.tax_account_id):
            raise HTTPException(422, "Credit note rule needs the revenue debit, VAT debit and receivables credit accounts")
        await _require_sales_account_types(db, [(rule.debit_account_id, AccountType.REVENUE, "sales revenue"),
                                                (rule.credit_account_id, AccountType.ASSET, "receivables"),
                                                (rule.tax_account_id if tax > 0 else None, AccountType.LIABILITY, "tax liability")])
        await _post_sales_journal(
            db, source_event="SALES_CREDIT_NOTE", source_id=ret.id, source_ref=cn_no, entry_date=ret.return_date,
            description=f"Credit note {cn_no} for invoice {invoice.invoice_no}", amount=total, currency=invoice.currency,
            debit_lines=[(rule.debit_account_id, subtotal, f"Revenue reversed {cn_no}"),
                         *([(rule.tax_account_id, tax, f"VAT reversed {cn_no}")] if tax > 0 else [])],
            credit_lines=[(rule.credit_account_id, total, f"Receivable credited {cn_no}")],
            user_id=user_id, entry_prefix="AUTO-CRN")
    db.add(Payment(invoice_id=invoice.id, payment_date=ret.return_date, amount=total, method="credit_note", reference=cn_no,
                   notes=f"Credit note for return {ret.return_no}", created_by_id=user_id))
    invoice.paid_amount += total
    invoice.status = (InvoiceStatus.PAID if invoice.total_amount - invoice.paid_amount <= Decimal("0.005")
                      else InvoiceStatus.PARTIALLY_PAID)
    ret.credit_note_no = cn_no
    await _restock(db, ret, user_id, invoice)
    ret.status = ReturnStatus.PROCESSED
    await db.flush()
    return cn_no


async def _pick_invoice_line(db, line, candidates):
    """The invoice line a returned line credits: the invoice of the shipment the returned lot went out on; otherwise the oldest
    invoice that still has an outstanding balance (then the oldest). Deterministic: candidates are ordered by date, creation, id."""
    if not candidates:
        return None
    if line.lot_id:
        for inv, il in candidates:
            if inv.shipment_id and (await db.execute(select(ShipmentLine.id).where(
                    ShipmentLine.shipment_id == inv.shipment_id, ShipmentLine.product_id == line.product_id,
                    ShipmentLine.lot_id == line.lot_id).limit(1))).first():
                return inv, il
    return next(((i, l) for i, l in candidates if i.total_amount - i.paid_amount > 0), candidates[0])


async def _restock(db, ret: ReturnOrder, user_id: uuid.UUID, invoice=None):
    from app.services.inventory_service import create_cost_layer
    from app.services.sales_service import _active_posting_rule, _post_sales_journal

    ship = await db.get(Shipment, invoice.shipment_id) if invoice is not None and invoice.shipment_id else None   # the credited shipment
    if ship is None:
        ship = (await db.execute(select(Shipment).where(Shipment.so_id == ret.original_so_id).order_by(Shipment.created_at, Shipment.id))).scalars().first()
    if ship is None:
        return
    cost_total = Decimal("0")
    for line in ret.lines:
        if line.condition != ReturnCondition.RESALEABLE:
            continue
        sl = (await db.execute(select(ShipmentLine).join(Shipment, Shipment.id == ShipmentLine.shipment_id)
                               .where(Shipment.id == ship.id, ShipmentLine.product_id == line.product_id))).scalars().first()
        lot_id = line.lot_id or (sl.lot_id if sl else None)
        quarantine = (line.return_reason or ret.reason) == ReturnReason.QUALITY_ISSUE
        qty = Decimal(line.quantity)
        mv = StockMovement(reference_number=ret.return_no, movement_type=MovementType.RETURN, stock_type=StockType.PRODUCT,
                           movement_date=ret.return_date, product_id=line.product_id, lot_id=lot_id,
                           destination_warehouse_id=ship.warehouse_id, quantity=qty,
                           notes=f"Customer return {ret.return_no}" + (" (quarantined for QC)" if quarantine else ""),
                           created_by_id=user_id)
        db.add(mv)
        await db.flush()
        stock = (await db.execute(select(Stock).where(
            Stock.warehouse_id == ship.warehouse_id, Stock.product_id == line.product_id, Stock.stock_type == StockType.PRODUCT,
            Stock.lot_id == lot_id if lot_id else Stock.lot_id.is_(None), Stock.is_blocked == quarantine)
            .with_for_update())).scalars().first()
        if stock is None:
            stock = Stock(stock_type=StockType.PRODUCT, warehouse_id=ship.warehouse_id, product_id=line.product_id, lot_id=lot_id,
                          quantity_on_hand=Decimal("0"), quantity_reserved=Decimal("0"), quantity_available=Decimal("0"),
                          is_blocked=quarantine)
            db.add(stock)
        stock.quantity_on_hand += qty
        stock.quantity_available = stock.quantity_on_hand - stock.quantity_reserved
        so_line = (await db.execute(select(SOLine).where(SOLine.so_id == ret.original_so_id,
                                                          SOLine.product_id == line.product_id))).scalars().first()
        unit = Decimal(so_line.cost_price) if so_line is not None and so_line.cost_price else Decimal("0")
        if unit > 0:
            await create_cost_layer(db, stock_type=StockType.PRODUCT, product_id=line.product_id, material_id=None, lot_id=lot_id,
                                    warehouse_id=ship.warehouse_id, movement_id=mv.id, receipt_date=date.today(), qty=qty,
                                    unit_cost=unit)
            cost_total += (unit * qty).quantize(Q)
    rule = await _active_posting_rule(db, "SALES_COGS") if cost_total > 0 else None
    if rule is not None:           # reverse of SALES_COGS: stock back at the cost it left at
        await _post_sales_journal(
            db, source_event="SALES_RETURN_RESTOCK", source_id=ret.id, source_ref=ret.return_no, entry_date=ret.return_date,
            description=f"Restocked goods of return {ret.return_no}", amount=cost_total, currency="KES",
            debit_lines=[(rule.credit_account_id, cost_total, f"Finished goods back {ret.return_no}")],
            credit_lines=[(rule.debit_account_id, cost_total, f"COGS reversed {ret.return_no}")],
            user_id=user_id, entry_prefix="AUTO-RTK")
