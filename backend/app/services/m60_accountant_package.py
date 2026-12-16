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
MONEY = {"subtotal", "tax_amount", "total_amount", "paid_amount", "balance", "amount", "invoiced", "paid", "debit", "credit"}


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


FETCH = {"invoices": _invoices, "receipts": _receipts, "purchases": _purchases, "supplier_payments": _supplier_payments,
         "customer_balances": _customer_balances, "supplier_balances": _supplier_balances, "gl_journal": _gl_journal}


# ── the bundle ───────────────────────────────────────────────────────────────

def _cell(col: str, v: Any) -> Any:
    v = _d(v)
    if col in MONEY and v is not None:
        return Decimal(str(v))
    return "" if v is None else v


async def build(db: AsyncSession, a: date, b: date, datasets: Optional[list[str]], fmt: str) -> tuple[bytes, str, str, dict]:
    """-> (file bytes, content type, file name, summary {dataset: {rows, totals}})."""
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
        tables[d] = (cols, [[_cell(c, r.get(c)) for c in cols] for r in rows])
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
        data, ctype, name, summary = await build(db, a, b, job.datasets or None, job.file_format)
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
