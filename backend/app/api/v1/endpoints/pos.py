"""
Retail / Shop POS
──────────────────
Prefix: /api/v1/pos

Routes:
  GET  /sessions              – list sessions
  POST /sessions              – open new session
  GET  /sessions/current      – get caller's open session
  GET  /sessions/{id}         – get session detail
  POST /sessions/{id}/close   – close session

  POST /sales                 – create sale (links to caller's open session)
  GET  /sales/{id}            – sale detail
  POST /sales/{id}/void       – void sale

  GET  /dashboard             – today's stats

M56.S02.T001 (behaviours re-specified clean-room from opensourcepos; no code copied):
  POST /sales/hold, GET /sales/held, POST /sales/held/{id}/discard  – suspend / resume a cart (resume = POST /sales held_sale_id)
  POST /sales/{id}/return     – return lines of a completed sale (restock, GL reversal, once per quantity)
  POST /mpesa/stk, GET /mpesa/{id} – M-Pesa STK push for a tender (mpesa_daraja_service)
  GET  /scan?code=            – barcode / GS1 lookup for the register
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func, cast, Date
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.access_control import has_permission
from app.core.config import settings
from app.core.deps import get_current_user, get_db, require_permission
from app.models.pos import (
    POSPayment, POSSession, POSSale, POSSaleLine,
    POSSessionStatus, POSPaymentMethod, POSSaleStatus,
)
from app.models.user import User
from app.schemas.pos import (
    OpenSessionRequest, CloseSessionRequest, POSSessionRead,
    POSSaleCreate, POSSaleRead, POSSaleLineRead, POSPaymentRead,
    POSDashboard, POSHoldCreate, POSReturnCreate, POSStkIn, POSScanRead,
)

router = APIRouter()


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _next_no(db: AsyncSession, col, prefix: str) -> str:
    """Today's highest number + 1. A row count is not safe: a resumed hold is deleted, and a role that bypasses row level
    security counts other companies' rows. ponytail: lexical max, fine up to 9999 a day per company."""
    head = f"{prefix}-{date.today():%Y%m%d}-"
    last = (await db.execute(select(func.max(col)).where(col.like(head + "%")))).scalar()
    return f"{head}{int(last[len(head):]) + 1 if last else 1:04d}"


def _calc_line_total(qty: Decimal, price: Decimal, disc: Decimal, tax: Decimal) -> Decimal:
    after_disc = price * qty * (1 - disc / 100)
    return (after_disc * (1 + tax / 100)).quantize(Decimal("0.01"))


async def _get_session_or_404(db: AsyncSession, session_id: uuid.UUID) -> POSSession:
    result = await db.execute(
        select(POSSession)
        .options(selectinload(POSSession.cashier), selectinload(POSSession.sales))
        .where(POSSession.id == session_id)
    )
    s = result.scalar_one_or_none()
    if not s:
        raise HTTPException(404, "Session not found")
    return s


def _session_read(s: POSSession) -> POSSessionRead:
    r = POSSessionRead.model_validate(s)
    if s.cashier:
        r.cashier_name = getattr(s.cashier, "full_name", None) or s.cashier.username
    return r


async def _get_sale_or_404(db: AsyncSession, sale_id: uuid.UUID) -> POSSale:
    result = await db.execute(
        select(POSSale)
        .options(
            selectinload(POSSale.cashier),
            selectinload(POSSale.customer),
            selectinload(POSSale.lines).selectinload(POSSaleLine.product),
            selectinload(POSSale.payments),
        )
        .where(POSSale.id == sale_id)
    )
    s = result.scalar_one_or_none()
    if not s:
        raise HTTPException(404, "Sale not found")
    return s


def _sale_read(s: POSSale) -> POSSaleRead:
    r = POSSaleRead.model_validate(s)
    if s.cashier:
        r.cashier_name = getattr(s.cashier, "full_name", None) or s.cashier.username
    if s.customer:
        r.customer_name = s.customer.name
    r.lines = []
    for l in s.lines:
        lr = POSSaleLineRead.model_validate(l)
        if l.product:
            lr.product_name = l.product.name
            lr.product_sku  = l.product.sku
        r.lines.append(lr)
    r.payments = [POSPaymentRead.model_validate(p) for p in (s.payments or [])]
    return r


# ── Sessions ──────────────────────────────────────────────────────────────────

