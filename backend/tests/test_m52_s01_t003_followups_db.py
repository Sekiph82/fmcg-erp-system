"""M52.S01.T003/T004 follow-ups: idempotency keys, reconcile ticks, crash/lease recovery, login Retry-After.
DB part needs M52_DB=1 (disposable PostgreSQL migrated to the head that includes 20261202_0086). Synthetic data only; the
local simulators / in-process fakes stand in for every provider."""
import asyncio
import os
import subprocess
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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


# ── no DB: idempotent replays return the original result ─────────────────────

class _R:
    def __init__(self, v):
        self.v = v

    def scalar_one_or_none(self):
        return self.v

    def scalars(self):
        return self

    def first(self):
        return self.v


class _Db:
    def __init__(self, *results):
        self.results = list(results)

    async def execute(self, *a, **k):
        return self.results.pop(0)


@pytest.mark.asyncio
async def test_customer_payment_replay_returns_the_original_and_a_different_amount_conflicts():
    from app.services import sales_service as ss
    inv = SimpleNamespace(id=uuid.uuid4(), status="PAID")
    prior = SimpleNamespace(amount=Decimal("100.00"), reference=None)
    got = await ss.record_payment(_Db(_R(inv), _R(prior)), inv, Decimal("100.00"), date.today(), None, None, uuid.uuid4(), "bank", idempotency_key="abc")
    assert got is prior                                   # fully paid invoice, same key: the original payment, not "already paid"
    with pytest.raises(HTTPException) as e:
        await ss.record_payment(_Db(_R(inv), _R(prior)), inv, Decimal("50.00"), date.today(), None, None, uuid.uuid4(), "bank", idempotency_key="abc")
    assert e.value.status_code == 409


@pytest.mark.asyncio
async def test_invoice_from_shipment_replay_returns_the_same_invoice():
    from app.models.sales import ShipmentStatus
    from app.services import sales_service as ss
    ship = SimpleNamespace(id=uuid.uuid4(), status=ShipmentStatus.DISPATCHED, so_id=uuid.uuid4(), invoice=None)
    existing = SimpleNamespace(invoice_no="INV-POVU-1")
    got = await ss.invoice_from_shipment(_Db(_R(None), _R(existing)), ship, "INV-POVU-1", date.today(), date.today(), uuid.uuid4())
    assert got is existing
    with pytest.raises(HTTPException) as e:
        await ss.invoice_from_shipment(_Db(_R(None), _R(existing)), ship, "INV-POVU-2", date.today(), date.today(), uuid.uuid4())
    assert e.value.status_code == 422


def test_stock_import_row_key_is_stable_and_case_insensitive():
    from app.api.v1.endpoints.bulk_import import InventoryStockAdapter as A
    a = A._idem_key({"product_sku": "POVU-DISH-500", "warehouse_code": "WH1", "reference": "INIT-1"})
    assert a == A._idem_key({"product_sku": "povu-dish-500 ", "warehouse_code": "wh1", "reference": "init-1"})
    assert a != A._idem_key({"product_sku": "POVU-DISH-500", "warehouse_code": "WH1", "reference": "INIT-2"})


@pytest.mark.asyncio
async def test_check_login_allowed_answers_429_with_retry_after_from_redis_and_memory(monkeypatch):
    from app.core import login_limiter as ll

    class R:
        async def ttl(self, key):
            return 321
    monkeypatch.setattr(ll, "_get_redis", lambda: R())
    with pytest.raises(HTTPException) as e:
        await ll.check_login_allowed("amina@example.com")
    assert e.value.status_code == 429 and e.value.headers["Retry-After"] == "321" and e.value.detail["retry_after_seconds"] == 321
    monkeypatch.setattr(ll, "_get_redis", lambda: None)
    ll._lockouts["mem-user@example.com"] = ll._now() + 90
    try:
        with pytest.raises(HTTPException) as e2:
            await ll.check_login_allowed("mem-user@example.com")
        assert e2.value.status_code == 429 and 85 <= int(e2.value.headers["Retry-After"]) <= 90
    finally:
        ll._lockouts.pop("mem-user@example.com", None)


