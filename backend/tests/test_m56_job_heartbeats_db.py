"""M56.S05.T001 job heartbeats on a disposable DB (ECO_DB=1), app as a NON-superuser role: a real hub_tick pass and CRM-loop stage
record their last success; GET /api/v1/ops/job-heartbeats answers 404 without / with a wrong token or when no token is configured,
and with the token returns job names and timestamps only; a job that stopped succeeding shows as stale; a failing job records its
failure and stays stale."""
import asyncio
import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
ROLE, ROLE_PW = "m56hb_app", "m56hbapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)

TOKEN = "m56-ops-heartbeat-token"
URL = "/api/v1/ops/job-heartbeats"
pytestmark = pytest.mark.asyncio


async def _setup():
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        await c.execute(text(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN "
                             f"CREATE ROLE {ROLE} LOGIN PASSWORD '{ROLE_PW}' NOSUPERUSER NOBYPASSRLS; END IF; END $$"))
        for g in ("GRANT USAGE ON SCHEMA public TO {r}", "GRANT ALL ON ALL TABLES IN SCHEMA public TO {r}",
                  "GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {r}", "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {r}"):
            await c.execute(text(g.format(r=ROLE)))
        from app.db import tenancy as T
        await c.run_sync(lambda b: T.revoke_app_role_writes(b, ROLE))
        company = (await c.execute(text("SELECT id FROM companies ORDER BY is_default DESC LIMIT 1"))).scalar_one()
    await eng.dispose()
    return company


@pytest.fixture(scope="module")
def company():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if RUN:
        from app.db.session import engine
        await engine.dispose()


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


async def get(token=None):
    from app.main import app
    h = {"Authorization": f"Bearer {token}"} if token is not None else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m56hb.test") as c:
        return await c.get(URL, headers=h)


async def test_token_gate(company, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "OPS_HEARTBEAT_TOKEN", "")
    assert (await get(TOKEN)).status_code == 404                     # not configured: off
    monkeypatch.setattr(settings, "OPS_HEARTBEAT_TOKEN", TOKEN)
    assert (await get()).status_code == 404
    assert (await get("wrong")).status_code == 404
    assert (await get(TOKEN)).status_code == 200


async def test_real_tick_beats_and_stale_job(company, monkeypatch):
    from app.core.config import settings
    from app.core.tenant_context import company_context
    from app.services import hub_tick, job_heartbeats
    monkeypatch.setattr(settings, "OPS_HEARTBEAT_TOKEN", TOKEN)
    t0 = datetime.now(timezone.utc)
    with company_context(company):
        await hub_tick.tick()                                        # a real pass of every hub job
    rows = {r.job: r for r in await _sql("SELECT job, last_success_at, last_failure_at FROM ops_job_heartbeats")}
    ok = {"hub." + j.__name__.lstrip("_") for j in hub_tick.JOBS}
    assert ok <= set(rows) and all(rows[j].last_success_at >= t0 - timedelta(seconds=1) for j in ok)
    await job_heartbeats.beat("crm.outbound_mail")                   # what the CRM loop stage records after a pass
    # a job that stopped: its last success is older than 15 minutes
    await _sql("UPDATE ops_job_heartbeats SET last_success_at = now() - interval '20 minutes' WHERE job = 'hub.sla'")
    r = await get(TOKEN)
    body = r.json()
    assert r.status_code == 200 and "hub.sla" in body["stale"] and body["stale_count"] == len(body["stale"])
    assert "crm.outbound_mail" not in body["stale"]
    for j in body["jobs"]:                                           # names and timestamps only
        assert set(j) == {"job", "last_success_at", "last_failure_at", "stale"}
    assert set(body) == {"checked_at", "stale_count", "stale", "jobs"}


async def test_failing_job_records_failure_and_stays_stale(company, monkeypatch):
    from app.core.config import settings
    from app.core.tenant_context import company_context
    from app.services import hub_tick
    monkeypatch.setattr(settings, "OPS_HEARTBEAT_TOKEN", TOKEN)

    async def _broken(db):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(hub_tick, "JOBS", [_broken])
    with company_context(company):
        await hub_tick.tick()                                        # never raises: the loop goes on
    row = (await _sql("SELECT last_success_at, last_failure_at FROM ops_job_heartbeats WHERE job = 'hub.broken'"))[0]
    assert row.last_success_at is None and row.last_failure_at is not None
    assert "hub.broken" in (await get(TOKEN)).json()["stale"]
