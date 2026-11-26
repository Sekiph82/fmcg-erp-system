"""M52.S01.T003 close-out: transcript sweeper, poison agent jobs + one RUNNING job per agent, keyset customer intel, per-channel poll
claims, fixed-asset depreciation through the posting rule, stock entry/issue idempotency, deferred workflow runs.
DB part needs M52_DB=1 on a database migrated to 20261202_0086. Synthetic POVU data only."""
import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _cleanup():
    if os.environ.get("M52_DB") == "1":
        from app.db.base import Base
        from app.db.session import engine
        from app.models import m52_reliability as m
        async with engine.begin() as c:
            await c.run_sync(lambda s: Base.metadata.create_all(s, tables=[m.M52DeadLetter.__table__, m.M52DeadLetterEvent.__table__], checkfirst=True))
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


class _R:
    def __init__(self, v):
        self.v = v

    def scalar_one_or_none(self):
        return self.v

    def scalars(self):
        return iter(self.v) if isinstance(self.v, list) else self

    def first(self):
        return self.v

    def scalar_one(self):
        return self.v


class _Db:
    def __init__(self, *results):
        self.results, self.stmts = list(results), []

    async def execute(self, stmt, *a, **k):
        self.stmts.append(stmt)
        return self.results.pop(0)


# ── no DB ────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_stock_entry_and_issue_replay_with_the_same_key_returns_the_original_movement():
    from app.models.inventory import MovementType
    from app.schemas.inventory import StockEntryRequest, StockIssueRequest
    from app.services import inventory_service as inv
    uid, pid, wid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    entry = SimpleNamespace(movement_type=MovementType.RECEIPT, created_by_id=uid, product_id=pid, destination_warehouse_id=wid,
                            source_warehouse_id=None, quantity=Decimal("10"))
    req = StockEntryRequest(product_id=pid, warehouse_id=wid, quantity=Decimal("10"), reference="GRN-POVU-1", idempotency_key="key-12345678")
    assert await inv.stock_entry(_Db(_R(entry)), req, uid) is entry                    # replay: no stock touched, original returned
    other = StockEntryRequest(product_id=pid, warehouse_id=wid, quantity=Decimal("11"), reference="GRN-POVU-1", idempotency_key="key-12345678")
    with pytest.raises(HTTPException) as e:
        await inv.stock_entry(_Db(_R(entry)), other, uid)
    assert e.value.status_code == 409
    issue = SimpleNamespace(movement_type=MovementType.ISSUE, created_by_id=uid, product_id=pid, destination_warehouse_id=None,
                            source_warehouse_id=wid, quantity=Decimal("4"))
    ireq = StockIssueRequest(product_id=pid, warehouse_id=wid, quantity=Decimal("4"), reference="ISS-POVU-1", idempotency_key="key-87654321")
    assert await inv.stock_issue(_Db(_R(issue)), ireq, uid) is issue


@pytest.mark.asyncio
async def test_workflow_run_over_the_hourly_cap_is_deferred_not_dropped(monkeypatch):
    from app.services import crm_workflow_service as cws
    monkeypatch.setattr(cws, "_next", lambda graph, node: "n1")
    ver = SimpleNamespace(id=uuid.uuid4(), graph={"nodes": [{"id": "t", "type": "trigger"}]})
    now = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
    cap = cws.MAX_RUNS_PER_RECORD_HOUR
    recent = [now - timedelta(minutes=5 * i) for i in range(cap)]          # newest first: the hour is full
    rid = uuid.uuid4()
    db = _Db(_R(recent), _R(rid))
    got = await cws.start_run(db, ver, uuid.uuid4(), "evt-1", now)
    assert got == rid                                                         # stored, not dropped
    params = db.stmts[1].compile().params
    assert params["resume_at"] == recent[cap - 1] + timedelta(hours=1) and params["created_at"] == params["resume_at"] > now
    db2 = _Db(_R(recent[:3]), _R(uuid.uuid4()))
    await cws.start_run(db2, ver, uuid.uuid4(), "evt-2", now)
    assert db2.stmts[1].compile().params["resume_at"] == now                  # under the cap: immediately
    far = [now + timedelta(hours=30) for _ in range(cap)]
    assert await cws.start_run(_Db(_R(far)), ver, uuid.uuid4(), "evt-3", now) is None   # beyond the 24 h horizon: runaway protection