@router.get("/sessions", response_model=List[POSSessionRead])
async def list_sessions(
    status: Optional[POSSessionStatus] = None,
    skip: int = 0,
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    q = (
        select(POSSession)
        .options(selectinload(POSSession.cashier))
        .order_by(POSSession.created_at.desc())
        .offset(skip).limit(limit)
    )
    if status:
        q = q.where(POSSession.status == status)
    sessions = list((await db.execute(q)).scalars().all())
    return [_session_read(s) for s in sessions]


@router.get("/sessions/current", response_model=Optional[POSSessionRead])
async def get_current_session(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(
        select(POSSession)
        .options(selectinload(POSSession.cashier))
        .where(POSSession.cashier_id == current_user.id, POSSession.status == POSSessionStatus.OPEN)
        .order_by(POSSession.opened_at.desc())
        .limit(1)
    )
    s = result.scalar_one_or_none()
    return _session_read(s) if s else None


@router.post("/sessions", response_model=POSSessionRead, status_code=201)
async def open_session(
    body: OpenSessionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Check no existing open session for this cashier
    existing = await db.execute(
        select(POSSession).where(
            POSSession.cashier_id == current_user.id,
            POSSession.status == POSSessionStatus.OPEN,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(422, "You already have an open session. Close it first.")

    session = POSSession(
        session_no=await _next_no(db, POSSession.session_no, "SES"),
        cashier_id=current_user.id,
        register_id=body.register_id,
        status=POSSessionStatus.OPEN,
        opened_at=datetime.now(tz=timezone.utc),
        opening_float=body.opening_float,
        warehouse_id=body.warehouse_id,
    )
    db.add(session)
    await db.commit()
    return _session_read(await _get_session_or_404(db, session.id))


@router.get("/sessions/{session_id}", response_model=POSSessionRead)
async def get_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return _session_read(await _get_session_or_404(db, session_id))


@router.post("/sessions/{session_id}/close", response_model=POSSessionRead)
async def close_session(
    session_id: uuid.UUID,
    body: CloseSessionRequest,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    s = await _get_session_or_404(db, session_id)
    if s.status == POSSessionStatus.CLOSED:
        raise HTTPException(422, "Session already closed")

    cash_sales = await _session_cash(db, session_id)   # M56.S02.T001: cash tenders less change and cash refunds

    s.status = POSSessionStatus.CLOSED
    s.closed_at = datetime.now(tz=timezone.utc)
    s.closing_cash = body.closing_cash
    s.expected_cash = s.opening_float + cash_sales
    s.cash_difference = body.closing_cash - s.expected_cash
    s.notes = body.notes
    await db.commit()
    return _session_read(await _get_session_or_404(db, session_id))


# ── Sales ─────────────────────────────────────────────────────────────────────

async def _post_pos_sale_to_gl(db: AsyncSession, sale: POSSale, user_id):
    """Book a counter sale in the general ledger (M39 hand-off: POS → accounting) through the rule pos/POS_SALE:
    debit = cash / till clearing (sale total), credit = sales revenue (net of discount), tax account = output VAT.
    Without a rule nothing is posted (logged), as for payroll and expenses."""

    from app.models.finance import AccountingPostingRule, AccountType
    from app.services.sales_service import _post_sales_journal, _require_sales_account_types

    rule = (await db.execute(select(AccountingPostingRule).where(
        AccountingPostingRule.source_module == "pos", AccountingPostingRule.source_event == "POS_SALE",
        AccountingPostingRule.is_active.is_(True)).order_by(AccountingPostingRule.priority).limit(1))).scalar_one_or_none()
    if rule is None:
        from app.services.posting_rules_catalog import missing_rule

        await missing_rule(db, "pos", "POS_SALE", f"POS sale {sale.sale_no}")
        return None
    total, tax = Decimal(sale.sale_total), Decimal(sale.tax_total or 0)
    if total <= 0:
        return None
    if not rule.debit_account_id or not rule.credit_account_id or (tax > 0 and not rule.tax_account_id):
        raise HTTPException(422, "The POS posting rule needs the till, revenue and (for taxed sales) output tax accounts.")
    await _require_sales_account_types(db, [(rule.debit_account_id, AccountType.ASSET, "till / cash clearing"),
                                            (rule.credit_account_id, AccountType.REVENUE, "sales revenue"),
                                            (rule.tax_account_id if tax > 0 else None, AccountType.LIABILITY, "output tax")])
    return await _post_sales_journal(
        db, source_event="POS_SALE", source_id=sale.id, source_ref=sale.sale_no, entry_date=date.today(),
        description=f"POS sale {sale.sale_no}", amount=total, currency="KES",
        debit_lines=[(rule.debit_account_id, total, f"Till takings {sale.sale_no}")],
        credit_lines=[(rule.credit_account_id, total - tax, "Counter sales"),
                      *([(rule.tax_account_id, tax, "Output tax")] if tax > 0 else [])],
        user_id=user_id, source_module="pos", entry_prefix="AUTO-POS")


async def _reverse_pos_sale_in_gl(db: AsyncSession, sale: POSSale, user_id):
    """A voided sale takes its ledger entry back: a posted reversal of the AUTO-POS journal, in the same transaction."""
    from sqlalchemy.orm import selectinload

    from app.models.finance import JournalEntry
    from app.services.finance_service import create_reversal_journal, mark_journal_posted

    entry = (await db.execute(select(JournalEntry).options(selectinload(JournalEntry.lines)).where(
        JournalEntry.source_module == "pos", JournalEntry.source_event == "POS_SALE", JournalEntry.source_id == sale.id,
        JournalEntry.is_posted.is_(True)))).scalar_one_or_none()
    if entry is None or entry.reversed_by_entry_id:
        return None
    try:
        rev = await create_reversal_journal(db, entry, reversal_entry_no=f"REV-{entry.entry_no}"[:50], reversal_date=date.today(),
                                            user_id=user_id, description=f"Void of POS sale {sale.sale_no}")
        await mark_journal_posted(db, rev, user_id)
    except ValueError as exc:
        raise HTTPException(422, f"Cannot reverse the sale in the ledger: {exc}") from exc
    return rev


CENT = Decimal("0.01")


async def _open_session_for(db: AsyncSession, user: User) -> POSSession:
    session = (await db.execute(select(POSSession).where(
        POSSession.cashier_id == user.id, POSSession.status == POSSessionStatus.OPEN).limit(1))).scalar_one_or_none()
    if not session:
        raise HTTPException(422, "No open session. Please open a register session first.")
    return session


def _priced_lines(lines, user: User):
    """Per line: gross, discount (percent + fixed), tax and total. A discount above POS_DISCOUNT_OVERRIDE_PCT of the line
    needs pos.discount_override."""
    out, limit = [], Decimal(str(settings.POS_DISCOUNT_OVERRIDE_PCT))
    for lc in lines:
        if lc.qty <= 0 or lc.unit_price < 0:
            raise HTTPException(422, "Quantity must be positive and the price cannot be negative")
        gross = lc.unit_price * lc.qty
        disc = gross * lc.discount_pct / 100 + lc.discount_amount
        if disc > gross:
            raise HTTPException(422, "A discount cannot exceed the line amount")
        if gross > 0 and disc * 100 / gross > limit and not has_permission(user, "pos.discount_override"):
            raise HTTPException(403, f"A discount above {limit:g}% needs the pos.discount_override permission")
        net = gross - disc
        tax = net * lc.tax_rate / 100
        out.append((lc, gross, disc, tax, (net + tax).quantize(CENT)))
    return out


def _add_lines(sale: POSSale, priced) -> None:
    for i, (lc, _g, _d, _t, total) in enumerate(priced, start=1):
        sale.lines.append(POSSaleLine(line_no=i, product_id=lc.product_id, qty=lc.qty, unit_price=lc.unit_price,
                                      discount_pct=lc.discount_pct, discount_amount=lc.discount_amount, tax_rate=lc.tax_rate,
                                      line_total=total))


async def _session_cash(db: AsyncSession, session_id) -> Decimal:
    """Cash the drawer should hold beyond the float: cash tenders less change on sales, less cash refunds."""
    sales = POSSale.session_id == session_id
    cash_in = (await db.execute(select(func.coalesce(func.sum(POSPayment.amount), 0)).join(POSSale).where(
        sales, POSSale.status == POSSaleStatus.COMPLETED, POSSale.sale_type == "SALE", POSPayment.method == "CASH"))).scalar()
    change = (await db.execute(select(func.coalesce(func.sum(POSSale.change_given), 0)).where(
        sales, POSSale.status == POSSaleStatus.COMPLETED, POSSale.sale_type == "SALE"))).scalar()
    refunds = (await db.execute(select(func.coalesce(func.sum(POSPayment.amount), 0)).join(POSSale).where(
        sales, POSSale.status == POSSaleStatus.COMPLETED, POSSale.sale_type == "RETURN", POSPayment.method == "CASH"))).scalar()
    return Decimal(str(cash_in)) - Decimal(str(change)) - Decimal(str(refunds))


async def _move_stock(db: AsyncSession, sale: POSSale, lines, user_id, *, restock: bool) -> None:
    """Stock leaves (sale) or comes back (return / void) at the warehouse of the register session the sale was made on."""
    wh = (await db.execute(select(POSSession.warehouse_id).where(POSSession.id == sale.session_id))).scalar()
    if wh is None:
        return
    from app.schemas.inventory import StockEntryRequest, StockIssueRequest
    from app.services import inventory_service as inv
    for line, qty in lines:
        if qty <= 0:
            continue
        if restock:
            await inv.stock_entry(db, StockEntryRequest(product_id=line.product_id, warehouse_id=wh, quantity=qty,
                                                        reference=sale.sale_no, notes="POS return"), user_id)
        else:
            await inv.stock_issue(db, StockIssueRequest(product_id=line.product_id, warehouse_id=wh, quantity=qty,
                                                        reference=sale.sale_no, notes="POS sale"), user_id)


async def _tenders(db: AsyncSession, body: POSSaleCreate, sale_total: Decimal):
    """[(method, amount, reference, mpesa_tx)], amount paid, change, payment method. Change is paid on cash only."""
    if not body.payments:
        if body.payment_method == POSPaymentMethod.SPLIT:
            raise HTTPException(422, "A split payment lists its tenders")
        paid = body.amount_paid
        change = (paid - sale_total) if paid is not None else None
        if change is not None and change < 0:
            raise HTTPException(422, "The tenders do not cover the sale total")
        if change and body.payment_method != POSPaymentMethod.CASH:
            raise HTTPException(422, "Change is paid on cash only")
        rows = [(body.payment_method.value, sale_total, body.mpesa_ref, None)] if sale_total > 0 else []
        return rows, paid, change, body.payment_method
    from app.models.integrations import IntegrationMpesaTransaction, MpesaTxStatus
    rows, paid, non_cash = [], Decimal("0"), Decimal("0")
    for p in body.payments:
        tx, ref = None, p.reference
        if p.method == "MPESA":
            if not p.mpesa_transaction_id:
                raise HTTPException(422, "An M-Pesa tender needs its STK push")
            tx = (await db.execute(select(IntegrationMpesaTransaction).where(
                IntegrationMpesaTransaction.id == p.mpesa_transaction_id).with_for_update())).scalar_one_or_none()
            if tx is None or tx.status != MpesaTxStatus.SUCCESS:
                raise HTTPException(422, "The M-Pesa payment is not confirmed yet")
            if Decimal(tx.amount).quantize(CENT) != p.amount.quantize(CENT):
                raise HTTPException(422, "The M-Pesa payment amount does not match the tender")
            if (await db.execute(select(POSPayment.id).where(POSPayment.mpesa_transaction_id == tx.id))).first():
                raise HTTPException(409, "This M-Pesa payment is already used")
            ref = tx.mpesa_receipt_number or ref
        paid += p.amount
        if p.method != "CASH":
            non_cash += p.amount
        rows.append((p.method, p.amount.quantize(CENT), ref, tx))
    if non_cash > sale_total:
        raise HTTPException(422, "Change is paid on cash only")
    if paid < sale_total:
        raise HTTPException(422, "The tenders do not cover the sale total")
    methods = {r[0] for r in rows}
    method = POSPaymentMethod.SPLIT if len(rows) > 1 else POSPaymentMethod(rows[0][0])
    mpesa_ref = next((r[2] for r in rows if r[0] == "MPESA"), None) if len(methods) == 1 else None
    body.mpesa_ref = body.mpesa_ref or mpesa_ref
    return rows, paid, paid - sale_total, method


@router.post("/sales", response_model=POSSaleRead, status_code=201)
async def create_sale(
    body: POSSaleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session = await _open_session_for(db, current_user)
    held = None
    if body.held_sale_id:
        held = await _held_or_404(db, body.held_sale_id, session)
        prices = {l.product_id: l for l in held.lines}
        if not body.lines:
            from app.schemas.pos import POSSaleLineCreate
            body.lines = [POSSaleLineCreate(product_id=l.product_id, qty=l.qty, unit_price=l.unit_price, discount_pct=l.discount_pct,
                                            discount_amount=l.discount_amount, tax_rate=l.tax_rate) for l in held.lines]
        for lc in body.lines:   # resuming keeps the held price; the cart's discount applies (override rule still checked)
            h = prices.get(lc.product_id)
            if h is not None:
                lc.unit_price = h.unit_price
    if not body.lines:
        raise HTTPException(422, "Sale must have at least one line")

    priced = _priced_lines(body.lines, current_user)
    subtotal = sum((g for _, g, _, _, _ in priced), Decimal("0"))
    disc_total = sum((d for _, _, d, _, _ in priced), Decimal("0"))
    tax_total = sum((t for _, _, _, t, _ in priced), Decimal("0"))
    sale_total = (subtotal - disc_total + tax_total).quantize(CENT)
    rows, paid, change, method = await _tenders(db, body, sale_total)

    sale = POSSale(
        sale_no=await _next_no(db, POSSale.sale_no, "POS"), session_id=session.id, cashier_id=current_user.id, customer_id=body.customer_id,
        payment_method=method, status=POSSaleStatus.COMPLETED, register_id=session.register_id,
        subtotal=subtotal.quantize(CENT), discount_total=disc_total.quantize(CENT), tax_total=tax_total.quantize(CENT),
        sale_total=sale_total, amount_paid=paid, change_given=change.quantize(CENT) if change is not None else None,
        mpesa_ref=body.mpesa_ref, notes=body.notes)
    _add_lines(sale, priced)
    for m, amount, ref, tx in rows:
        sale.payments.append(POSPayment(method=m, amount=amount, reference=ref, mpesa_transaction_id=tx.id if tx else None))
    db.add(sale)
    if held is not None:
        await db.delete(held)   # the held cart became this sale
    await db.flush()
    await _move_stock(db, sale, [(l, Decimal(l.qty)) for l in sale.lines], current_user.id, restock=False)

    session.total_sales = (session.total_sales or Decimal("0")) + sale_total
    session.total_transactions = (session.total_transactions or 0) + 1
    await db.flush()
    await _post_pos_sale_to_gl(db, sale, current_user.id)

    await db.commit()
    return _sale_read(await _get_sale_or_404(db, sale.id))


# ── Hold / resume (suspended carts) ───────────────────────────────────────────

async def _held_or_404(db: AsyncSession, sale_id: uuid.UUID, session: POSSession) -> POSSale:
    held = (await db.execute(select(POSSale).options(selectinload(POSSale.lines)).where(
        POSSale.id == sale_id, POSSale.status == POSSaleStatus.HELD).with_for_update())).scalar_one_or_none()
    if held is None:
        raise HTTPException(404, "Held sale not found")
    if held.register_id != session.register_id:
        raise HTTPException(409, "This sale is held at another register")
    if held.held_until and held.held_until < datetime.now(timezone.utc):
        raise HTTPException(409, "This held sale has expired")
    return held


@router.post("/sales/hold", response_model=POSSaleRead, status_code=201)
async def hold_sale(body: POSHoldCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    session = await _open_session_for(db, current_user)
    if not body.lines:
        raise HTTPException(422, "Sale must have at least one line")
    priced = _priced_lines(body.lines, current_user)
    subtotal = sum((g for _, g, _, _, _ in priced), Decimal("0"))
    disc = sum((d for _, _, d, _, _ in priced), Decimal("0"))
    tax = sum((t for _, _, _, t, _ in priced), Decimal("0"))
    sale = POSSale(sale_no=f"HLD-{date.today():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}", session_id=session.id,
                   cashier_id=current_user.id, customer_id=body.customer_id, status=POSSaleStatus.HELD,
                   register_id=session.register_id, held_until=datetime.now(timezone.utc) + timedelta(hours=settings.POS_HOLD_HOURS),
                   subtotal=subtotal.quantize(CENT), discount_total=disc.quantize(CENT), tax_total=tax.quantize(CENT),
                   sale_total=(subtotal - disc + tax).quantize(CENT), notes=body.notes)
    _add_lines(sale, priced)
    db.add(sale)
    await db.commit()
    return _sale_read(await _get_sale_or_404(db, sale.id))


@router.get("/sales/held", response_model=List[POSSaleRead])
async def list_held(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Carts held at the caller's register that have not expired (any cashier at that register may resume them)."""
    session = await _open_session_for(db, current_user)
    q = (select(POSSale).options(selectinload(POSSale.cashier), selectinload(POSSale.customer), selectinload(POSSale.payments),
                                 selectinload(POSSale.lines).selectinload(POSSaleLine.product))
         .where(POSSale.status == POSSaleStatus.HELD, POSSale.register_id == session.register_id,
                POSSale.held_until > datetime.now(timezone.utc)).order_by(POSSale.created_at))
    return [_sale_read(s) for s in (await db.execute(q)).scalars().all()]


@router.post("/sales/held/{sale_id}/discard", status_code=204)
async def discard_held(sale_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    held = await _held_or_404(db, sale_id, await _open_session_for(db, current_user))
    await db.delete(held)
    await db.commit()


async def release_expired_holds(db: AsyncSession) -> int:
    """Background job (hub tick, once per company): a hold past held_until is released and can no longer be resumed."""
    from sqlalchemy import update
    res = await db.execute(update(POSSale).where(POSSale.status == POSSaleStatus.HELD, POSSale.held_until < datetime.now(timezone.utc))
                           .values(status=POSSaleStatus.RELEASED))
    await db.commit()
    return res.rowcount or 0


# ── Returns ───────────────────────────────────────────────────────────────────

async def _post_pos_return_to_gl(db: AsyncSession, ret: POSSale, user_id):
    """A partial return books the mirror of the POS_SALE rule for the returned amount: revenue and output tax back, till out."""
    from app.models.finance import AccountingPostingRule
    from app.services.sales_service import _post_sales_journal

    rule = (await db.execute(select(AccountingPostingRule).where(
        AccountingPostingRule.source_module == "pos", AccountingPostingRule.source_event == "POS_SALE",
        AccountingPostingRule.is_active.is_(True)).order_by(AccountingPostingRule.priority).limit(1))).scalar_one_or_none()
    total, tax = Decimal(ret.sale_total), Decimal(ret.tax_total or 0)
    if rule is None or total <= 0:
        return None
    return await _post_sales_journal(
        db, source_event="POS_RETURN", source_id=ret.id, source_ref=ret.sale_no, entry_date=date.today(),
        description=f"POS return {ret.sale_no}", amount=total, currency="KES",
        debit_lines=[(rule.credit_account_id, total - tax, "Counter sales returned"),
                     *([(rule.tax_account_id, tax, "Output tax returned")] if tax > 0 else [])],
        credit_lines=[(rule.debit_account_id, total, f"Refund {ret.sale_no}")],
        user_id=user_id, source_module="pos", entry_prefix="AUTO-POSR")


@router.post("/sales/{sale_id}/return", response_model=POSSaleRead, status_code=201)
async def return_sale(sale_id: uuid.UUID, body: POSReturnCreate, db: AsyncSession = Depends(get_db),
                      current_user: User = Depends(require_permission("pos", "void"))):
    """Return lines of a completed sale. Each sold quantity comes back once: a second return of the same lines is 409."""
    session = await _open_session_for(db, current_user)
    orig = (await db.execute(select(POSSale).options(selectinload(POSSale.lines)).where(POSSale.id == sale_id)
                             .with_for_update())).scalar_one_or_none()
    if orig is None:
        raise HTTPException(404, "Sale not found")
    if orig.status != POSSaleStatus.COMPLETED or orig.sale_type != "SALE":
        raise HTTPException(422, "Only a completed sale can be returned")
    by_id = {l.id: l for l in orig.lines}
    if body.lines is None:
        wanted = [(l, Decimal(l.qty) - Decimal(l.returned_qty or 0)) for l in orig.lines]
        wanted = [(l, q) for l, q in wanted if q > 0]
        if not wanted:
            raise HTTPException(409, "This sale was already returned")
    else:
        wanted = []
        for rl in body.lines:
            line = by_id.get(rl.line_id)
            if line is None:
                raise HTTPException(422, "The line is not part of this sale")
            if rl.qty > Decimal(line.qty) - Decimal(line.returned_qty or 0):
                raise HTTPException(409, f"Line {line.line_no} was already returned")
            wanted.append((line, rl.qty))
    full = all(Decimal(l.returned_qty or 0) == 0 for l in orig.lines) and \
        sorted((l.id, q) for l, q in wanted) == sorted((l.id, Decimal(l.qty)) for l in orig.lines)

    ret = POSSale(sale_no=f"RET-{date.today():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}", session_id=session.id,
                  cashier_id=current_user.id, customer_id=orig.customer_id, sale_type="RETURN", original_sale_id=orig.id,
                  payment_method=POSPaymentMethod(body.refund_method), status=POSSaleStatus.COMPLETED, register_id=session.register_id,
                  notes=body.notes)
    sub = disc = tax = Decimal("0")
    for i, (line, q) in enumerate(wanted, start=1):
        ratio = q / Decimal(line.qty)
        gross = Decimal(line.unit_price) * q
        d = (Decimal(line.unit_price) * Decimal(line.qty) * Decimal(line.discount_pct) / 100 + Decimal(line.discount_amount or 0)) * ratio
        t = (gross - d) * Decimal(line.tax_rate) / 100
        sub, disc, tax = sub + gross, disc + d, tax + t
        ret.lines.append(POSSaleLine(line_no=i, product_id=line.product_id, qty=q, unit_price=line.unit_price,
                                     discount_pct=line.discount_pct, discount_amount=(Decimal(line.discount_amount or 0) * ratio).quantize(CENT),
                                     tax_rate=line.tax_rate, line_total=(gross - d + t).quantize(CENT), original_line_id=line.id))
        line.returned_qty = Decimal(line.returned_qty or 0) + q
    ret.subtotal, ret.discount_total, ret.tax_total = sub.quantize(CENT), disc.quantize(CENT), tax.quantize(CENT)
    ret.sale_total = (sub - disc + tax).quantize(CENT)
    if full:   # the whole sale came back: its own ledger entry is reversed exactly
        ret.sale_total, ret.tax_total = Decimal(orig.sale_total), Decimal(orig.tax_total)
    ret.amount_paid = ret.sale_total
    ret.payments.append(POSPayment(method=body.refund_method, amount=ret.sale_total))
    db.add(ret)
    await db.flush()
    if full:
        await _reverse_pos_sale_in_gl(db, orig, current_user.id)
    else:
        await _post_pos_return_to_gl(db, ret, current_user.id)
    await _move_stock(db, orig, wanted, current_user.id, restock=True)
    await db.commit()
    return _sale_read(await _get_sale_or_404(db, ret.id))


# ── M-Pesa tender (STK push) and scanning ─────────────────────────────────────

@router.post("/mpesa/stk", status_code=201)
async def mpesa_stk(body: POSStkIn, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Prompt the customer's phone for the M-Pesa part of a tender; the sale accepts it once the callback marks it SUCCESS."""
    from app.services import mpesa_daraja_service as daraja
    session = await _open_session_for(db, current_user)
    tx = await daraja.initiate_payment(db, body.phone, body.amount, f"{session.session_no}-{uuid.uuid4().hex[:6]}",
                                       related_entity_type="pos_session", related_entity_id=str(session.id), user_id=current_user.id)
    await db.commit()
    return {"id": str(tx.id), "status": tx.status.value, "amount": str(tx.amount)}


@router.get("/mpesa/{tx_id}")
async def mpesa_status(tx_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.integrations import IntegrationMpesaTransaction
    tx = await db.get(IntegrationMpesaTransaction, tx_id)
    if tx is None or tx.related_entity_type != "pos_session":
        raise HTTPException(404, "M-Pesa payment not found")
    return {"id": str(tx.id), "status": tx.status.value, "amount": str(tx.amount), "receipt": tx.mpesa_receipt_number}


_VAT = {"A": Decimal("0"), "B": Decimal("16"), "C": Decimal("0"), "D": Decimal("0"), "E": Decimal("8")}   # KRA eTIMS tax types


@router.get("/scan", response_model=POSScanRead)
async def scan(code: str = Query(min_length=1, max_length=200), db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Barcode-first register: exact barcode or SKU, else a GS1 string ((01) GTIN with optional (10) lot / (17) expiry)."""
    from app.models.gs1 import ProductGS1Config
    from app.models.master import Product
    from app.services.gs1_service import parse_gs1_string
    code = code.strip()
    product = (await db.execute(select(Product).where((Product.barcode == code) | (Product.sku == code)).limit(1))).scalar_one_or_none()
    ai: dict = {}
    if product is None:
        ai = parse_gs1_string(code) if (code.startswith("(") or code.startswith("01") or "\x1d" in code) else {}
        gtin = ai.get("01") or (code if code.isdigit() and len(code) in (8, 12, 13, 14) else None)
        if gtin:
            g14 = gtin.zfill(14)
            product = (await db.execute(select(Product).join(ProductGS1Config, ProductGS1Config.product_id == Product.id).where(
                ProductGS1Config.gtin.in_([g14, g14.lstrip("0"), g14[1:]])).limit(1))).scalar_one_or_none() or \
                (await db.execute(select(Product).where(Product.barcode.in_([g14, g14[1:], gtin])).limit(1))).scalar_one_or_none()
    if product is None:
        raise HTTPException(404, "No product matches this barcode")
    exp = ai.get("17")
    return POSScanRead(product_id=product.id, name=product.name, sku=product.sku, unit_price=Decimal(product.selling_price or 0),
                       tax_rate=_VAT.get(product.etims_tax_type or "B", Decimal("16")), lot_number=ai.get("10"),
                       expiry=f"20{exp[:2]}-{exp[2:4]}-{exp[4:6]}" if exp and len(exp) == 6 else None)


@router.get("/sales", response_model=List[POSSaleRead])
async def list_sales(skip: int = 0, limit: int = Query(100, le=500), db: AsyncSession = Depends(get_db),
                     _: User = Depends(get_current_user)):
    """Sales history (newest first) for the POS Sales tab."""
    q = (select(POSSale)
         .options(selectinload(POSSale.cashier), selectinload(POSSale.customer), selectinload(POSSale.payments),
                  selectinload(POSSale.lines).selectinload(POSSaleLine.product))
         .where(POSSale.status.notin_([POSSaleStatus.HELD, POSSaleStatus.RELEASED]))
         .order_by(POSSale.created_at.desc()).offset(skip).limit(limit))
    return [_sale_read(s) for s in (await db.execute(q)).scalars().all()]


@router.get("/sales/{sale_id}", response_model=POSSaleRead)
async def get_sale(sale_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return _sale_read(await _get_sale_or_404(db, sale_id))


@router.post("/sales/{sale_id}/void", response_model=POSSaleRead)
async def void_sale(sale_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                    current_user: User = Depends(require_permission("pos", "void"))):
    s = await _get_sale_or_404(db, sale_id)
    if s.status == POSSaleStatus.VOIDED:
        raise HTTPException(422, "Sale already voided")
    if s.status != POSSaleStatus.COMPLETED or s.sale_type != "SALE":
        raise HTTPException(422, "Only a completed sale can be voided")
    if any(Decimal(l.returned_qty or 0) > 0 for l in s.lines):
        raise HTTPException(409, "A sale with returns cannot be voided")
    s.status = POSSaleStatus.VOIDED
    await _reverse_pos_sale_in_gl(db, s, current_user.id)
    await _move_stock(db, s, [(l, Decimal(l.qty)) for l in s.lines], current_user.id, restock=True)

    # Reverse session totals
    sess = await _get_session_or_404(db, s.session_id)
    sess.total_sales = max(Decimal("0"), (sess.total_sales or Decimal("0")) - s.sale_total)
    sess.total_transactions = max(0, (sess.total_transactions or 1) - 1)

    await db.commit()
    return _sale_read(await _get_sale_or_404(db, sale_id))


# ── Dashboard ─────────────────────────────────────────────────────────────────

@router.get("/dashboard", response_model=POSDashboard)
async def pos_dashboard(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    today = date.today()

    def today_filter(q):
        return q.where(
            cast(POSSale.created_at, Date) == today,
            POSSale.status == POSSaleStatus.COMPLETED,
        )

    count_r = await db.execute(today_filter(select(func.count(POSSale.id))))
    total_r = await db.execute(today_filter(select(func.coalesce(func.sum(POSSale.sale_total), 0))))
    cash_r  = await db.execute(today_filter(select(func.coalesce(func.sum(POSSale.sale_total), 0))
                                            .where(POSSale.payment_method == POSPaymentMethod.CASH)))
    mpesa_r = await db.execute(today_filter(select(func.coalesce(func.sum(POSSale.sale_total), 0))
                                            .where(POSSale.payment_method == POSPaymentMethod.MPESA)))
    card_r  = await db.execute(today_filter(select(func.coalesce(func.sum(POSSale.sale_total), 0))
                                            .where(POSSale.payment_method == POSPaymentMethod.CARD)))

    cnt     = count_r.scalar() or 0
    total   = Decimal(str(total_r.scalar() or 0))
    cash    = Decimal(str(cash_r.scalar()  or 0))
    mpesa   = Decimal(str(mpesa_r.scalar() or 0))
    card    = Decimal(str(card_r.scalar()  or 0))

    open_r  = await db.execute(select(func.count(POSSession.id)).where(POSSession.status == POSSessionStatus.OPEN))
    open_cnt = open_r.scalar() or 0

    avg = (total / cnt).quantize(Decimal("0.01")) if cnt > 0 else None

    return POSDashboard(
        today_sales_count=cnt,
        today_sales_total=total,
        today_cash_total=cash,
        today_mpesa_total=mpesa,
        today_card_total=card,
        open_sessions=open_cnt,
        avg_basket_value=avg,
    )
