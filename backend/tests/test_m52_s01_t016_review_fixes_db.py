"""M52.S01.T016 independent-review fixes (H1, M1, M2, M4, M5, M6, L3, L5, L7, L8). DB part needs M52_DB=1 on a database migrated to
20261202_0087. Synthetic POVU data only; no network."""
import asyncio
import os
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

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


class _Res:
    def __init__(self, v=None):
        self.v = v

    def scalar_one_or_none(self):
        return self.v

    def scalar_one(self):
        return self.v

    def scalar(self):
        return self.v

    def scalars(self):
        return self

    def all(self):
        return self.v if isinstance(self.v, list) else ([] if self.v is None else [self.v])

    def first(self):
        if isinstance(self.v, list):
            return self.v[0] if self.v else None
        return self.v

    def __iter__(self):
        return iter(self.all())


class _Fake:
    """Programmable session: respond(sql_text) -> result; records rollbacks / commits."""
    def __init__(self, respond):
        self.respond, self.sql, self.rollbacks, self.commits = respond, [], 0, 0

    async def execute(self, stmt, *a, **k):
        s = str(stmt)
        self.sql.append(s)
        return self.respond(s)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def flush(self):
        pass


# ── M1: only an explicit key dedupes a payment ───────────────────────────────

@pytest.mark.asyncio
async def test_a_repeated_free_text_reference_is_not_a_replay():
    from app.services import sales_service as ss
    inv = SimpleNamespace(id=uuid.uuid4(), status="PAID")
    db = _Fake(lambda s: _Res(inv))
    with pytest.raises(HTTPException) as e:      # no key: the normal rules apply ("already fully paid"), never "return the earlier payment"
        await ss.record_payment(db, inv, Decimal("10"), date.today(), "cash", None, uuid.uuid4(), "cash")
    assert e.value.status_code == 422 and not any("idempotency_key" in s and "payments" in s and "SELECT" in s and "WHERE" in s and "payments.idempotency_key =" in s for s in db.sql)


# ── M2: rollbacks never leave a dead ORM object in use ───────────────────────

@pytest.mark.asyncio
async def test_subscription_prior_day_returns_a_live_object_and_the_scheduler_survives_a_failed_template(monkeypatch):
    from app.services import subscription_service as sub
    prior = SimpleNamespace(generation_status=sub.GenerationStatus.GENERATED.value)
    calls = {"n": 0}

    def respond(sql):
        calls["n"] += 1
        return _Res(None) if calls["n"] == 1 else _Res(prior)       # 1: template lock, 2: the prior log
    db = _Fake(respond)
    got = await sub.generate_order(db, SimpleNamespace(id=uuid.uuid4()), date.today(), None, None)
    assert got is prior and db.rollbacks == 0 and db.commits == 1          # commit releases the lock; a rollback would have expired `prior`

    t1, t2 = SimpleNamespace(id=uuid.uuid4(), next_generation_date=date.today()), SimpleNamespace(id=uuid.uuid4(), next_generation_date=date.today())
    byid = {t1.id: t1, t2.id: t2}
    order = []

    def respond2(sql):
        if "subscription_templates.id =" in sql or "WHERE subscription_templates.id" in sql:
            return _Res(byid[order.pop(0)])
        return _Res([t1, t2])
    db2 = _Fake(respond2)
    order[:] = [t1.id, t2.id]
    seen = []

    async def fake_generate(d, tmpl, target, req, uid, system_initiated=True):
        seen.append((tmpl.id, tmpl.next_generation_date))               # attributes still readable after the first one's rollback
        if tmpl.id == t1.id:
            raise RuntimeError("boom")
        return SimpleNamespace(generation_status=sub.GenerationStatus.GENERATED.value)
    monkeypatch.setattr(sub, "generate_order", fake_generate)
    out = await sub.run_scheduled_generation(db2)
    assert out == {"generated": 1, "skipped": 0, "failed": 1} and db2.rollbacks == 1 and [s[0] for s in seen] == [t1.id, t2.id]


