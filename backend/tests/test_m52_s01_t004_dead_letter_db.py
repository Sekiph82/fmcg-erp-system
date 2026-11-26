"""M52.S01.T004 dead letters, safe replay, unknown-outcome reconciliation, admin API (DB part needs M52_DB=1).
Synthetic data only; no network (replayers are in-process fakes)."""
import asyncio
import os
import uuid
from types import SimpleNamespace

import httpx
import pytest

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
    from app.services import reliability_service as rel
    rel.REPLAYERS.pop("fake_src", None)
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def _record(kind="FAILED", payload=None):
    from app.db.session import AsyncSessionLocal
    from app.services import reliability_service as rel
    key = f"t:{uuid.uuid4().hex}"
    async with AsyncSessionLocal() as db:
        row = await rel.record(db, "fake_src", key, kind=kind, provider="demo-sms", reference_type="msg", reference_id="m1",
                               payload=payload or {"to": "+254700111222", "api_key": "sk_live_abcdef123456", "text": "Hello POVU"},
                               error="HTTP 503 from https://u:pw123@sms.example.com/send?token=abc123", error_code="503")
        await db.commit()
        return row.id, key


@DB
@pytest.mark.asyncio
async def test_record_is_idempotent_redacted_and_marks_local_simulated(monkeypatch):
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.m52_reliability import M52DeadLetter
    from app.services import reliability_service as rel
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    dl_id, key = await _record()
    async with AsyncSessionLocal() as db:
        again = await rel.record(db, "fake_src", key, provider="demo-sms", error="HTTP 503")
        await db.commit()
        row = await db.get(M52DeadLetter, dl_id)
    assert again.id == dl_id and row.attempts == 2                       # one row per failing unit of work
    assert row.mode == "LOCAL_SIMULATED" and rel.out(row)["simulated"] is True
    flat = str(row.payload) + (row.error_message or "")
    for leak in ("sk_live", "+254700111222", "pw123", "abc123"):
        assert leak not in flat
    assert row.payload["text"] == "Hello POVU"
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "live")
    assert rel.current_mode() == "REAL"


@DB
@pytest.mark.asyncio
async def test_concurrent_replays_run_the_side_effect_once():
    from app.db.session import AsyncSessionLocal
    from app.services import reliability_service as rel
    dl_id, _ = await _record()
    runs = []

    async def fake(db, row):
        runs.append(row.id)
        await asyncio.sleep(0.1)
        return "OK"
    rel.register_replayer("fake_src", fake)

    async def click():
        async with AsyncSessionLocal() as db:
            try:
                return (await rel.replay(db, dl_id, "ops")).status
            except rel.ReliabilityError as e:
                return f"refused:{e.status}"
    res = await asyncio.gather(click(), click(), click())
    assert len(runs) == 1                                               # no duplicate side effect
    assert sorted(res).count("REPLAYED") == 1 and all(r in ("REPLAYED",) or r.startswith("refused") for r in res)


@DB
@pytest.mark.asyncio
async def test_unknown_outcome_is_never_replayed_until_a_person_reconciles_it():
    from app.db.session import AsyncSessionLocal
    from app.services import reliability_service as rel
    dl_id, _ = await _record(kind="UNKNOWN_OUTCOME")
    runs = []

    async def fake(db, row):
        runs.append(1)
        return "OK"
    rel.register_replayer("fake_src", fake)
    async with AsyncSessionLocal() as db:
        with pytest.raises(rel.ReliabilityError, match="unknown"):
            await rel.replay(db, dl_id, "ops")
        with pytest.raises(rel.ReliabilityError):
            await rel.reconcile(db, dl_id, "ops", delivered=False, note=" ")        # a note is mandatory
        row = await rel.reconcile(db, dl_id, "ops", delivered=False, note="Checked the provider console: nothing received.")
        assert row.status == "OPEN"
        row = await rel.replay(db, dl_id, "ops")
        assert row.status == "REPLAYED" and runs == [1]
    other, _ = await _record(kind="UNKNOWN_OUTCOME")
    async with AsyncSessionLocal() as db:
        row = await rel.reconcile(db, other, "ops", delivered=True, note="Delivered per provider dashboard.")
        assert row.status == "RECONCILED_DELIVERED"
        with pytest.raises(rel.ReliabilityError):
            await rel.replay(db, other, "ops")                                       # closed: nothing is sent again
    assert runs == [1]


