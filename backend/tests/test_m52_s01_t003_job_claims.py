"""M52.S01.T003 worker/job safety. DB part needs the disposable PostgreSQL (flag M52_DB=1, DATABASE_URL on it).
Two concurrent "workers" (separate sessions) run the same job tick: every unit of work must be done exactly once, and one
failing unit must not undo or re-send the units already finished. Synthetic data only."""
import asyncio
import os
import pathlib
import re
import uuid

import pytest

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
APP = pathlib.Path(__file__).resolve().parents[1] / "app"


@pytest.fixture(autouse=True)
async def _cleanup():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def _seed_attempts(n):
    from app.db.session import AsyncSessionLocal
    from app.models.webhook import DeliveryAttempt, DeliveryStatus, EventLog, Subscription
    code = f"t.m52.{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as db:
        ev = EventLog(event_code=code, module="testing", payload={})
        sub = Subscription(name=f"m52 {code}", endpoint_url="https://hooks.example.com/m52", event_codes=[code], active_flag=True)
        db.add_all([ev, sub])
        await db.flush()
        ids = []
        for i in range(n):
            a = DeliveryAttempt(event_log_id=ev.id, subscription_id=sub.id, attempt_no=1, status=DeliveryStatus.PENDING)
            db.add(a)
            await db.flush()
            ids.append(a.id)
        await db.commit()
    return ids


@DB
@pytest.mark.asyncio
async def test_two_workers_deliver_every_webhook_attempt_exactly_once(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.webhook import DeliveryStatus
    from app.services import webhook_service as ws
    ids = await _seed_attempts(14)
    sent: list = []

    async def fake(db, attempt, event_log, sub):
        sent.append(attempt.id)
        await asyncio.sleep(0.02)           # long enough for the other worker to look at the queue
        attempt.status = DeliveryStatus.SENT
        await db.flush()
    monkeypatch.setattr(ws, "_deliver_attempt", fake)

    async def worker():
        async with AsyncSessionLocal() as db:
            return await ws.process_pending_deliveries(db, limit=50)
    a, b = await asyncio.gather(worker(), worker())
    mine = [i for i in sent if i in set(ids)]
    assert sorted(mine) == sorted(ids) and len(mine) == len(set(mine))      # exactly once each, none lost
    assert a + b >= 14


@DB
@pytest.mark.asyncio
async def test_one_failing_webhook_attempt_does_not_roll_back_or_resend_the_others(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.webhook import DeliveryAttempt, DeliveryStatus
    from app.services import webhook_service as ws
    from sqlalchemy import select
    ids = await _seed_attempts(4)
    calls: list = []

    async def fake(db, attempt, event_log, sub):
        calls.append(attempt.id)
        if len(calls) == 3:
            raise RuntimeError("flush failed")      # e.g. a subscriber answered with something the database refuses
        attempt.status = DeliveryStatus.SENT
        await db.flush()
    monkeypatch.setattr(ws, "_deliver_attempt", fake)
    async with AsyncSessionLocal() as db:
        await ws.process_pending_deliveries(db, limit=50)
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(DeliveryAttempt.id, DeliveryAttempt.status).where(DeliveryAttempt.id.in_(ids)))).all()
    sent = [r for r in rows if r.status == DeliveryStatus.SENT]
    assert len(sent) == 2                         # the two before the failure stay SENT (committed), they are not re-sent
    assert len(calls) == 3


@DB
@pytest.mark.asyncio
async def test_two_workers_never_run_the_same_scheduled_data_sync(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition
    from app.services import data_sync_service as ds
    name = f"m52-sync-{uuid.uuid4().hex[:8]}"
    from app.models.user import User
    async with AsyncSessionLocal() as db:
        owner = User(username=f"m52own-{uuid.uuid4().hex[:6]}", email=f"m52own-{uuid.uuid4().hex[:6]}@povu-demo.test", full_name="Owner",
                     hashed_password="x", is_active=True, is_superuser=True)       # M60: scheduled runs execute as the creator
        db.add(owner)
        await db.flush()
        db.add(SyncDefinition(name=name, direction="OUT", source_kind="HTTP_JSON", source_url="https://erp.example.com/x", target="products",
                              key_field="sku", mapping=[], every_minutes=15, next_run_at=None, active=True, created_by=owner.username))
        await db.commit()
    runs: list = []

    async def fake_out(db, s, dry_run, user, **_):
        if s.name == name:
            runs.append(s.name)
            await asyncio.sleep(0.05)
    monkeypatch.setattr(ds, "run_out", fake_out)

    async def worker():
        async with AsyncSessionLocal() as db:
            return await ds.tick(db)
    await asyncio.gather(worker(), worker(), worker())
    assert runs == [name]                          # claimed once: a live lease keeps the other workers away until the run completes


# ── structural guards (no DB): the patterns the audit found must not come back ─────────────────────────────────

def _src(rel):
    return (APP / rel).read_text(encoding="utf-8")


def test_loops_commit_per_claimed_row_not_per_batch():
    # a commit releases FOR UPDATE locks, so batch-claim followed by per-row commit lets a second worker take the same rows
    for rel, needle in [("services/webhook_service.py", "limit(1).with_for_update(skip_locked=True)"),
                        ("services/messaging_service.py", "limit(1).with_for_update(skip_locked=True)"),
                        ("services/transcription_service.py", "limit(1).with_for_update(skip_locked=True)")]:
        assert needle in _src(rel), rel
    social = _src("services/social_service.py")
    assert "populate_existing" in social and "SocialPost.id == pid" in social


def test_crm_automation_loop_isolates_every_stage():
    src = _src("services/crm_automation_service.py")
    loop = src[src.index("async def run_crm_automation"):src.index("def _aware")]
    assert loop.count("await stage(") >= 9 and "async def stage" in loop


def test_every_background_loop_started_in_main_has_an_audited_claim():
    """docs/JOBS_AUDIT.md must mention each lifespan task name, so adding a loop without auditing it fails here."""
    main = _src("main.py")
    names = re.findall(r'name="([a-z-]+)"', main) + re.findall(r'\("([a-z-]+)", run_', _src("worker.py"))   # M57.S01.T013
    assert len(names) >= 12
    doc = (APP.parents[1] / "docs" / "JOBS_AUDIT.md").read_text(encoding="utf-8")
    missing = [n for n in names if n not in doc]
    assert not missing, f"unaudited background tasks: {missing}"