@pytest.mark.asyncio
async def test_booking_reminder_failure_releases_the_claim_and_the_loop_goes_on(monkeypatch):
    from app.services import booking_service as bk, email_mailbox_service as mbx
    b1, b2 = uuid.uuid4(), uuid.uuid4()
    pair = lambda bid: (SimpleNamespace(visitor_email="amina@example.com", visitor_name="Amina"),
                        SimpleNamespace(host_id=uuid.uuid4(), scheduled_at=datetime(2026, 12, 1, 9), time_zone="Africa/Nairobi", title="POVU demo",
                                        meeting_url=None, id=uuid.uuid4()))
    state = {"claims": 0}

    def respond(sql):
        if sql.lstrip().startswith("UPDATE booking_page_bookings") and "RETURNING" in sql:
            state["claims"] += 1
            return _Res(SimpleNamespace(x=1))
        if "FROM booking_page_bookings JOIN" in sql.replace("\n", " ") and "meeting_records.host_id" in sql:
            return _Res(pair(None))
        if "FROM booking_page_bookings JOIN" in sql.replace("\n", " "):
            return _Res([b1, b2])
        if "email_accounts" in sql:
            return _Res([SimpleNamespace()])
        return _Res(None)
    db = _Fake(respond)
    monkeypatch.setattr(mbx, "is_connected", lambda a: True)
    sends = []

    async def boom(*a, **k):
        sends.append(1)
        raise RuntimeError("smtp down")
    monkeypatch.setattr(mbx, "send", boom)
    monkeypatch.setattr(bk.mtg, "local", lambda dt, tz: dt)
    assert await bk.send_due_reminders(db) == 0
    assert len(sends) == 2 and state["claims"] == 2                    # the second booking was still tried after the first one's rollback
    assert sum(1 for s in db.sql if s.lstrip().startswith("UPDATE booking_page_bookings") and "reminder_sent_at" in s and "RETURNING" not in s) == 2   # both claims released


# ── M4: dead-letter authorization per source, GET summary is read-only ───────

def test_dead_letter_actions_are_authorised_per_source():
    from app.api.v1.endpoints import reliability as r
    perms = lambda *c: SimpleNamespace(is_superuser=False, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, access_scopes=[], permissions=[
        SimpleNamespace(code=x, module=x.split(".")[0], action=x.split(".", 1)[1], is_active=True) for x in c])])
    su = SimpleNamespace(is_superuser=True, access_scopes=[], roles=[])
    r.authorize(su, "webhook_delivery")
    with pytest.raises(HTTPException):
        r.authorize(perms("integrations.edit"), "webhook_delivery")           # NOT widened to integrations.edit
    r.authorize(perms("marketing.edit"), "social_post")
    with pytest.raises(HTTPException):
        r.authorize(perms("integrations.edit"), "social_post")
    r.authorize(perms("finance.create"), "mpesa_status_query")
    r.authorize(perms("integrations.edit"), "something_new")                  # default for unmapped sources


@DB
@pytest.mark.asyncio
async def test_get_summary_does_not_write_and_the_tick_recovers_stuck_replays():
    from app.db.session import AsyncSessionLocal
    from app.models.m52_reliability import M52DeadLetter
    from app.services import m52_reconcile as rc, reliability_service as rel
    async with AsyncSessionLocal() as db:
        d = await rel.record(db, "fake_src", f"t16:{uuid.uuid4().hex}", error="x")
        d.status, d.last_failed_at = "REPLAYING", datetime.now(timezone.utc) - timedelta(hours=1)
        await db.commit()
        did = d.id
    async with AsyncSessionLocal() as db:
        await rel.summary(db)
        await db.commit()
        assert (await db.get(M52DeadLetter, did, populate_existing=True)).status == "REPLAYING"      # a read changed nothing
        await rc.dead_letter_recovery_tick(db)
        assert (await db.get(M52DeadLetter, did, populate_existing=True)).status == "NEEDS_RECONCILIATION"


# ── M5: migration data fix keeps PAID/APPROVED, KPIs ignore voids ────────────

