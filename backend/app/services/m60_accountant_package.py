"""M60.G4 accountant package: one export bundle of what an external accountant needs, by hand or on a schedule.

Datasets (read-only queries on posted finance data; nothing is changed, drafts are left out):
  invoices            issued sales invoices of the period
  receipts            customer payments of the period (against invoices)
  purchases           supplier invoices of the period
  supplier_payments   payments to suppliers of the period
  customer_balances   open balance per customer and currency at the end of the period
  supplier_balances   open balance per supplier and currency at the end of the period
  gl_journal          posted (and reversed) journal entries of the period, one row per line with the account code

Formats: one Excel workbook (a Summary sheet with row counts and totals plus one sheet per dataset) or a zip of CSV files with a
manifest. The accountant's own software is not known yet, so the column set is the plain standard one; a mapping to a specific
package (column renames) can be added later without changing the data.
Delivery: e-mail attachment (the ERP's mailer) and/or an SFTP channel (m60_sync_channels). Everything is tenant-scoped (RLS)."""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import m60_sync_channels as ch

MAX_ROWS = 200_000
PERIODS = ("previous_month", "previous_week", "yesterday", "month_to_date", "year_to_date")
FREQUENCIES = ("manual", "daily", "weekly", "monthly")
FORMATS = ("xlsx", "zip")
DATASET_COLUMNS: dict[str, list[str]] = {
    # The standard Kenya accountant set (default column mapping; headers can be renamed per package, see clean_delivery column_map)
    "general_ledger_journal": ["date", "journal_no", "document_type", "document_no", "account_code", "account_name", "description", "debit_kes", "credit_kes",
                               "currency", "fx_rate", "amount_fcy", "cost_centre", "branch", "reference", "posted_by"],
    "sales_invoices": ["invoice_date", "invoice_no", "etims_cu_invoice_no", "customer_code", "customer_name", "customer_kra_pin", "net_kes", "vat_rate", "vat_kes",
                       "total_kes", "currency", "fx_rate", "due_date", "payment_status", "sales_order_no", "branch"],
    "purchase_invoices": ["invoice_date", "supplier_invoice_no", "internal_no", "supplier_code", "supplier_name", "supplier_kra_pin", "net_kes", "vat_rate", "vat_kes",
                          "withholding_tax_kes", "total_kes", "currency", "fx_rate", "due_date", "purchase_order_no", "payment_status"],
    "receipts_payments": ["date", "receipt_or_payment_no", "direction", "party_code", "party_name", "method", "mpesa_receipt_no", "bank_reference", "amount_kes",
                          "currency", "allocated_invoice_nos"],
    "vat_summary": ["period", "output_vat_standard", "output_vat_zero_rated", "output_vat_exempt", "input_vat", "withholding_vat_credits", "net_vat_payable"],
    "trial_balance": ["account_code", "account_name", "opening_debit", "opening_credit", "period_debit", "period_credit", "closing_debit", "closing_credit"],
    # Plain document-level datasets
    "invoices": ["invoice_no", "invoice_date", "due_date", "customer_code", "customer_name", "customer_tax_id", "status", "currency",
                 "subtotal", "tax_amount", "total_amount", "paid_amount", "balance"],
    "receipts": ["payment_date", "invoice_no", "customer_code", "customer_name", "currency", "amount", "method", "reference"],
    "purchases": ["invoice_no", "invoice_date", "due_date", "supplier_code", "supplier_name", "supplier_tax_id", "status", "currency",
                  "subtotal", "tax_amount", "total_amount", "paid_amount", "balance"],
    "supplier_payments": ["payment_date", "invoice_no", "supplier_code", "supplier_name", "currency", "amount", "method", "reference"],
    "customer_balances": ["as_of", "customer_code", "customer_name", "currency", "invoiced", "paid", "balance"],
    "supplier_balances": ["as_of", "supplier_code", "supplier_name", "currency", "invoiced", "paid", "balance"],
    "gl_journal": ["entry_no", "entry_date", "description", "source_module", "source_ref", "status", "account_code", "account_name",
                   "line_description", "debit", "credit", "currency"],
}
MONEY = {"debit_kes", "credit_kes", "amount_fcy", "net_kes", "vat_kes", "total_kes", "withholding_tax_kes", "amount_kes", "output_vat_standard",
         "output_vat_zero_rated", "output_vat_exempt", "input_vat", "withholding_vat_credits", "net_vat_payable", "opening_debit", "opening_credit",
         "period_debit", "period_credit", "closing_debit", "closing_credit",
         "subtotal", "tax_amount", "total_amount", "paid_amount", "balance", "amount", "invoiced", "paid", "debit", "credit"}