# ── DB ───────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_stale_pending_transcript_jobs_become_retryable_failures():
    from app.db.session import AsyncSessionLocal
    from app.models.m49_voice import TranscriptJob
    from app.services import transcription_pipeline_service as tps
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    async with AsyncSessionLocal() as db:
        a = TranscriptJob(source_type="call", source_id=uuid.uuid4(), engine="manual", status="PENDING", updated_at=old)
        b = TranscriptJob(source_type="call", source_id=uuid.uuid4(), engine="manual", status="PENDING")
        db.add_all([a, b])
        await db.commit()
        aid, bid = a.id, b.id
    async with AsyncSessionLocal() as db:
        assert await tps.sweep_stale(db) >= 1
        await db.commit()
        a = await db.get(TranscriptJob, aid, populate_existing=True)
        b = await db.get(TranscriptJob, bid, populate_existing=True)
    assert (a.status, a.error_code) == ("FAILED", "STALLED") and b.status == "PENDING"


@DB
@pytest.mark.asyncio
async def test_poison_agent_job_backs_off_then_fails_into_the_dead_letters_and_one_running_per_agent_is_enforced():
    from app.db.session import AsyncSessionLocal
    from app.models.ai_hub import AIAgentJob
    from app.models.m52_reliability import M52DeadLetter
    from app.services import agent_service as ag
    agent = uuid.uuid4()
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET session_replication_role = replica"))       # synthetic agent id without its parent rows
        j = AIAgentJob(agent_id=agent, version=1, trigger="MANUAL", idempotency_key=f"t-{uuid.uuid4().hex}", status="QUEUED")
        db.add(j)
        await db.commit()
        jid = j.id
        await ag._poison(db, jid, agent, 0, RuntimeError("agent version missing"))
        j = await db.get(AIAgentJob, jid, populate_existing=True)
        assert j.status == "QUEUED" and j.attempts == 1 and j.next_attempt_at > datetime.now(timezone.utc)      # backed off, not at the head
        await ag._poison(db, jid, agent, ag.MAX_ATTEMPTS - 1, RuntimeError("agent version missing"))
        j = await db.get(AIAgentJob, jid, populate_existing=True)
        assert j.status == "FAILED" and j.finished_at is not None
        dl = (await db.execute(select(M52DeadLetter).where(M52DeadLetter.idempotency_key == f"agent-job:{jid}"))).scalar_one()
        assert dl.source == "agent_job" and dl.kind == "UNKNOWN_OUTCOME" and dl.status == "NEEDS_RECONCILIATION"
        # one RUNNING job per agent: the database refuses the second
        r1 = AIAgentJob(agent_id=agent, version=1, trigger="MANUAL", idempotency_key=f"t-{uuid.uuid4().hex}", status="RUNNING")
        db.add(r1)
        await db.commit()
        db.add(AIAgentJob(agent_id=agent, version=1, trigger="MANUAL", idempotency_key=f"t-{uuid.uuid4().hex}", status="RUNNING"))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()
        await db.execute(text("DELETE FROM ai_agent_jobs WHERE agent_id = :a"), {"a": agent})
        await db.execute(text("RESET session_replication_role"))
        await db.commit()


@DB
@pytest.mark.asyncio
async def test_customer_intel_covers_every_active_customer_in_keyset_batches():
    from app.db.session import AsyncSessionLocal
    from app.models.customer_intel import CIHealthSnapshot
    from app.models.sales import Customer
    from app.services import customer_intel_service as ci
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        mine = [Customer(code=f"SYN-{uuid.uuid4().hex[:8]}", name=f"POVU outlet {i}", currency="KES", is_active=True) for i in range(7)]
        db.add_all(mine)
        await db.commit()
        ids = {c.id for c in mine}
        active = (await db.execute(text("SELECT count(*) FROM customers WHERE is_active"))).scalar()
    async with AsyncSessionLocal() as db:
        out = await ci.run_daily(db, now=now, batch=3)                          # 3 per batch: several keyset pages
        await db.commit()
        snaps = {r for r in (await db.execute(select(CIHealthSnapshot.customer_id).where(CIHealthSnapshot.day == now.date()))).scalars()}
    assert out["customers"] == active and ids <= snaps                          # nobody is left out past the first page
    async with AsyncSessionLocal() as db:
        capped = await ci.run_daily(db, now=now, batch=3, limit=4)
        assert capped["customers"] == 4