@pytest.mark.asyncio
async def test_agent_budget_settled_key_is_refused_with_a_reason_not_run_unmetered(monkeypatch):
    from app.services import agent_budget as bud

    class S:
        async def execute(self, *a, **k):
            return SimpleNamespace(first=lambda: ("rid", Decimal("1"), 10, date.today(), "EXPIRED"))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False
    r = await bud.reserve(agent_id=uuid.uuid4(), user_id=None, est_cost=Decimal("1"), est_tokens=10, caps={}, key="job:1:1", factory=lambda: S())
    assert r.ok is False and r.settled is True and r.reason


# ── DB ───────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_commission_is_calculated_once_even_for_concurrent_calls():
    from app.db.session import AsyncSessionLocal
    from app.schemas.commissions import CommissionCalcRequest
    from app.services import commissions_service as cs
    so, rep = uuid.uuid4(), uuid.uuid4()

    async def go():
        async with AsyncSessionLocal() as db:
            await db.execute(text("SET session_replication_role = replica"))        # synthetic ids without parent rows
            try:
                await cs.calculate_commission(db, CommissionCalcRequest(sales_order_id=so, sales_rep_id=rep, base_amount=Decimal("1000"),
                                                                        calculation_date=date.today()), None)
                return "ok"
            except ValueError:
                return "dup"
    res = await asyncio.gather(go(), go(), go())
    assert sorted(res) == ["dup", "dup", "ok"]
    async with AsyncSessionLocal() as db:
        n = (await db.execute(text("SELECT count(*) FROM commission_txns WHERE sales_order_id = :s"), {"s": so})).scalar()
        await db.execute(text("SET session_replication_role = replica"))
        await db.execute(text("DELETE FROM commission_txns WHERE sales_order_id = :s"), {"s": so})
        await db.commit()
    assert n == 1