class PackageError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def period_dates(period: str, today: Optional[date] = None) -> tuple[date, date]:
    t = today or datetime.now(timezone.utc).date()
    if period == "previous_month":
        end = t.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if period == "previous_week":
        start = t - timedelta(days=t.weekday() + 7)
        return start, start + timedelta(days=6)
    if period == "yesterday":
        return t - timedelta(days=1), t - timedelta(days=1)
    if period == "month_to_date":
        return t.replace(day=1), t
    if period == "year_to_date":
        return t.replace(month=1, day=1), t
    raise PackageError(422, f"Period must be one of {', '.join(PERIODS)}.")


def next_run(frequency: str, after: Optional[datetime] = None) -> Optional[datetime]:
    n = after or datetime.now(timezone.utc)
    if frequency == "daily":
        return (n + timedelta(days=1)).replace(hour=2, minute=0, second=0, microsecond=0)
    if frequency == "weekly":
        return (n + timedelta(days=(7 - n.weekday()) % 7 or 7)).replace(hour=2, minute=0, second=0, microsecond=0)   # next Monday 02:00 UTC
    if frequency == "monthly":
        first = (n.replace(day=1) + timedelta(days=32)).replace(day=1)
        return first.replace(hour=2, minute=0, second=0, microsecond=0)
    return None


def _d(v: Any) -> Any:
    v = getattr(v, "value", v)
    return v.isoformat() if isinstance(v, (date, datetime)) else v


# ── dataset queries ──────────────────────────────────────────────────────────