@DB
@pytest.mark.asyncio
async def test_each_listening_channel_is_polled_once_per_interval_by_concurrent_workers(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.crm import SocialChannel
    from app.services import social_listening as sl
    async with AsyncSessionLocal() as db:
        await db.execute(text("UPDATE social_channels SET listen_enabled = false"))
        chans = [SocialChannel(network="facebook", external_id=f"povu-{uuid.uuid4().hex[:6]}", name=f"POVU page {i}", listen_enabled=True) for i in range(3)]
        db.add_all(chans)
        await db.commit()
        ids = {c.id for c in chans}
    polled: list = []

    async def fake(db, ch):
        polled.append(ch.id)
        await asyncio.sleep(0.05)
        return {"stored": 0}
    monkeypatch.setattr(sl, "poll_channel", fake)

    async def worker():
        async with AsyncSessionLocal() as db:
            return await sl.poll_due(db)
    await asyncio.gather(worker(), worker(), worker())
    mine = [p for p in polled if p in ids]
    assert sorted(mine) == sorted(ids)                                          # each exactly once across 3 workers
    async with AsyncSessionLocal() as db:
        await db.execute(text("UPDATE social_channels SET listen_enabled = false WHERE id = ANY(:i)"), {"i": list(ids)})
        await db.commit()


@DB
@pytest.mark.asyncio
async def test_depreciation_posts_through_the_rule_once_per_line_and_nothing_without_a_rule():
    from app.db.session import AsyncSessionLocal
    from app.models.finance import AccountingPostingRule, JournalEntry
    from app.models.fixed_assets import FADepreciationSchedule, FAFixedAsset
    from app.services import fixed_assets_service as fa
    from app.services import posting_rules_catalog as cat
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET session_replication_role = replica"))
        asset = FAFixedAsset(asset_code=f"POVU-FA-{uuid.uuid4().hex[:5]}", asset_name="Mixing tank", asset_category_id=uuid.uuid4(), original_cost=Decimal("12000"),
                             local_currency_cost=Decimal("12000"), depreciable_base=Decimal("12000"), net_book_value=Decimal("12000"))
        db.add(asset)
        await db.flush()
        line = FADepreciationSchedule(asset_id=asset.id, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), scheduled_amount=Decimal("100"),
                                      opening_nbv=Decimal("12000"), closing_nbv=Decimal("11900"))
        db.add(line)
        await db.flush()
        line.asset = asset
        uid = uuid.uuid4()
        await db.execute(delete_rule := text("DELETE FROM accounting_posting_rules WHERE source_module = 'fixed_assets'"))
        await db.execute(text("DELETE FROM system_configs WHERE key = :k"), {"k": cat.MANDATORY_KEY})
        assert await fa.post_depreciation_to_gl(db, line, date(2026, 11, 30), uid) is None          # no rule, not mandatory: nothing booked
        from app.db.seed_finance import seed_finance_data
        await seed_finance_data(db)                                                                   # chart of accounts (idempotent)
        await cat.propose(db)
        rule = (await db.execute(select(AccountingPostingRule).where(AccountingPostingRule.source_module == "fixed_assets"))).scalar_one()
        assert rule.is_active is False
        assert await fa.post_depreciation_to_gl(db, line, date(2026, 11, 30), uid) is None          # proposed (inactive) rule is not a rule
        rule.is_active = True
        await db.flush()
        j1 = await fa.post_depreciation_to_gl(db, line, date(2026, 11, 30), uid)
        j2 = await fa.post_depreciation_to_gl(db, line, date(2026, 11, 30), uid)
        assert j1 is not None and j2 is not None and j1.id == j2.id                                   # idempotent per schedule line
        n = (await db.execute(select(JournalEntry.id).where(JournalEntry.source_id == line.id))).all()
        assert len(n) == 1
        codes = {r[0] for r in (await db.execute(text("SELECT a.code FROM journal_lines l JOIN chart_of_accounts a ON a.id = l.account_id "
                                                      "WHERE l.entry_id = :e"), {"e": j1.id})).all()}
        assert codes == {"5620", "1590"}
        await db.execute(text("SET session_replication_role = replica"))
        rule.is_active = False
        await db.commit()
        await db.execute(text("RESET session_replication_role"))
