"""M56.S06.T002 outbound AI voice campaigns on a disposable DB (ECO_DB=1), app as a NON-superuser role, through the real staff API
(`/api/v1/voice-campaigns`), the internal worker API (`/api/v1/voice-ai`) and the hub job, against the local LiveKit SIP simulator.
Synthetic POVU data only; no LiveKit, no carrier, no model. The clock is pinned to Monday 2026-12-07 10:00 Nairobi time.

Covers: two-person flow approval and only approved flows start; pause/resume idempotent; a DNC number is never dialled; nothing is
dialled outside calling hours (deferred, not lost); a replayed attempt never dials twice and the slot limit holds; an unanswered call
creates no voice session and frees its slot (retry later); collections call: a non-owner hears no bill details, the owner's promise
becomes a PTP on the dunning case, a dispute marks the case DISPUTED and queues a callback; the wrap-up draft is confirmed by a person
into the CallLog notes.
"""
import asyncio
import os
import uuid
from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
ROLE, ROLE_PW = "m56vc_app", "m56vcapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

TOKEN = "m56-voice-campaign-token"
MONDAY = datetime(2026, 12, 7, 7, 0, tzinfo=timezone.utc)          # 10:00 EAT
SUNDAY = datetime(2026, 12, 6, 7, 0, tzinfo=timezone.utc)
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

    from sqlalchemy import select

    from app.core.security import hash_password
    from app.db import tenancy as T
    from app.db.base import Base
    from app.models.company import Company, UserCompanyAccess
    from app.models.dunning import DunningCase, DunningCaseStatus
    from app.models.m49_voice import VoiceQueue
    from app.models.role import Permission, Role
    from app.models.sales import Customer, CustomerChannel
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6].upper()
    n = str(int(s, 16) % 1_000_000).zfill(6)
    w = {"s": s, "n": n}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()

        async def perm(code):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            return p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        role = Role(name=f"m56-vc-{s}", description="synthetic", permissions=[await perm("crm.view_all"), await perm("crm.edit_all")])
        users = {}
        for key in ("ed1", "ed2"):
            u = User(email=f"m56vc-{key}-{s}@example.com", username=f"m56vc{key}{s}", full_name=f"POVU {key}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[role])
            db.add(u)
            users[key] = u
        duka = Customer(code=f"DUKA-{s}", name=f"Duka Bora {s}", channel=CustomerChannel.RETAIL, currency="KES")
        q = VoiceQueue(name=f"POVU collections {s}", direction="OUTBOUND", member_user_ids=[], language="en")
        db.add_all([duka, q])
        await db.flush()
        cases = []
        for i in range(3):
            cs = DunningCase(case_no=f"DC-{s}-{i}", customer_id=duka.id, case_status=DunningCaseStatus.OPEN,
                             total_overdue_amount=48500, oldest_due_date=date(2026, 11, 20))
            db.add(cs)
            cases.append(cs)
        await db.flush()
        for u in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=A.id, is_default=True))
        await db.commit()
        w.update(A=A.id, queue=q.id, duka=duka.id, cases=[c.id for c in cases], **{k: u.id for k, u in users.items()})
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


@pytest.fixture(autouse=True)
def sim(monkeypatch):
    if not RUN:
        pytest.skip("ECO_DB not set")
    from app.core import provider_http
    from app.core.config import settings
    from app.services import voice_ai_service, voice_campaign_service
    from tests.provider_sim.livekit_sip_app import create_app, sim_settings
    app = create_app()
    for k, v in {**sim_settings("http://livekit.test"), "VOICE_AI_TOKEN": TOKEN, "PROVIDER_EGRESS": "local"}.items():
        monkeypatch.setattr(settings, k, v)
    for m in (voice_ai_service, voice_campaign_service):
        monkeypatch.setattr(m, "_now", lambda: MONDAY)
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    yield app
    provider_http.set_test_transport(None)


@pytest.fixture(autouse=True)
async def _isolate():
    if RUN:                                             # a campaign left running by an earlier test must not dial here
        await _sql("UPDATE voice_campaigns SET status = 'DONE'")
    yield
    if RUN:
        from app.db.session import engine
        await engine.dispose()                          # each test has its own event loop


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