async def _invoices(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.sales import Customer, Invoice, InvoiceStatus
    q = (select(Invoice, Customer.code, Customer.name, Customer.tax_id).join(Customer, Customer.id == Invoice.customer_id)
         .where(Invoice.invoice_date >= a, Invoice.invoice_date <= b, Invoice.status != InvoiceStatus.DRAFT)
         .order_by(Invoice.invoice_date, Invoice.invoice_no).limit(MAX_ROWS))
    return [{"invoice_no": i.invoice_no, "invoice_date": i.invoice_date, "due_date": i.due_date, "customer_code": c, "customer_name": n,
             "customer_tax_id": t, "status": _d(i.status), "currency": i.currency, "subtotal": i.subtotal, "tax_amount": i.tax_amount,
             "total_amount": i.total_amount, "paid_amount": i.paid_amount, "balance": i.total_amount - i.paid_amount}
            for i, c, n, t in (await db.execute(q)).all()]


async def _receipts(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.sales import Customer, Invoice, Payment
    q = (select(Payment, Invoice.invoice_no, Invoice.currency, Customer.code, Customer.name).join(Invoice, Invoice.id == Payment.invoice_id)
         .join(Customer, Customer.id == Invoice.customer_id).where(Payment.payment_date >= a, Payment.payment_date <= b)
         .order_by(Payment.payment_date, Invoice.invoice_no).limit(MAX_ROWS))
    return [{"payment_date": p.payment_date, "invoice_no": no, "customer_code": c, "customer_name": n, "currency": cur, "amount": p.amount,
             "method": p.method, "reference": p.reference} for p, no, cur, c, n in (await db.execute(q)).all()]


async def _purchases(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.finance import PurchaseInvoice, PurchaseInvoiceStatus
    from app.models.master import Supplier
    q = (select(PurchaseInvoice, Supplier.code, Supplier.name, Supplier.tax_id).join(Supplier, Supplier.id == PurchaseInvoice.supplier_id)
         .where(PurchaseInvoice.invoice_date >= a, PurchaseInvoice.invoice_date <= b, PurchaseInvoice.status != PurchaseInvoiceStatus.DRAFT)
         .order_by(PurchaseInvoice.invoice_date, PurchaseInvoice.invoice_no).limit(MAX_ROWS))
    return [{"invoice_no": i.invoice_no, "invoice_date": i.invoice_date, "due_date": i.due_date, "supplier_code": c, "supplier_name": n,
             "supplier_tax_id": t, "status": _d(i.status), "currency": i.currency, "subtotal": i.subtotal, "tax_amount": i.tax_amount,
             "total_amount": i.total_amount, "paid_amount": i.paid_amount, "balance": i.total_amount - i.paid_amount}
            for i, c, n, t in (await db.execute(q)).all()]


async def _supplier_payments(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.finance import PurchaseInvoice, PurchasePayment
    from app.models.master import Supplier
    q = (select(PurchasePayment, PurchaseInvoice.invoice_no, PurchaseInvoice.currency, Supplier.code, Supplier.name)
         .join(PurchaseInvoice, PurchaseInvoice.id == PurchasePayment.invoice_id).join(Supplier, Supplier.id == PurchaseInvoice.supplier_id)
         .where(PurchasePayment.payment_date >= a, PurchasePayment.payment_date <= b)
         .order_by(PurchasePayment.payment_date, PurchaseInvoice.invoice_no).limit(MAX_ROWS))
    return [{"payment_date": p.payment_date, "invoice_no": no, "supplier_code": c, "supplier_name": n, "currency": cur, "amount": p.amount,
             "method": p.method, "reference": p.reference} for p, no, cur, c, n in (await db.execute(q)).all()]


async def _customer_balances(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.sales import Customer, Invoice, InvoiceStatus, Payment
    inv = (select(Invoice.customer_id, Invoice.currency, func.sum(Invoice.total_amount).label("t")).where(
        Invoice.invoice_date <= b, Invoice.status.notin_([InvoiceStatus.DRAFT, InvoiceStatus.CANCELLED])).group_by(Invoice.customer_id, Invoice.currency))
    pay = (select(Invoice.customer_id, Invoice.currency, func.sum(Payment.amount).label("p")).join(Invoice, Invoice.id == Payment.invoice_id)
           .where(Payment.payment_date <= b, Invoice.status.notin_([InvoiceStatus.DRAFT, InvoiceStatus.CANCELLED])).group_by(Invoice.customer_id, Invoice.currency))
    paid = {(c, cur): p for c, cur, p in (await db.execute(pay)).all()}
    names = {i: (c, n) for i, c, n in (await db.execute(select(Customer.id, Customer.code, Customer.name))).all()}
    out = []
    for cid, cur, t in (await db.execute(inv)).all():
        p = paid.get((cid, cur), Decimal("0"))
        if t - p != 0 or t:
            code, name = names.get(cid, ("", ""))
            out.append({"as_of": b, "customer_code": code, "customer_name": name, "currency": cur, "invoiced": t, "paid": p, "balance": t - p})
    return sorted(out, key=lambda r: (r["customer_code"], r["currency"]))[:MAX_ROWS]


async def _supplier_balances(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.finance import PurchaseInvoice, PurchaseInvoiceStatus, PurchasePayment
    from app.models.master import Supplier
    bad = [PurchaseInvoiceStatus.DRAFT, PurchaseInvoiceStatus.CANCELLED]
    inv = (select(PurchaseInvoice.supplier_id, PurchaseInvoice.currency, func.sum(PurchaseInvoice.total_amount).label("t")).where(
        PurchaseInvoice.invoice_date <= b, PurchaseInvoice.status.notin_(bad)).group_by(PurchaseInvoice.supplier_id, PurchaseInvoice.currency))
    pay = (select(PurchaseInvoice.supplier_id, PurchaseInvoice.currency, func.sum(PurchasePayment.amount)).join(PurchaseInvoice, PurchaseInvoice.id == PurchasePayment.invoice_id)
           .where(PurchasePayment.payment_date <= b, PurchaseInvoice.status.notin_(bad)).group_by(PurchaseInvoice.supplier_id, PurchaseInvoice.currency))
    paid = {(s, cur): p for s, cur, p in (await db.execute(pay)).all()}
    names = {i: (c, n) for i, c, n in (await db.execute(select(Supplier.id, Supplier.code, Supplier.name))).all()}
    out = []
    for sid, cur, t in (await db.execute(inv)).all():
        p = paid.get((sid, cur), Decimal("0"))
        code, name = names.get(sid, ("", ""))
        out.append({"as_of": b, "supplier_code": code, "supplier_name": name, "currency": cur, "invoiced": t, "paid": p, "balance": t - p})
    return sorted(out, key=lambda r: (r["supplier_code"], r["currency"]))[:MAX_ROWS]


async def _gl_journal(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.finance import ChartOfAccount, JournalEntry, JournalLine, JournalStatus
    q = (select(JournalEntry, JournalLine, ChartOfAccount.code, ChartOfAccount.name).join(JournalLine, JournalLine.entry_id == JournalEntry.id)
         .join(ChartOfAccount, ChartOfAccount.id == JournalLine.account_id)
         .where(JournalEntry.entry_date >= a, JournalEntry.entry_date <= b, JournalEntry.status.in_([JournalStatus.POSTED, JournalStatus.REVERSED]))
         .order_by(JournalEntry.entry_date, JournalEntry.entry_no, JournalLine.id).limit(MAX_ROWS))
    return [{"entry_no": e.entry_no, "entry_date": e.entry_date, "description": e.description, "source_module": e.source_module,
             "source_ref": e.source_ref, "status": _d(e.status), "account_code": ac, "account_name": an, "line_description": ln.description,
             "debit": ln.debit, "credit": ln.credit, "currency": ln.currency} for e, ln, ac, an in (await db.execute(q)).all()]


# ── Kenya accountant datasets (the standard package: GL journal, sales/purchase invoices, receipts+payments, VAT3 summary, trial balance) ─────

KES = "KES"
_CENT = Decimal("0.01")


class _Fx:
    """KES rate per currency and date from exchange_rates (the latest rate on or before the date). KES is 1; no rate -> None."""

    def __init__(self, rates: dict[str, list[tuple[date, Decimal]]]):
        self.rates = rates

    @classmethod
    async def load(cls, db: AsyncSession) -> "_Fx":
        from app.models.finance import ExchangeRate
        rates: dict[str, list[tuple[date, Decimal]]] = {}
        for cur, d, r in (await db.execute(select(ExchangeRate.currency, ExchangeRate.rate_date, ExchangeRate.rate_to_kes).order_by(ExchangeRate.rate_date))).all():
            rates.setdefault((cur or "").upper(), []).append((d, Decimal(str(r))))
        return cls(rates)

    def rate(self, currency: Optional[str], on: date, pinned: Optional[Decimal] = None) -> Optional[Decimal]:
        cur = (currency or KES).upper()
        if cur == KES:
            return Decimal("1")
        if pinned is not None and Decimal(str(pinned)) > 0:
            return Decimal(str(pinned))
        best = None
        for d, r in self.rates.get(cur, []):
            if d <= on:
                best = r
        return best


def _kes(amount: Any, fx: Optional[Decimal]) -> Optional[Decimal]:
    if amount is None or fx is None:
        return None
    a = Decimal(str(amount))
    return a if fx == 1 else (a * fx).quantize(_CENT)


def _pay_status(status: Any, total: Decimal, paid: Decimal) -> str:
    s = str(_d(status) or "")
    if s == "CANCELLED":
        return "CANCELLED"
    if total > 0 and paid >= total:
        return "PAID"
    if paid > 0:
        return "PARTIAL"
    return "OVERDUE" if s == "OVERDUE" else "UNPAID"


def _vat_rate(net: Any, vat: Any) -> Decimal:
    n = Decimal(str(net or 0))
    return (Decimal(str(vat or 0)) / n * 100).quantize(_CENT) if n else Decimal("0.00")


def _method(m: Optional[str]) -> str:
    u = (m or "").strip().upper().replace("-", "").replace("_", "")
    return {"MPESA": "MPESA", "MOBILE": "MPESA", "BANK": "BANK", "TRANSFER": "BANK", "EFT": "BANK", "CHEQUE": "BANK", "CASH": "CASH", "CARD": "CARD"}.get(u, u or "CASH")


async def _general_ledger_journal(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.company import Branch
    from app.models.dimensions import CostCenter
    from app.models.finance import ChartOfAccount, JournalEntry, JournalLine, JournalStatus
    from app.models.user import User
    fx = await _Fx.load(db)
    q = (select(JournalEntry, JournalLine, ChartOfAccount.code, ChartOfAccount.name, CostCenter.cost_center_code, Branch.branch_code, User.username)
         .join(JournalLine, JournalLine.entry_id == JournalEntry.id).join(ChartOfAccount, ChartOfAccount.id == JournalLine.account_id)
         .outerjoin(CostCenter, CostCenter.id == JournalEntry.cost_center_id).outerjoin(Branch, Branch.id == JournalEntry.branch_id)
         .outerjoin(User, User.id == func.coalesce(JournalEntry.posted_by_id, JournalEntry.created_by_id))
         .where(JournalEntry.entry_date >= a, JournalEntry.entry_date <= b, JournalEntry.status.in_([JournalStatus.POSTED, JournalStatus.REVERSED]))
         .order_by(JournalEntry.entry_date, JournalEntry.entry_no, JournalLine.id).limit(MAX_ROWS))
    out = []
    for e, ln, ac, an, cc, br, usr in (await db.execute(q)).all():
        cur = (ln.currency or KES).upper()
        rate = fx.rate(cur, e.entry_date)
        fcy = None
        if cur != KES and rate:
            fcy = ((ln.debit or 0) + (ln.credit or 0)) / rate
        out.append({"date": e.entry_date, "journal_no": e.entry_no, "document_type": e.source_event or e.source_module or "MANUAL", "document_no": e.source_ref,
                    "account_code": ac, "account_name": an, "description": ln.description or e.description, "debit_kes": ln.debit, "credit_kes": ln.credit,
                    "currency": cur, "fx_rate": rate, "amount_fcy": fcy.quantize(_CENT) if fcy is not None else None, "cost_centre": cc, "branch": br,
                    "reference": e.source_ref, "posted_by": usr})
    return out


async def _sales_invoices(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.company import Branch
    from app.models.master import Product
    from app.models.sales import Customer, Invoice, InvoiceLine, InvoiceStatus, SalesOrder
    from app.models.tax_regulatory import ETimsSubmission
    fx = await _Fx.load(db)
    q = (select(Invoice, Customer.code, Customer.name, Customer.tax_id, SalesOrder.order_no, Branch.branch_code, ETimsSubmission.control_unit_invoice_no)
         .join(Customer, Customer.id == Invoice.customer_id).join(SalesOrder, SalesOrder.id == Invoice.so_id)
         .outerjoin(Branch, Branch.id == SalesOrder.branch_id).outerjoin(ETimsSubmission, ETimsSubmission.invoice_id == Invoice.id)
         .where(Invoice.invoice_date >= a, Invoice.invoice_date <= b, Invoice.status.notin_([InvoiceStatus.DRAFT, InvoiceStatus.CANCELLED]))
         .order_by(Invoice.invoice_date, Invoice.invoice_no).limit(MAX_ROWS))
    res = (await db.execute(q)).all()
    ids = [r[0].id for r in res]
    exempt_only: dict = {}
    if ids:
        for iid, tt in (await db.execute(select(InvoiceLine.invoice_id, Product.etims_tax_type).join(Product, Product.id == InvoiceLine.product_id)
                                         .where(InvoiceLine.invoice_id.in_(ids)))).all():
            exempt_only[iid] = exempt_only.get(iid, True) and (tt or "").upper() == "A"
    out = []
    for i, c, n, pin, so_no, br, cu in res:
        r = fx.rate(i.currency, i.invoice_date)
        vat = Decimal(str(i.tax_amount or 0))
        cls = "STANDARD" if vat > 0 else ("EXEMPT" if exempt_only.get(i.id) else "ZERO_RATED")
        out.append({"invoice_date": i.invoice_date, "invoice_no": i.invoice_no, "etims_cu_invoice_no": cu, "customer_code": c, "customer_name": n,
                    "customer_kra_pin": pin, "net_kes": _kes(i.subtotal, r), "vat_rate": _vat_rate(i.subtotal, i.tax_amount), "vat_kes": _kes(i.tax_amount, r),
                    "total_kes": _kes(i.total_amount, r), "currency": i.currency, "fx_rate": r, "due_date": i.due_date,
                    "payment_status": _pay_status(i.status, i.total_amount, i.paid_amount), "sales_order_no": so_no, "branch": br, "_tax_class": cls})
    return out


async def _purchase_invoices(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.finance import PurchaseInvoice, PurchaseInvoiceStatus
    from app.models.master import Supplier
    from app.models.procurement import PurchaseOrder
    from app.models.tax_regulatory import WithholdingTaxRecord
    fx = await _Fx.load(db)
    q = (select(PurchaseInvoice, Supplier.code, Supplier.name, Supplier.tax_id, PurchaseOrder.po_no, PurchaseOrder.exchange_rate)
         .join(Supplier, Supplier.id == PurchaseInvoice.supplier_id).outerjoin(PurchaseOrder, PurchaseOrder.id == PurchaseInvoice.po_id)
         .where(PurchaseInvoice.invoice_date >= a, PurchaseInvoice.invoice_date <= b,
                PurchaseInvoice.status.notin_([PurchaseInvoiceStatus.DRAFT, PurchaseInvoiceStatus.CANCELLED]))
         .order_by(PurchaseInvoice.invoice_date, PurchaseInvoice.invoice_no).limit(MAX_ROWS))
    res = (await db.execute(q)).all()
    wht: dict = {}
    ids = [r[0].id for r in res]
    if ids:
        for iid, amt in (await db.execute(select(WithholdingTaxRecord.invoice_id, func.sum(WithholdingTaxRecord.wht_amount)).where(
                WithholdingTaxRecord.invoice_id.in_(ids), WithholdingTaxRecord.direction == "DEDUCTED", WithholdingTaxRecord.entity_type == "SUPPLIER")
                .group_by(WithholdingTaxRecord.invoice_id))).all():
            wht[iid] = Decimal(str(amt or 0))
    out = []
    for i, c, n, pin, po_no, po_rate in res:
        r = fx.rate(i.currency, i.invoice_date, po_rate if i.po_id else None)
        out.append({"invoice_date": i.invoice_date, "supplier_invoice_no": i.invoice_no, "internal_no": i.invoice_no, "supplier_code": c, "supplier_name": n,
                    "supplier_kra_pin": pin, "net_kes": _kes(i.subtotal, r), "vat_rate": _vat_rate(i.subtotal, i.tax_amount), "vat_kes": _kes(i.tax_amount, r),
                    "withholding_tax_kes": _kes(wht.get(i.id, Decimal("0")), r), "total_kes": _kes(i.total_amount, r), "currency": i.currency, "fx_rate": r,
                    "due_date": i.due_date, "purchase_order_no": po_no, "payment_status": _pay_status(i.status, i.total_amount, i.paid_amount)})
    return out


async def _receipts_payments(db: AsyncSession, a: date, b: date) -> list[dict]:
    from app.models.finance import PurchaseInvoice, PurchasePayment
    from app.models.master import Supplier
    from app.models.sales import Customer, Invoice, Payment
    fx = await _Fx.load(db)
    rows: list[dict] = []

    def row(kind, p, inv_no, cur, code, name, inv_date):
        m = _method(p.method)
        ref = p.reference or None
        r = fx.rate(cur, p.payment_date)
        return {"date": p.payment_date, "receipt_or_payment_no": f"{'RCT' if kind == 'RECEIPT' else 'PAY'}-{str(p.id).split('-')[0].upper()}", "direction": kind,
                "party_code": code, "party_name": name, "method": m, "mpesa_receipt_no": ref if m == "MPESA" else None, "bank_reference": ref if m == "BANK" else None,
                "amount_kes": _kes(p.amount, r), "currency": cur, "allocated_invoice_nos": inv_no}
    q = (select(Payment, Invoice.invoice_no, Invoice.currency, Customer.code, Customer.name, Invoice.invoice_date).join(Invoice, Invoice.id == Payment.invoice_id)
         .join(Customer, Customer.id == Invoice.customer_id).where(Payment.payment_date >= a, Payment.payment_date <= b)
         .order_by(Payment.payment_date, Payment.id).limit(MAX_ROWS))
    rows += [row("RECEIPT", *t) for t in (await db.execute(q)).all()]
    q = (select(PurchasePayment, PurchaseInvoice.invoice_no, PurchaseInvoice.currency, Supplier.code, Supplier.name, PurchaseInvoice.invoice_date)
         .join(PurchaseInvoice, PurchaseInvoice.id == PurchasePayment.invoice_id).join(Supplier, Supplier.id == PurchaseInvoice.supplier_id)
         .where(PurchasePayment.payment_date >= a, PurchasePayment.payment_date <= b).order_by(PurchasePayment.payment_date, PurchasePayment.id).limit(MAX_ROWS))
    rows += [row("PAYMENT", *t) for t in (await db.execute(q)).all()]
    return sorted(rows, key=lambda r: (r["date"], r["receipt_or_payment_no"]))[:MAX_ROWS]


async def _vat_summary(db: AsyncSession, a: date, b: date) -> list[dict]:
    """iTax VAT3 shape, built from the very same rows as sales_invoices and purchase_invoices (so the totals always reconcile).
    Output VAT standard = VAT on invoices that carry VAT; zero-rated / exempt = the net sales value of invoices without VAT (exempt when
    every line's product is eTIMS tax type A). Withholding VAT credits: the ERP records income-tax withholding only, so the column stays empty."""
    sales, purchases = await _sales_invoices(db, a, b), await _purchase_invoices(db, a, b)
    z = Decimal("0")
    std = sum((r["vat_kes"] or z for r in sales if r["_tax_class"] == "STANDARD"), z)
    zero = sum((r["net_kes"] or z for r in sales if r["_tax_class"] == "ZERO_RATED"), z)
    exe = sum((r["net_kes"] or z for r in sales if r["_tax_class"] == "EXEMPT"), z)
    inp = sum((r["vat_kes"] or z for r in purchases), z)
    return [{"period": a.strftime("%Y-%m") if (a.year, a.month) == (b.year, b.month) else f"{a}..{b}", "output_vat_standard": std, "output_vat_zero_rated": zero,
             "output_vat_exempt": exe, "input_vat": inp, "withholding_vat_credits": None, "net_vat_payable": std - inp}]


async def _trial_balance(db: AsyncSession, a: date, b: date) -> list[dict]:
    from sqlalchemy import case
    from app.models.finance import ChartOfAccount, JournalEntry, JournalLine, JournalStatus
    z = Decimal("0")

    def s(col, cond):
        return func.coalesce(func.sum(case((cond, col), else_=0)), 0)
    before, within = JournalEntry.entry_date < a, (JournalEntry.entry_date >= a) & (JournalEntry.entry_date <= b)
    q = (select(ChartOfAccount.code, ChartOfAccount.name, s(JournalLine.debit, before), s(JournalLine.credit, before), s(JournalLine.debit, within), s(JournalLine.credit, within))
         .select_from(JournalLine).join(JournalEntry, JournalEntry.id == JournalLine.entry_id).join(ChartOfAccount, ChartOfAccount.id == JournalLine.account_id)
         .where(JournalEntry.entry_date <= b, JournalEntry.status.in_([JournalStatus.POSTED, JournalStatus.REVERSED]))
         .group_by(ChartOfAccount.code, ChartOfAccount.name).order_by(ChartOfAccount.code).limit(MAX_ROWS))

    def side(net: Decimal) -> tuple[Decimal, Decimal]:
        return (net, z) if net >= 0 else (z, -net)
    out = []
    for code, name, od, oc, pd, pc in (await db.execute(q)).all():
        od, oc, pd, pc = (Decimal(str(x)) for x in (od, oc, pd, pc))
        if not (od or oc or pd or pc):
            continue
        o, c = side(od - oc), side(od - oc + pd - pc)
        out.append({"account_code": code, "account_name": name, "opening_debit": o[0], "opening_credit": o[1], "period_debit": pd, "period_credit": pc,
                    "closing_debit": c[0], "closing_credit": c[1]})
    return out


FETCH = {
    "general_ledger_journal": _general_ledger_journal, "sales_invoices": _sales_invoices, "purchase_invoices": _purchase_invoices,
    "receipts_payments": _receipts_payments, "vat_summary": _vat_summary, "trial_balance": _trial_balance,
    "invoices": _invoices, "receipts": _receipts, "purchases": _purchases, "supplier_payments": _supplier_payments,
    "customer_balances": _customer_balances, "supplier_balances": _supplier_balances, "gl_journal": _gl_journal}


# ── the bundle ───────────────────────────────────────────────────────────────

def _cell(col: str, v: Any) -> Any:
    v = _d(v)
    if col in MONEY and v is not None:
        return Decimal(str(v))
    return "" if v is None else v


async def build(db: AsyncSession, a: date, b: date, datasets: Optional[list[str]], fmt: str,
                column_map: Optional[dict] = None) -> tuple[bytes, str, str, dict]:
    """-> (file bytes, content type, file name, summary {dataset: {rows, totals}}). column_map {dataset: {column: header}} renames the header
    row of a dataset for one company's accountant software; the data and the summary keys stay on the standard names."""
    if b < a:
        raise PackageError(422, "The end date is before the start date.")
    if (b - a).days > 400:
        raise PackageError(422, "A package covers at most 400 days.")
    if fmt not in FORMATS:
        raise PackageError(422, "Format must be xlsx or zip.")
    chosen = [d for d in (datasets or list(DATASET_COLUMNS))]
    bad = [d for d in chosen if d not in DATASET_COLUMNS]
    if bad:
        raise PackageError(422, f"Unknown dataset(s): {', '.join(bad)}.")
    tables, summary = {}, {}
    for d in chosen:
        rows = await FETCH[d](db, a, b)
        cols = DATASET_COLUMNS[d]
        heads = [str((column_map or {}).get(d, {}).get(c) or c) for c in cols]
        tables[d] = (heads, [[_cell(c, r.get(c)) for c in cols] for r in rows])
        summary[d] = {"rows": len(rows), "totals": {c: format(sum((Decimal(str(r[c])) for r in rows if r.get(c) is not None), Decimal("0")), "f")
                                                     for c in cols if c in MONEY and c not in ("balance",) or (c == "balance" and d.endswith("balances"))}}
    base = f"povu_accountant_{a.isoformat()}_{b.isoformat()}"
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if fmt == "xlsx":
        sheet_rows = [[d, s["rows"], "; ".join(f"{k}={v}" for k, v in s["totals"].items())] for d, s in summary.items()]
        sheets = [("Summary", ["dataset", "rows", "totals"], [["period", f"{a} to {b}", f"generated {stamp}"], *sheet_rows])]
        sheets += [(d[:31], cols, rows) for d, (cols, rows) in tables.items()]
        return (ch.write_xlsx(sheets), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", base + ".xlsx", summary)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d, (cols, rows) in tables.items():
            z.writestr(f"{d}.csv", ch.write_csv(cols, rows))
        z.writestr("manifest.json", json.dumps({"period_from": a.isoformat(), "period_to": b.isoformat(), "generated_at": stamp,
                                                "datasets": summary}, indent=1))
    return buf.getvalue(), "application/zip", base + ".zip", summary


# ── delivery and schedule ────────────────────────────────────────────────────

def clean_delivery(d: dict) -> dict:
    import re
    emails = [str(e).strip() for e in (d.get("emails") or []) if str(e).strip()]
    for e in emails:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e):
            raise PackageError(422, f"{e} is not an e-mail address.")
    out: dict = {"emails": emails[:10]}
    cm = d.get("column_map")
    if cm:
        if not isinstance(cm, dict):
            raise PackageError(422, "column_map must be {dataset: {column: header}}.")
        clean: dict = {}
        for ds, m in cm.items():
            if ds not in DATASET_COLUMNS or not isinstance(m, dict):
                raise PackageError(422, f"column_map: unknown dataset {ds}.")
            bad = [c for c in m if c not in DATASET_COLUMNS[ds]]
            if bad:
                raise PackageError(422, f"column_map: unknown column(s) of {ds}: {', '.join(map(str, bad))}.")
            clean[ds] = {c: str(h).strip()[:60] for c, h in m.items() if str(h or "").strip()}
        out["column_map"] = clean
    if d.get("channel_id"):
        out["channel_id"] = str(d["channel_id"])
    return out


async def deliver(db: AsyncSession, job, data: bytes, ctype: str, name: str, a: date, b: date) -> list[str]:
    done: list[str] = []
    dl = job.delivery or {}
    if dl.get("channel_id"):
        from app.models.m60_channels import SyncChannel
        import uuid
        c = await db.get(SyncChannel, uuid.UUID(dl["channel_id"]))
        if c is None or not c.active or c.kind != "SFTP":
            raise PackageError(409, "The delivery channel is missing, switched off or not an SFTP channel.")
        path = await ch.open_channel(c).put(name, data)
        done.append(f"sftp:{path}")
    if dl.get("emails"):
        from app.services.email_sender import send_email
        for to in dl["emails"]:
            await asyncio.to_thread(send_email, to, f"POVU accountant package {a} to {b}",
                                    f"Attached: the finance documents for {a} to {b} ({name}). Generated by the ERP.",
                                    None, None, [(name, data, ctype)])
            done.append(f"email:{to}")
    return done


async def run_job(db: AsyncSession, job, *, deliver_now: bool = True, today: Optional[date] = None) -> dict:
    a, b = period_dates(job.period, today)
    try:
        data, ctype, name, summary = await build(db, a, b, job.datasets or None, job.file_format, (job.delivery or {}).get("column_map"))
        files = await deliver(db, job, data, ctype, name, a, b) if deliver_now else []
        job.last_status, job.last_detail = "DONE", f"{sum(s['rows'] for s in summary.values())} rows; " + (", ".join(files) or "not delivered")
        job.last_files = files
    except (PackageError, ch.ChannelError) as e:
        job.last_status, job.last_detail, job.last_files = "FAILED", str(e)[:400], []
        summary, name = {}, ""
    except Exception as e:                                     # mail/SFTP outage: recorded, the job stays
        job.last_status, job.last_detail, job.last_files = "FAILED", f"{type(e).__name__}: {str(e)[:300]}", []
        summary, name = {}, ""
    job.last_run_at, job.last_period = datetime.now(timezone.utc), f"{a}..{b}"
    return {"status": job.last_status, "detail": job.last_detail, "period": job.last_period, "file": name, "summary": summary}


async def tick(db: AsyncSession) -> int:
    """Run due scheduled jobs (claim first: SKIP LOCKED, next run moved and committed). The run is made on behalf of the job's
    creator and refused when that person is inactive or no longer holds the finance export right."""
    from sqlalchemy.orm import selectinload

    from app.core.access_control import has_permission
    from app.models.m60_accountant import AccountantExportJob
    from app.models.role import Role
    from app.models.user import User
    now = datetime.now(timezone.utc)
    due = (await db.execute(select(AccountantExportJob).where(AccountantExportJob.active.is_(True), AccountantExportJob.frequency != "manual",
                                                              AccountantExportJob.next_run_at.is_not(None), AccountantExportJob.next_run_at <= now)
                             .order_by(AccountantExportJob.next_run_at).limit(3).with_for_update(skip_locked=True))).scalars().all()
    ids = [j.id for j in due]
    for j in due:
        j.next_run_at = next_run(j.frequency, now)
    await db.commit()
    for jid in ids:
        job = await db.get(AccountantExportJob, jid)
        owner = (await db.execute(select(User).where(User.username == job.created_by).options(
            selectinload(User.roles).selectinload(Role.permissions), selectinload(User.roles).selectinload(Role.access_scopes),
            selectinload(User.access_scopes)))).scalars().first()
        if owner is None or not owner.is_active or not (owner.is_superuser or has_permission(owner, "finance.export")):
            job.last_status, job.last_detail, job.last_run_at = "FAILED", "The person who created this job may no longer export finance data.", now
        else:
            await run_job(db, job)
        await db.commit()
    return len(ids)