@DB
@pytest.mark.asyncio
async def test_failed_or_crashing_replay_returns_to_open_or_to_unknown():
    from app.db.session import AsyncSessionLocal
    from app.services import reliability_service as rel
    a, _ = await _record()
    b, _ = await _record()
    outcomes = {a: "FAILED: HTTP 502", b: RuntimeError("socket closed after send")}

    async def fake(db, row):
        o = outcomes[row.id]
        if isinstance(o, Exception):
            raise o
        return o
    rel.register_replayer("fake_src", fake)
    async with AsyncSessionLocal() as db:
        ra = await rel.replay(db, a, "ops")
        rb = await rel.replay(db, b, "ops")
    assert ra.status == "OPEN" and ra.attempts == 2                 # can be tried again
    assert rb.status == "NEEDS_RECONCILIATION"                      # ambiguous: never blindly re-sent


@DB
@pytest.mark.asyncio
async def test_admin_api_permissions_audit_and_events():
    from fastapi import FastAPI
    from app.api.v1.endpoints.reliability import router
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.models.user import User
    from app.services import reliability_service as rel

    async def fake(db, row):
        return "OK"
    rel.register_replayer("fake_src", fake)
    dl_id, _ = await _record()
    async with AsyncSessionLocal() as db:
        u = User(username=f"ops-{uuid.uuid4().hex[:6]}", email=f"ops-{uuid.uuid4().hex[:6]}@povu-demo.test", full_name="Ops", hashed_password="x", is_active=True)
        db.add(u)
        await db.commit()
        uid, uname = u.id, u.username

    def user(*codes):
        perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
        return SimpleNamespace(id=uid, username=uname, email="ops@povu-demo.test", full_name="Ops", is_superuser=False, access_scopes=[],
                               roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])

    def client(u):
        app = FastAPI()
        app.include_router(router, prefix="/api/v1/reliability")
        app.dependency_overrides[get_current_user] = lambda: u
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp.test")
    async with client(user()) as c:
        assert (await c.get("/api/v1/reliability/dead-letters")).status_code == 403
    async with client(user("audit.view")) as c:
        r = await c.get(f"/api/v1/reliability/dead-letters?source=fake_src")
        assert r.status_code == 200 and any(i["id"] == str(dl_id) for i in r.json()["items"])
        assert (await c.post(f"/api/v1/reliability/dead-letters/{dl_id}/replay")).status_code == 403     # viewing is not replaying
        assert (await c.get("/api/v1/reliability/summary")).json()["mode_label"] in ("LOCAL_SIMULATED", "REAL", "OFF")
    async with client(user("audit.view", "integrations.edit")) as c:
        r = await c.post(f"/api/v1/reliability/dead-letters/{dl_id}/replay")
        assert r.status_code == 200 and r.json()["status"] == "REPLAYED"
        assert (await c.post(f"/api/v1/reliability/dead-letters/{dl_id}/replay")).status_code == 409    # second click: refused
        d = (await c.get(f"/api/v1/reliability/dead-letters/{dl_id}")).json()
    assert [e["action"] for e in d["events"]][:2] == ["RECORDED", "REPLAY_STARTED"] and "REPLAY_OK" in [e["action"] for e in d["events"]]
    assert "sk_live" not in str(d)
    from sqlalchemy import select
    from app.models.audit_log import AuditLog
    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(AuditLog.id).where(AuditLog.event_type == "DEAD_LETTER_REPLAYED", AuditLog.target_id == str(dl_id)))).first()


@DB
@pytest.mark.asyncio
async def test_stuck_replay_becomes_unknown_after_a_crash():
    from datetime import datetime, timedelta, timezone
    from app.db.session import AsyncSessionLocal
    from app.models.m52_reliability import M52DeadLetter
    from app.services import reliability_service as rel
    dl_id, _ = await _record()
    async with AsyncSessionLocal() as db:
        row = await db.get(M52DeadLetter, dl_id)
        row.status, row.last_failed_at = "REPLAYING", datetime.now(timezone.utc) - timedelta(minutes=30)
        await db.commit()
        assert await rel.recover_stuck(db) >= 1
        await db.commit()
        row = await db.get(M52DeadLetter, dl_id, populate_existing=True)
    assert row.status == "NEEDS_RECONCILIATION"