def staff(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m56vc.test", headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


async def worker(path, body):
    from app.main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://voice-agent.internal") as c:
        return await c.post("/api/v1/voice-ai" + path, json=body, headers={"Authorization": f"Bearer {TOKEN}"})


async def sim_calls(app) -> list:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://livekit.test") as c:
        return (await c.get("/_control/calls")).json()


async def tick(world, now=MONDAY, monkeypatch=None):
    from app.core.tenant_context import company_context
    from app.services import hub_tick, voice_campaign_service
    if monkeypatch:
        monkeypatch.setattr(voice_campaign_service, "_now", lambda: now)
    with company_context(world["A"]):
        await hub_tick.tick()


def phone(world, i):
    return f"+2547{i}{world['n']}{i}{i}"[:13]


async def campaign(world, contacts, flow="early_collections", **kw):
    from app.services import voice_flow
    async with staff(world["ed1"]) as c1, staff(world["ed2"]) as c2:
        f = (await c1.post("/api/v1/voice-campaigns/flows", json={"spec": voice_flow.seed(flow)})).json()
        assert (await c2.post(f"/api/v1/voice-campaigns/flows/{f['id']}/approve")).status_code == 200
        body = {"name": f"POVU {flow} {uuid.uuid4().hex[:4]}", "flow_id": f["id"], "consent_basis": "POVU account terms, clause 7",
                "days": "0123456", **kw}
        r = await c1.post("/api/v1/voice-campaigns", json=body)
        assert r.status_code == 200, r.text
        cid = r.json()["id"]
        assert (await c1.post(f"/api/v1/voice-campaigns/{cid}/contacts", json={"contacts": contacts})).status_code == 200
        assert (await c1.post(f"/api/v1/voice-campaigns/{cid}/start")).status_code == 200
    return cid


async def attempts(cid):
    return await _sql("SELECT a.id, a.status, c.phone, c.state FROM voice_campaign_attempts a JOIN voice_campaign_contacts c "
                      "ON c.id = a.contact_id WHERE a.campaign_id = :c ORDER BY a.created_at", c=cid)


async def test_two_person_approval_and_idempotent_pause_resume(world):
    from app.services import voice_flow
    async with staff(world["ed1"]) as c1, staff(world["ed2"]) as c2:
        f = (await c1.post("/api/v1/voice-campaigns/flows", json={"spec": voice_flow.seed("lead_qualification")})).json()
        assert f["status"] == "DRAFT"
        bad = dict(voice_flow.seed("lead_qualification"), surprise=1)
        assert (await c1.post("/api/v1/voice-campaigns/flows", json={"spec": bad})).status_code == 422
        r = await c1.post(f"/api/v1/voice-campaigns/flows/{f['id']}/approve")
        assert r.status_code == 409 and "someone other" in r.json()["detail"]
        cid = (await c1.post("/api/v1/voice-campaigns", json={"name": "POVU leads", "flow_id": f["id"],
                                                               "consent_basis": "opted in at POVU trade fair"})).json()["id"]
        r = await c1.post(f"/api/v1/voice-campaigns/{cid}/start")
        assert r.status_code == 409 and "not approved" in r.json()["detail"]
        assert (await c2.post(f"/api/v1/voice-campaigns/flows/{f['id']}/approve")).json()["status"] == "APPROVED"
        for action, want in (("start", "RUNNING"), ("start", "RUNNING"), ("pause", "PAUSED"), ("pause", "PAUSED"),
                             ("resume", "RUNNING"), ("finish", "DONE")):
            r = await c1.post(f"/api/v1/voice-campaigns/{cid}/{action}")
            assert r.status_code == 200 and r.json()["status"] == want, (action, r.text)
        assert (await c1.post(f"/api/v1/voice-campaigns/{cid}/resume")).status_code == 409
        assert (await c1.post(f"/api/v1/voice-campaigns/{cid}/dance")).status_code == 422


async def test_dnc_never_dialled_and_out_of_hours_deferred(world, sim, monkeypatch):
    p1, p2 = phone(world, 1), phone(world, 2)
    async with staff(world["ed1"]) as c1:
        r = await c1.post("/api/v1/voice-campaigns/dnc", json={"phone": p1, "reason": "asked not to be called"})
        assert r.status_code == 200 and r.json()["phone"] == p1
        assert (await c1.post("/api/v1/voice-campaigns/dnc", json={"phone": "0712"})).status_code == 422
    cid = await campaign(world, [{"phone": p1}, {"phone": p2}], days="012345")
    await tick(world, SUNDAY, monkeypatch)                                   # Sunday is off
    assert await sim_calls(sim) == [] and await attempts(cid) == []
    await tick(world, datetime(2026, 12, 7, 17, 30, tzinfo=timezone.utc), monkeypatch)   # Monday 20:30 EAT, after hours
    assert await sim_calls(sim) == []
    await tick(world, MONDAY, monkeypatch)
    calls = await sim_calls(sim)
    assert [c["sip_call_to"] for c in calls] == [p2] and calls[0]["participant_attributes"]["povu.agent"] == "povu-voice"
    st = {r.phone: r.state for r in await _sql("SELECT phone, state FROM voice_campaign_contacts WHERE campaign_id = :c", c=cid)}
    assert st == {p1: "DNC", p2: "DIALING"}


async def test_replay_never_double_dials_and_unanswered_frees_the_slot(world, sim):
    p3, p4 = phone(world, 3), phone(world, 4)
    cid = await campaign(world, [{"phone": p3}, {"phone": p4}], max_concurrent=1, max_attempts=2)
    await tick(world)
    await tick(world)                                                        # slot busy: nothing more
    rows = await attempts(cid)
    assert len(rows) == 1 and rows[0].status == "DIALING" and len(await sim_calls(sim)) == 1
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import voice_campaign_service as vcs
    with company_context(world["A"]):
        async with AsyncSessionLocal() as db:
            assert await vcs.dial(db, rows[0].id) is False                    # replay of the same attempt id
    assert len(await sim_calls(sim)) == 1
    aid = str(rows[0].id)
    assert (await worker(f"/attempts/{aid}/result", {"status": "NO_ANSWER"})).json()["status"] == "NO_ANSWER"
    assert (await worker(f"/attempts/{aid}/result", {"status": "ANSWERED"})).json()["status"] == "NO_ANSWER"   # late replay: no-op
    assert (await worker(f"/attempts/{aid}/result", {"status": "MAYBE"})).status_code == 422
    r = await worker(f"/attempts/{aid}/session", {"room": f"camp-{aid}"})
    assert r.status_code == 409 and "not answered" in r.json()["detail"]
    assert not await _sql("SELECT 1 FROM voice_ai_sessions WHERE attempt_id = :a", a=aid)
    c = (await _sql("SELECT state, next_attempt_at FROM voice_campaign_contacts WHERE phone = :p AND campaign_id = :c", p=rows[0].phone, c=cid))[0]
    assert c.state == "PENDING" and c.next_attempt_at > MONDAY                # retried later, not now
    await tick(world)
    assert [x.phone for x in await attempts(cid)] == [rows[0].phone, ({p3, p4} - {rows[0].phone}).pop()]
    assert (await worker(f"/attempts/{uuid.uuid4()}/result", {"status": "BUSY"})).status_code == 404


async def answered_call(world, sim, case_idx, n):
    p = phone(world, n)
    cid = await campaign(world, [{"phone": p, "customer_id": str(world["duka"]), "dunning_case_id": str(world["cases"][case_idx])}])
    await tick(world)
    aid = str((await attempts(cid))[0].id)
    assert (await worker(f"/attempts/{aid}/result", {"status": "ANSWERED"})).status_code == 200
    r = await worker(f"/attempts/{aid}/session", {"room": f"camp-{aid}"})
    assert r.status_code == 200, r.text
    again = await worker(f"/attempts/{aid}/session", {"room": f"camp-{aid}"})   # worker restarted: same session
    assert again.json()["session_id"] == r.json()["session_id"]
    return cid, aid, r.json(), p


async def say(sid, words):
    r = await worker(f"/sessions/{sid}/turn", {"text": words})
    assert r.status_code == 200, r.text
    return r.json()


async def test_collections_non_owner_hears_nothing(world, sim):
    cid, aid, st, p = await answered_call(world, sim, 0, 5)
    assert "48,500" not in st["text"]
    r = await say(st["session_id"], "Wrong number")
    assert "48,500" not in r["text"] and "overdue" not in r["text"].lower() and r["action"] == "end"
    row = (await _sql("SELECT a.status, a.wrapup_draft, c.state, l.transcript, l.direction FROM voice_campaign_attempts a JOIN "
                      "voice_campaign_contacts c ON c.id = a.contact_id JOIN voice_ai_sessions s ON s.id = a.session_id JOIN call_logs l "
                      "ON l.id = s.call_id WHERE a.id = :a", a=aid))[0]
    assert row.status == "COMPLETED" and row.state == "DONE" and row.wrapup_draft and row.direction == "OUTBOUND"
    assert "48,500" not in row.transcript and "Caller: Wrong number" in row.transcript


async def test_collections_promise_becomes_a_ptp_and_wrapup_is_confirmed(world, sim):
    cid, aid, st, p = await answered_call(world, sim, 1, 6)
    r = await say(st["session_id"], "Yes, speaking")
    assert "KES 48,500.00" in r["text"] and "17 days" in r["text"]
    r = await say(st["session_id"], "I can pay on Friday")
    assert "2026-12-11" in r["text"] and r["action"] == "end"
    ptp = (await _sql("SELECT p.promised_date, p.promised_amount, c.case_status FROM dunning_ptps p JOIN dunning_cases c ON c.id = p.case_id "
                      "WHERE p.case_id = :c", c=world["cases"][1]))
    assert len(ptp) == 1 and ptp[0].promised_date == date(2026, 12, 11) and ptp[0].case_status == "PROMISE_TO_PAY"
    async with staff(world["ed2"]) as c2:
        lst = (await c2.get(f"/api/v1/voice-campaigns/{cid}/attempts")).json()
        assert lst[0]["status"] == "COMPLETED" and "promise date: 2026-12-11" in lst[0]["wrapup_draft"]
        r = await c2.post(f"/api/v1/voice-campaigns/attempts/{aid}/wrapup", json={"text": "Promised KES 48,500 on 2026-12-11."})
        assert r.status_code == 200
    notes = (await _sql("SELECT l.notes FROM voice_campaign_attempts a JOIN voice_ai_sessions s ON s.id = a.session_id "
                        "JOIN call_logs l ON l.id = s.call_id WHERE a.id = :a", a=aid))[0].notes
    assert notes == "Promised KES 48,500 on 2026-12-11."


async def test_collections_dispute_goes_to_a_person(world, sim):
    cid, aid, st, p = await answered_call(world, sim, 2, 7)
    await say(st["session_id"], "yes")
    r = await say(st["session_id"], "I already paid this last week")
    assert r["action"] == "end"
    case = (await _sql("SELECT case_status, collector_notes FROM dunning_cases WHERE id = :c", c=world["cases"][2]))[0]
    assert case.case_status == "DISPUTED" and "already paid" in case.collector_notes
    assert await _sql("SELECT 1 FROM voice_callbacks WHERE phone_number = :p AND state = 'PENDING'", p=p)
    assert not await _sql("SELECT 1 FROM dunning_ptps WHERE case_id = :c", c=world["cases"][2])


async def test_wrapup_needs_a_finished_call(world, sim):
    cid = await campaign(world, [{"phone": phone(world, 8)}])
    await tick(world)
    aid = (await attempts(cid))[0].id
    async with staff(world["ed1"]) as c1:
        r = await c1.post(f"/api/v1/voice-campaigns/attempts/{aid}/wrapup", json={})
        assert r.status_code == 409


async def test_lost_worker_result_frees_the_slot_and_a_dial_timeout_never_rings_twice(world, sim):
    """M56 gate finding 6."""
    from datetime import timedelta
    p9, p0 = phone(world, 9), phone(world, 0)
    cid = await campaign(world, [{"phone": p9}, {"phone": p0}], max_concurrent=1)
    await tick(world)
    first = (await attempts(cid))[0]
    await _sql("UPDATE voice_campaign_attempts SET dialed_at = :t WHERE id = :a", t=MONDAY - timedelta(minutes=11), a=first.id)
    await tick(world)                                                        # no result for 11 min: the slot is freed
    rows = await attempts(cid)
    assert rows[0].status == "NO_ANSWER" and len(rows) == 2 and rows[1].status == "DIALING"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=sim), base_url="http://livekit.test") as c:
        await c.post("/_control", json={"faults": ["timeout"]})
    await _sql("UPDATE voice_campaign_attempts SET status = 'FAILED' WHERE campaign_id = :c", c=cid)   # free the slot
    await _sql("UPDATE voice_campaign_contacts SET state = 'PENDING', next_attempt_at = NULL WHERE campaign_id = :c AND phone = :p",
               c=cid, p=rows[1].phone)
    await tick(world)
    last = (await _sql("SELECT a.status, a.error, c.state FROM voice_campaign_attempts a JOIN voice_campaign_contacts c ON c.id = "
                       "a.contact_id WHERE a.campaign_id = :c ORDER BY a.created_at DESC LIMIT 1", c=cid))[0]
    assert last.status == "FAILED" and "timeout" in last.error and last.state == "EXHAUSTED"
