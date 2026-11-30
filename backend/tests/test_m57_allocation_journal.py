"""M57.S01.T007 (audit D10): a posted cost-allocation run has a real, balanced, posted journal (DB part needs ECO_DB=1).

Before, POST /dimensions/allocation-runs/post marked the run POSTED and wrote only a text "ALLOC-..." reference, with no journal.
Now: a rule without GL accounts is refused and nothing is saved; with accounts the run posts one journal (debit per target,
credit of the total), the run lines point to it, and the poster is recorded. Synthetic POVU cost centres only.
"""
import os
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_posted_allocation_has_a_balanced_posted_journal():
    from sqlalchemy import func, select
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.dimensions import AllocationRule, AllocationRuleLine, AllocationRun, AllocationRunLine, DimType, DimValue
    from app.models.finance import AccountType, ChartOfAccount, JournalEntry, JournalLine, JournalStatus
    from app.models.user import User

    s = uuid4().hex[:6].upper()
    async with AsyncSessionLocal() as db:
        poster = User(email=f"alloc-{s}@povu.example", username=f"alloc{s}", full_name="POVU controller", hashed_password="x")
        dt = DimType(type_code=f"CC{s}", type_name="POVU cost centres")
        db.add_all([poster, dt])
        await db.flush()
        src, a, b = (DimValue(dim_type_id=dt.id, dim_code=f"{c}{s}", dim_name=n) for c, n in
                     (("UT", "Utilities pool"), ("LQ", "Liquid detergent line"), ("PW", "Powder line")))
        dr = ChartOfAccount(code=f"6110{s}", name="Allocated overhead", account_type=AccountType.EXPENSE)
        cr = ChartOfAccount(code=f"6990{s}", name="Overhead pool clearing", account_type=AccountType.EXPENSE)
        db.add_all([src, a, b, dr, cr])
        await db.flush()
        bare = AllocationRule(rule_code=f"AL-BARE-{s}", rule_name="No accounts", source_dim_type_id=dt.id, source_dim_value_id=src.id,
                              target_dim_type_id=dt.id, allocation_basis="FIXED_PCT")
        rule = AllocationRule(rule_code=f"AL-{s}", rule_name="Utilities to lines", source_dim_type_id=dt.id, source_dim_value_id=src.id,
                              target_dim_type_id=dt.id, allocation_basis="FIXED_PCT",
                              gl_account_allocation_dr=dr.code, gl_account_allocation_cr=cr.code)
        db.add_all([bare, rule])
        await db.flush()
        for r in (bare, rule):
            db.add_all([AllocationRuleLine(rule_id=r.id, target_dim_value_id=a.id, fixed_pct=Decimal("60")),
                        AllocationRuleLine(rule_id=r.id, target_dim_value_id=b.id, fixed_pct=Decimal("40"))])
        await db.commit()
        ids = SimpleNamespace(bare=bare.id, rule=rule.id, dr=dr.id, cr=cr.id, poster=poster.id, dt=dt.id, src=src.id, a=a.id,
                              b=b.id, drc=dr.code, crc=cr.code)
        user = SimpleNamespace(id=poster.id, username=poster.username, email=poster.email, full_name=poster.full_name,
                               is_superuser=True, is_active=True, access_scopes=[], roles=[])

    app.dependency_overrides[get_current_user] = lambda: user
    body = {"period_start": "2026-11-01", "period_end": "2026-11-30", "source_pool_amount": "1000.01"}
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            # the rule form (UI): create answered 500 although the rule was saved (lines read lazily after commit)
            r = await c.post("/api/v1/dimensions/allocation-rules", json={
                "rule_code": f"AL-UI-{s}", "rule_name": "Utilities to lines (form)", "source_dim_type_id": str(ids.dt),
                "source_dim_value_id": str(ids.src), "target_dim_type_id": str(ids.dt),
                "gl_account_allocation_dr": ids.drc, "gl_account_allocation_cr": ids.crc,
                "lines": [{"target_dim_value_id": str(ids.a), "fixed_pct": "60"}, {"target_dim_value_id": str(ids.b), "fixed_pct": "40"}]})
            assert r.status_code == 201 and len(r.json()["lines"]) == 2, r.text
            assert r.json()["gl_account_allocation_dr"] == ids.drc and r.json()["source_dim_value_name"] == "Utilities pool"
            r = await c.post("/api/v1/dimensions/allocation-runs/post", json={**body, "rule_id": str(ids.bare)})
            assert r.status_code == 400 and "debit and credit accounts" in r.json()["detail"], r.text
            async with AsyncSessionLocal() as db:
                assert (await db.execute(select(func.count()).select_from(AllocationRun).where(AllocationRun.rule_id == ids.bare))).scalar() == 0

            r = await c.post("/api/v1/dimensions/allocation-runs/preview", json={**body, "rule_id": str(ids.rule)})
            assert r.status_code == 201 and r.json()["status"] == "PREVIEWED", r.text   # answered 500 before (lazy lines)
            assert all(ln["journal_entry_id"] is None for ln in r.json()["lines"]) and len(r.json()["lines"]) == 2

            r = await c.post("/api/v1/dimensions/allocation-runs/post", json={**body, "rule_id": str(ids.rule)})
            assert r.status_code == 201 and r.json()["status"] == "POSTED", r.text
            run_id = UUID(r.json()["id"])

        async with AsyncSessionLocal() as db:
            lines = (await db.execute(select(AllocationRunLine).where(AllocationRunLine.run_id == run_id))).scalars().all()
            jids = {ln.journal_entry_id for ln in lines}
            assert len(jids) == 1 and None not in jids
            je = await db.get(JournalEntry, UUID(jids.pop()))
            assert je.status == JournalStatus.POSTED and je.is_posted and je.posted_by_id == ids.poster
            assert je.source_id == run_id and je.entry_date == date(2026, 11, 30)
            jl = (await db.execute(select(JournalLine).where(JournalLine.entry_id == je.id))).scalars().all()
            debits = sorted(ln.debit for ln in jl if ln.account_id == ids.dr)
            credits = [ln.credit for ln in jl if ln.account_id == ids.cr]
            assert debits == [Decimal("400.00"), Decimal("600.01")] and credits == [Decimal("1000.01")]
            assert sum(ln.debit for ln in jl) == sum(ln.credit for ln in jl)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
