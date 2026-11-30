"""New reconcile_invoices against the pre-change algorithm (all problem rows in Python) on the disposable m52_perf database."""
import asyncio, logging, time, warnings
warnings.simplefilter("ignore"); logging.disable(logging.CRITICAL)
from sqlalchemy import func, or_, select


async def old(db):
    from app.models.finance import JournalEntry, JournalLine, JournalStatus
    from app.models.sales import Invoice, InvoiceStatus
    live = (Invoice.status != InvoiceStatus.DRAFT, Invoice.status != InvoiceStatus.CANCELLED)
    je = (select(JournalEntry.id.label("eid"), JournalEntry.source_id.label("sid"), func.coalesce(func.sum(JournalLine.debit), 0).label("debit"),
                 func.coalesce(func.sum(JournalLine.credit), 0).label("credit")).select_from(JournalEntry).outerjoin(JournalLine, JournalLine.entry_id == JournalEntry.id)
          .where(JournalEntry.source_module == "sales", JournalEntry.status == JournalStatus.POSTED).group_by(JournalEntry.id, JournalEntry.source_id).subquery())
    bad = Invoice.total_amount != Invoice.subtotal + Invoice.tax_amount
    rows = (await db.execute(select(Invoice.id, Invoice.invoice_no, Invoice.total_amount, bad, je.c.eid, je.c.debit, je.c.credit).outerjoin(je, je.c.sid == Invoice.id)
            .where(*live, or_(bad, je.c.eid.is_(None), je.c.debit != je.c.credit, je.c.debit != Invoice.total_amount)).order_by(Invoice.id))).all()
    problems, seen = [], set()
    for iid, no, total, wrong, eid, debit, credit in rows:
        if iid in seen: continue
        seen.add(iid)
        if wrong: problems.append({"invoice_no": no, "issue": "total is not subtotal + tax"})
        if eid is None: problems.append({"invoice_no": no, "issue": "no posted general-ledger entry"})
        elif debit != credit: problems.append({"invoice_no": no, "issue": "journal entry does not balance"})
        elif debit != total: problems.append({"invoice_no": no, "issue": f"journal total {debit} differs from invoice total {total}"})
    return problems


async def main():
    from app.core.config import settings
    assert settings.DATABASE_URL.rsplit("/", 1)[-1] == "m52_perf"
    from app.db.session import AsyncSessionLocal, engine
    from app.services import m50_sync
    async with AsyncSessionLocal() as db:
        t = time.perf_counter(); o = await old(db); to = time.perf_counter() - t
        t = time.perf_counter(); n = await m50_sync.reconcile_invoices(db); tn = time.perf_counter() - t
    print(f"old: {len(o)} problems in {to:.2f} s; new: {n['problem_count']} problems in {tn:.2f} s; checked {n['invoices_checked']}")
    print("count equal:", len(o) == n["problem_count"], "| first 200 equal:", o[:200] == n["problems"], "| balanced equal:", (not o) == n["balanced"])
    await engine.dispose()

asyncio.run(main())