@DB
@pytest.mark.asyncio
async def test_a_worker_that_dies_holding_a_claim_is_recovered_when_its_lock_goes_away():
    """A real second OS process claims a webhook attempt (FOR UPDATE SKIP LOCKED) and is killed mid-claim: while alive the
    other worker skips the row, after the crash the row is delivered exactly once."""
    from app.db.session import AsyncSessionLocal
    from app.models.webhook import DeliveryAttempt, DeliveryStatus, EventLog, Subscription
    from app.services import webhook_service as ws
    code = f"t.m52.crash.{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as db:
        ev = EventLog(event_code=code, module="testing", payload={})
        sub = Subscription(name=f"crash {code}", endpoint_url="https://hooks.example.com/m52", event_codes=[code], active_flag=True)
        db.add_all([ev, sub])
        await db.flush()
        a = DeliveryAttempt(event_log_id=ev.id, subscription_id=sub.id, attempt_no=1, status=DeliveryStatus.PENDING)
        db.add(a)
        await db.commit()
        aid = a.id
    child = ("import asyncio,sys,uuid\n"
             "from sqlalchemy import select\n"
             "from app.db.session import AsyncSessionLocal\n"
             "from app.models.webhook import DeliveryAttempt\n"
             "async def main():\n"
             "    async with AsyncSessionLocal() as db:\n"
             "        r=(await db.execute(select(DeliveryAttempt).where(DeliveryAttempt.id==uuid.UUID(sys.argv[1])).with_for_update(skip_locked=True))).scalar_one()\n"
             "        print('CLAIMED',flush=True)\n"
             "        await asyncio.sleep(120)\n"
             "asyncio.run(main())\n")
    p = subprocess.Popen([sys.executable, "-c", child, str(aid)], cwd=BACKEND, stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "CLAIMED"
        sent = []

        async def fake(db, attempt, event_log, s):
            sent.append(attempt.id)
            attempt.status = DeliveryStatus.SENT
            await db.flush()
        orig = ws._deliver_attempt
        ws._deliver_attempt = fake
        try:
            async with AsyncSessionLocal() as db:
                await ws.process_pending_deliveries(db, limit=50)
            assert aid not in sent                          # claimed by a live worker: skipped
            p.kill()
            p.wait(timeout=20)                              # the crash drops its connection, so its lock (lease) ends
            for _ in range(20):
                async with AsyncSessionLocal() as db:
                    await ws.process_pending_deliveries(db, limit=50)
                if aid in sent:
                    break
                await asyncio.sleep(0.5)
        finally:
            ws._deliver_attempt = orig
        assert sent.count(aid) == 1
    finally:
        if p.poll() is None:
            p.kill()


@DB
@pytest.mark.asyncio
async def test_media_job_whose_worker_died_fails_after_its_heartbeat_lease_expires():
    from app.db.session import AsyncSessionLocal
    from app.models.m51_media import M51MediaJob
    from app.services import m51_media_tools as mt
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    async with AsyncSessionLocal() as db:
        j = M51MediaJob(kind="POSTER", status="RUNNING", params={}, heartbeat_at=old, started_at=old)
        fresh = M51MediaJob(kind="POSTER", status="RUNNING", params={}, heartbeat_at=datetime.now(timezone.utc), started_at=datetime.now(timezone.utc))
        db.add_all([j, fresh])
        await db.commit()
        jid, fid = j.id, fresh.id
    async with AsyncSessionLocal() as db:
        assert await mt.recover_stale(db) >= 1
        await db.commit()
        assert (await db.get(M51MediaJob, jid, populate_existing=True)).status == "FAILED"
        assert (await db.get(M51MediaJob, fid, populate_existing=True)).status == "RUNNING"      # live lease untouched


@DB
@pytest.mark.asyncio
async def test_mpesa_tick_resolves_a_pending_push_through_the_simulator_and_a_late_success_is_honoured(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationMpesaTransaction as T, MpesaTxStatus
    from app.services import m52_reconcile as rc, mpesa_daraja_service as mp
    old = datetime.now(timezone.utc) - timedelta(minutes=10)
    ck = f"ws_CO_{uuid.uuid4().hex[:20]}"
    async with AsyncSessionLocal() as db:
        t = T(phone_number="254700000001", amount=Decimal("100"), merchant_reference=f"POVU-{uuid.uuid4().hex[:6]}", checkout_request_id=ck,
              status=MpesaTxStatus.PENDING, created_at=old)
        db.add(t)
        await db.commit()
        tid = t.id

    async def q(checkout):
        return {"ResultCode": "0", "ResultDesc": "ok", "_simulated": True}
    monkeypatch.setattr(mp, "_query_stk_status", q)
    async with AsyncSessionLocal() as db:
        await rc.mpesa_pending_tick(db)
    async with AsyncSessionLocal() as db:
        assert (await db.get(T, tid, populate_existing=True)).status == MpesaTxStatus.SUCCESS
    # a cancelled push whose real SUCCESS callback arrives afterwards is not dropped
    async with AsyncSessionLocal() as db:
        t = await db.get(T, tid)
        t.status = MpesaTxStatus.CANCELLED
        await db.commit()
        cb = {"Body": {"stkCallback": {"CheckoutRequestID": ck, "ResultCode": 0, "ResultDesc": "ok",
                                       "CallbackMetadata": {"Item": [{"Name": "MpesaReceiptNumber", "Value": "SIM123"},
                                                                      {"Name": "Amount", "Value": 100}]}}}}
        tx = await mp.handle_callback(db, cb)
        await db.commit()
        assert tx.status == MpesaTxStatus.SUCCESS and tx.mpesa_receipt_number == "SIM123"


@DB
@pytest.mark.asyncio
async def test_esign_tick_reconciles_open_envelopes_and_dead_letters_failures(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.m48_esign import ESignEnvelope
    from app.models.m52_reliability import M52DeadLetter
    from app.services import esign_provider_service as esp, m52_reconcile as rc
    async with AsyncSessionLocal() as db:
        e = ESignEnvelope(provider="DOCUSIGN", mode="SIMULATED", idempotency_key=f"t-{uuid.uuid4().hex}", source_type="QUOTATION",
                          source_id=uuid.uuid4(), source_ref="Q-1 v1", source_fingerprint="f" * 64, snapshot_pdf=b"%PDF", snapshot_sha256="a" * 64,
                          signer_name="Amina", signer_email="amina@example.com", status="SENT", timeline=[])
        db.add(e)
        await db.commit()
        eid = e.id
    seen = []

    async def ok(db, env_id, via, actor=None):
        seen.append(env_id)
    monkeypatch.setattr(esp, "reconcile", ok)
    async with AsyncSessionLocal() as db:
        await rc.esign_open_tick(db)
    assert eid in seen

    async def boom(db, env_id, via, actor=None):
        raise RuntimeError("provider outage")
    monkeypatch.setattr(esp, "reconcile", boom)
    async with AsyncSessionLocal() as db:
        await rc.esign_open_tick(db)
        row = (await db.execute(select(M52DeadLetter).where(M52DeadLetter.idempotency_key == f"esign-r:{eid}"))).scalar_one()
    assert row.source == "esign_reconcile" and row.status == "OPEN"
    from app.services import reliability_service as rel
    assert "esign_reconcile" in rel.REPLAYERS and "mpesa_status_query" in rel.REPLAYERS and "mpesa_stk_push" not in rel.REPLAYERS


@DB
@pytest.mark.asyncio
async def test_poster_file_is_deleted_only_after_commit(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.services import m51_storage as st
    monkeypatch.setattr(settings, "MEDIA_STORAGE_PATH", str(tmp_path))
    k1, k2 = "b" * 32, "c" * 32
    (tmp_path / k1).write_bytes(b"x")
    (tmp_path / k2).write_bytes(b"x")
    async with AsyncSessionLocal() as db:
        await db.execute(text("SELECT 1"))
        db.sync_session.info.setdefault(st._POSTER_KEY, set()).add(k1)
        await db.rollback()
        assert (tmp_path / k1).exists()                    # rolled back: the row still points at the file
        db.sync_session.info.setdefault(st._POSTER_KEY, set()).add(k2)
        await db.execute(text("SELECT 1"))
        assert (tmp_path / k2).exists()                    # not before the commit
        await db.commit()
    assert not (tmp_path / k2).exists() and (tmp_path / k1).exists()


@DB
@pytest.mark.asyncio
async def test_a06_a_retried_push_keeps_its_first_checkout_so_a_late_payment_settles_and_a_second_payment_is_flagged(monkeypatch):
    """Own audit A06: a retry replaced the CheckoutRequestID, so a late SUCCESS for the first prompt matched no transaction (the
    customer paid, the transaction stayed open); and when both prompts were paid the second SUCCESS was dropped as a duplicate.
    The earlier checkout ids are kept: the first prompt's payment settles the transaction, a second payment goes to reconciliation."""
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationMpesaTransaction as T, MpesaTxStatus
    from app.services import mpesa_daraja_service as mp
    from app.services import reliability_service as rel
    ck1, ck2 = (f"ws_CO_{uuid.uuid4().hex[:20]}" for _ in range(2))
    async with AsyncSessionLocal() as db:
        t = T(phone_number="254700000002", amount=Decimal("250"), merchant_reference=f"POVU-{uuid.uuid4().hex[:6]}",
              checkout_request_id=ck1, status=MpesaTxStatus.CANCELLED)      # a status query said "timed out"
        db.add(t)
        await db.commit()
        tid = t.id

    async def push(**kw):
        return ck2, "mr-2", {"CheckoutRequestID": ck2, "ResponseCode": "0", "_simulated": True}
    monkeypatch.setattr(mp, "_stk_push_request", push)
    flagged = []

    async def isolated(source, key, **kw):
        flagged.append((source, key, kw.get("error_code")))
    monkeypatch.setattr(rel, "record_isolated", isolated)
    async with AsyncSessionLocal() as db:
        await mp.retry_transaction(db, tid)
        await db.commit()

    def cb(ck, receipt):
        return {"Body": {"stkCallback": {"CheckoutRequestID": ck, "ResultCode": 0, "ResultDesc": "ok",
                                         "CallbackMetadata": {"Item": [{"Name": "MpesaReceiptNumber", "Value": receipt},
                                                                        {"Name": "Amount", "Value": 250}]}}}}
    async with AsyncSessionLocal() as db:                    # the customer approves the FIRST prompt after all
        await mp.handle_callback(db, cb(ck1, "SIMA06A"))
        await db.commit()
    async with AsyncSessionLocal() as db:
        tx = await db.get(T, tid)
        assert (tx.status, tx.mpesa_receipt_number) == (MpesaTxStatus.SUCCESS, "SIMA06A"), (tx.status, tx.mpesa_receipt_number, flagged)
    async with AsyncSessionLocal() as db:                    # ... and the second prompt too: money moved twice
        await mp.handle_callback(db, cb(ck2, "SIMA06B"))
        await db.commit()
    async with AsyncSessionLocal() as db:
        tx = await db.get(T, tid)
        assert (tx.status, tx.mpesa_receipt_number) == (MpesaTxStatus.SUCCESS, "SIMA06A")
    assert [f for f in flagged if f[2] == "second_payment"], flagged