@DB
@pytest.mark.asyncio
async def test_commission_migration_ranks_survivors_never_voids_paid_or_approved_and_kpis_skip_voids():
    import importlib.util
    import pathlib
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from app.db.session import AsyncSessionLocal, engine
    from app.services import commissions_service as cs
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "20261202_0086_m52_job_safety.py"
    spec = importlib.util.spec_from_file_location("mig0086", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    tag = uuid.uuid4().hex[:6]
    so_a, so_b, so_c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rep = uuid.uuid4()

    async def run_upgrade():
        async with engine.begin() as conn:
            def go(sync_conn):
                with Operations.context(MigrationContext.configure(sync_conn)):
                    mig.upgrade()
            await conn.run_sync(go)
    async with AsyncSessionLocal() as db:
        await db.execute(text("DROP INDEX IF EXISTS uq_commission_txn_natural"))
        await db.execute(text("SET session_replication_role = replica"))
        ins = text("INSERT INTO commission_txns (id, sales_order_id, sales_rep_id, base_amount, commission_amount, calculation_date, period, status, is_reversal, "
                   "created_at, updated_at) VALUES (gen_random_uuid(), :so, :rep, 100, 10, current_date, '2026-11', :st, false, now() + make_interval(secs => :off), now())")
        for so, rows in ((so_a, [("PENDING", 0), ("PENDING", 1)]), (so_b, [("PENDING", 0), ("APPROVED", 1)]), (so_c, [("APPROVED", 0), ("APPROVED", 1)])):
            for st, off in rows:
                await db.execute(ins, {"so": so, "rep": rep, "st": st, "off": off})
        await db.commit()
    await run_upgrade()
    async with AsyncSessionLocal() as db:
        got = {r[0]: sorted(x for x in r[1]) for r in (await db.execute(text(
            "SELECT sales_order_id, array_agg(status) FROM commission_txns WHERE sales_order_id = ANY(:s) GROUP BY 1"), {"s": [so_a, so_b, so_c]})).all()}
        total_visible = (await cs.report_summary(db))["total_txns"]
        void_rows = (await db.execute(text("SELECT count(*) FROM commission_txns WHERE status = 'VOID_DUPLICATE'"))).scalar()
        all_rows = (await db.execute(text("SELECT count(*) FROM commission_txns"))).scalar()
        # cleanup of the unresolved APPROVED/APPROVED group, then the index can be built
        await db.execute(text("SET session_replication_role = replica"))
        await db.execute(text("DELETE FROM commission_txns WHERE sales_order_id = ANY(:s)"), {"s": [so_a, so_b, so_c]})
        await db.commit()
    assert got[so_a] == ["PENDING", "VOID_DUPLICATE"]                         # earliest survives, the later duplicate is void
    assert got[so_b] == ["APPROVED", "VOID_DUPLICATE"]                        # the more advanced row survives, not the earlier PENDING
    assert got[so_c] == ["APPROVED", "APPROVED"]                              # PAID/APPROVED are never voided: reported instead
    assert total_visible == all_rows - void_rows                              # KPI count excludes voided duplicates
    await run_upgrade()                                                       # no unresolved group left: the unique index is created
    async with AsyncSessionLocal() as db:
        assert (await db.execute(text("SELECT 1 FROM pg_indexes WHERE indexname = 'uq_commission_txn_natural'"))).first()
        await db.execute(text("RESET session_replication_role"))
        await db.commit()


# ── H1: stock import through the engine with 2 SKUs and ONE reference ────────

@DB
@pytest.mark.asyncio
async def test_stock_import_two_skus_one_reference_imports_both_and_a_reupload_adds_nothing():
    from app.api.v1.endpoints.bulk_import import InventoryStockAdapter
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Stock, StockMovement
    from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    from app.services.import_engine import ImportEngine, ImportMode
    tag = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        p1 = Product(sku=f"POVU-DISH-{tag}", barcode=f"B1-{tag}", name="POVU dish liquid 500ml", category=ProductCategory.OTHER, uom=UnitOfMeasure.PCS)
        p2 = Product(sku=f"POVU-FLOOR-{tag}", barcode=f"B2-{tag}", name="POVU floor cleaner 1l", category=ProductCategory.OTHER, uom=UnitOfMeasure.PCS)
        wh = Warehouse(code=f"WH-{tag}", name="POVU test warehouse", warehouse_type=WarehouseType.FINISHED_GOODS, company_id=uuid.uuid4())
        await db.execute(text("SET session_replication_role = replica"))
        db.add_all([p1, p2, wh])
        await db.commit()
        pid1, pid2, wid = p1.id, p2.id, wh.id
    csv = ("product_sku,warehouse_code,quantity,unit_cost,reference\n"
           f"POVU-DISH-{tag},WH-{tag},100,95.00,INIT-{tag}\n"
           f"POVU-FLOOR-{tag},WH-{tag},40,120.00,INIT-{tag}\n").encode()

    async def run():
        async with AsyncSessionLocal() as db:
            r = await ImportEngine().run(content=csv, adapter=InventoryStockAdapter(), mode=ImportMode.IMPORT_VALID_ONLY, db=db, user_id=None,
                                         username="t16", user_roles=[], file_name=f"t16-{tag}.csv")
            await db.commit()
            return r
    first = await run()
    assert first.imported and first.valid_rows == 2 and first.failed_rows == 0, first.errors     # both rows, same reference: no collision
    async with AsyncSessionLocal() as db:
        qty = {r[0]: r[1] for r in (await db.execute(select(Stock.product_id, Stock.quantity_on_hand).where(Stock.warehouse_id == wid))).all()}
        assert qty == {pid1: Decimal("100"), pid2: Decimal("40")}
    again = await run()                                                                           # the same file again
    assert again.valid_rows == 0 and again.failed_rows == 2 and "Already exists" in again.errors[0].message
    async with AsyncSessionLocal() as db:
        qty = {r[0]: r[1] for r in (await db.execute(select(Stock.product_id, Stock.quantity_on_hand).where(Stock.warehouse_id == wid))).all()}
        n = (await db.execute(select(StockMovement.id).where(StockMovement.destination_warehouse_id == wid))).all()
        await db.execute(text("RESET session_replication_role"))
    assert qty == {pid1: Decimal("100"), pid2: Decimal("40")} and len(n) == 2                     # nothing added twice


# ── M6: every STK entity type is reconciled; callbacks do not fail closed ────

@DB
@pytest.mark.asyncio
async def test_mpesa_tick_resolves_pending_pushes_of_any_entity_type(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationMpesaTransaction as T, MpesaTxStatus
    from app.services import m52_reconcile as rc, mpesa_daraja_service as mp
    async with AsyncSessionLocal() as db:
        t = T(phone_number="254700000002", amount=Decimal("50"), merchant_reference=f"POVU-{uuid.uuid4().hex[:6]}", checkout_request_id=f"ws_CO_{uuid.uuid4().hex[:18]}",
              status=MpesaTxStatus.PENDING, related_entity_type="invoice", related_entity_id=uuid.uuid4(), created_at=datetime.now(timezone.utc) - timedelta(minutes=30))
        db.add(t)
        await db.commit()
        tid = t.id

    async def q(c):
        return {"ResultCode": "0", "ResultDesc": "ok"}
    monkeypatch.setattr(mp, "_query_stk_status", q)
    async with AsyncSessionLocal() as db:
        await rc.mpesa_pending_tick(db)
    async with AsyncSessionLocal() as db:
        assert (await db.get(T, tid, populate_existing=True)).status == MpesaTxStatus.SUCCESS


def test_provider_callbacks_are_not_fail_closed():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "api" / "v1" / "endpoints"
    for f, name in (("integrations.py", "mpesa_cb"), ("card_payments_public.py", "payment_cb"), ("esign_connect_public.py", "esign_cb")):
        src = (root / f).read_text(encoding="utf-8")
        line = next(l for l in src.splitlines() if f'limit_dep("{name}"' in l)
        assert "critical=True" not in line and "3000" in line, f


# ── L3 van sales ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_van_audit_is_written_after_the_action_with_its_outcome(monkeypatch):
    from app.api.v1.endpoints import van_sales as vs
    logged = []

    async def fake_audit(user, event, van=None, target_type="van", target_id=None, **details):
        logged.append((event, details))
    monkeypatch.setattr(vs, "_audit", fake_audit)
    user = SimpleNamespace(id=uuid.uuid4(), email="d@povu-demo.test", full_name="Driver")
    async with vs._audited(user, "VAN_X", None):
        pass
    with pytest.raises(HTTPException):
        async with vs._audited(user, "VAN_Y", None):
            raise HTTPException(409, "no")
    assert logged[0] == ("VAN_X", {"outcome": "SUCCESS"})
    assert logged[1][0] == "VAN_Y" and logged[1][1]["outcome"] == "FAILED" and logged[1][1]["error"] == "409"     # a failed action is not logged as done


@pytest.mark.asyncio
async def test_van_transaction_of_a_deleted_van_is_404_and_list_vans_is_one_query(monkeypatch):
    from app.api.v1.endpoints import van_sales as vs
    t = SimpleNamespace(id=uuid.uuid4(), van_id=uuid.uuid4())

    async def get_txn(db, i):
        return t

    async def get_van(db, i):
        return None
    monkeypatch.setattr(vs.svc, "get_transaction", get_txn)
    monkeypatch.setattr(vs.svc, "get_van", get_van)
    with pytest.raises(HTTPException) as e:
        await vs.get_transaction(t.id, db=None, user=SimpleNamespace(id=uuid.uuid4()))
    assert e.value.status_code == 404
    monkeypatch.setattr(vs, "_is_van_manager", lambda u: False)
    db = _Fake(lambda s: _Res([]))
    await vs.list_vans(None, 0, 50, db=db, user=SimpleNamespace(id=uuid.uuid4()))
    assert len(db.sql) == 1                                                  # not one query per van


# ── L5 / L7 / L8 ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_custom_transport_does_not_bypass_the_egress_guard_in_production_code(monkeypatch):
    from app.core import provider_http as ph
    from app.core.config import settings
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    wire = httpx.MockTransport(lambda r: httpx.Response(200))
    ph.allow_custom_transport(False)
    async with ph.provider_client(transport=wire) as c:
        with pytest.raises(ph.EgressBlocked):
            await c.get("https://api.example.com/x")                         # production: the guard still applies
    ph.allow_custom_transport(True)
    async with ph.provider_client(transport=wire) as c:
        assert (await c.get("https://api.example.com/x")).status_code == 200  # test switch on: in-process fakes may skip it


@pytest.mark.asyncio
async def test_rate_limit_zero_limit_and_amortised_sweep(monkeypatch):
    from app.core import rate_limit as rl
    ok, wait = await rl.check("zero", "203.0.113.9", 0, 60)
    assert ok is False and wait >= 1                                          # no IndexError / Lua error on limit=0
    assert rl._mem_hit("k", 0, 60) == (False, 60)
    rl.MEM.clear()
    now = time.monotonic()
    for i in range(50_050):
        rl.MEM[f"stale{i}"].append(now - 7200)
    rl._last_sweep = now                                                      # swept a moment ago: the next hits must NOT sweep again
    t0 = time.perf_counter()
    for _ in range(50):
        rl._mem_hit("live", 1000, 60)
    assert time.perf_counter() - t0 < 0.5 and len(rl.MEM) > 50_000
    rl._last_sweep = now - rl.SWEEP_EVERY - 1                                 # due: one sweep drops the stale scopes
    rl._mem_hit("live", 1000, 60)
    assert len(rl.MEM) < 100


def test_agent_tick_never_claims_the_same_job_twice_in_one_tick():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "app" / "services" / "agent_service.py").read_text(encoding="utf-8")
    tick = src[src.index("async def tick("):src.index("async def _poison")]
    assert "skipped: list" in tick and "AIAgentJob.id.notin_(skipped)" in tick and "skipped.append(jid)" in tick
