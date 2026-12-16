"""M56.S04.T002 missed-call text-back on a disposable DB (ECO_DB=1), app as a NON-superuser role. Synthetic POVU data only; every SMS
goes through provider_client to the local SMS simulator (tests/provider_sim/sms_app.py), never a carrier.

Covers: a missed (overflowed) inbound call queues exactly one SMS per window, a second miss only counts up; an answered call and an
agent's "call back" disposition send nothing; an opted-out number gets nothing (no provider call); a carrier failure keeps the
callback and retries after the backoff; queue language (en/sw/tr) and the team's availability preset pick the wording, with the
booking link; Africa's Talking cost is recorded and shown on the customer timeline; the sent SMS and an inbound reply form one SMS
conversation in the inbox, STOP opts out; the inbound webhook needs its secret token; company isolation; FORCE RLS.
"""
import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
ROLE, ROLE_PW = "m56tb_app", "m56tbapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

CC = "/api/v1/calls/cc"
TOKEN = "m56-sms-inbound-token"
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
    from app.models.role import Permission, Role
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6]
    w = {"s": s}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        B = Company(name=f"POVU Coast {s}", short_code=f"PT{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)

        async def perm(code):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            return p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        role = Role(name=f"m56-tb-mgr-{s}", description="synthetic",
                    permissions=[await perm(c) for c in ("crm.view", "crm.view_all", "crm.edit", "crm.edit_all")])
        users = {}
        for key, comp in (("mgr", A), ("rep", A), ("rep2", A), ("coast", B)):
            u = User(email=f"m56tb-{key}-{s}@example.com", username=f"m56tb{key}{s}", full_name=f"POVU {key}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[role])
            db.add(u)
            users[key] = (u, comp)
        await db.flush()
        for u, comp in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=comp.id, is_default=True))
        await db.execute(text("UPDATE user_role SET company_id = :b WHERE user_id = :u"), {"b": B.id, "u": users["coast"][0].id})
        await db.commit()
        w.update(A=A.id, B=B.id, A_name=A.name, **{k: u.id for k, (u, _) in users.items()})
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


@pytest.fixture
def sim(monkeypatch):
    if not RUN:
        pytest.skip("ECO_DB not set")
    from app.core import provider_http
    from app.core.config import settings
    from tests.provider_sim import sms_app
    app = sms_app.create_app()
    for k, v in {**sms_app.sim_settings("http://sms.test"), "PROVIDER_EGRESS": "local", "SMS_INBOUND_TOKEN": TOKEN,
                 "PUBLIC_APP_URL": "https://erp.povu-demo.test", "TEXTBACK_ENABLED": True, "TEXTBACK_WINDOW_MINUTES": 5}.items():
        monkeypatch.setattr(settings, k, v)
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    app.state.use_at = lambda: [monkeypatch.setattr(settings, k, v) for k, v in sms_app.sim_settings("http://sms.test", "africastalking").items()]
    yield app
    provider_http.set_test_transport(None)


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if RUN:
        from app.db.session import engine
        await engine.dispose()


async def sim_calls(app) -> list:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sms.test") as c:
        return (await c.get("/_control/calls")).json()


async def sim_fault(app, *faults):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sms.test") as c:
        await c.post("/_control", json={"faults": list(faults)})


def client(user_id=None):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m56tb.test", headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)} if user_id else {})


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


def num() -> str:
    return f"+2547{uuid.uuid4().int % 10**8:08d}"


async def in_company(company, fn):
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    with company_context(company):
        async with AsyncSessionLocal() as db:
            out = await fn(db)
            await db.commit()
            return out


async def queue(w, members=(), **kw):
    """An inbound queue of company A (through the API, as the manager)."""
    async with client(w["mgr"]) as c:
        r = await c.post(f"{CC}/queues", json={"name": f"POVU line {uuid.uuid4().hex[:8]}", "member_user_ids": [str(m) for m in members],
                                               "max_wait_seconds": 0, **kw})
        assert r.status_code == 201, r.text
        return r.json()


async def missed(company, q_id, phone, answered_agent=None):
    """An inbound call routed to the queue: nobody available -> overflow callback (+ text-back). Returns the decision kind."""
    from app.models.m49_voice import VoiceQueue
    from app.models.voip import CallLog
    from app.services import contact_center_service as cc

    async def go(db):
        call = CallLog(call_ref=f"CALL-{uuid.uuid4().hex[:10].upper()}", direction="INBOUND", phone_number=phone,
                       started_at=datetime.utcnow(), status="ANSWERED", outcome="ANSWERED")
        db.add(call)
        await db.flush()
        d = await cc.decide(db, call, await db.get(VoiceQueue, uuid.UUID(q_id)), can_hold=False, can_voicemail=False)
        return d.kind
    return await in_company(company, go)


async def tick(company, at=None):
    from app.services import textback_service as tb
    return await in_company(company, lambda db: tb.process_due(db, at))


async def textbacks(phone):
    return await _sql("SELECT status, missed_count, attempts, body, language, preset, cost, provider, next_attempt_at, company_id, "
                      "customer_id FROM voice_textbacks WHERE phone_number = :p ORDER BY created_at", p=phone)


# ── tests ────────────────────────────────────────────────────────────────────

async def test_one_sms_per_window_answered_and_disposition_send_nothing(world, sim):
    w = world
    q = await queue(w, booking_page_id=None)
    phone = num()
    assert await missed(w["A"], q["id"], phone) == "CALLBACK"
    assert await missed(w["A"], q["id"], phone) == "CALLBACK"            # a second miss inside the window
    rows = await textbacks(phone)
    assert len(rows) == 1 and rows[0].status == "PENDING" and rows[0].missed_count == 2
    cb = await _sql("SELECT state, missed_count FROM voice_callbacks WHERE phone_number = :p", p=phone)
    assert cb[0].state == "PENDING" and cb[0].missed_count == 2
    res = await tick(w["A"])
    assert res.get("SENT", 0) >= 1
    sent = [x for x in await sim_calls(sim) if x["to"] == phone]
    assert len(sent) == 1 and sent[0]["body"].startswith(w["A_name"]) and "missed your call" in sent[0]["body"]
    await tick(w["A"])
    assert len([x for x in await sim_calls(sim) if x["to"] == phone]) == 1     # never twice
    rows = await textbacks(phone)
    assert rows[0].status == "SENT" and rows[0].provider == "twilio" and rows[0].company_id == w["A"]
    # the window passed: a new miss is a new text-back
    await _sql("UPDATE voice_textbacks SET created_at = now() - interval '6 minutes' WHERE phone_number = :p", p=phone)
    await missed(w["A"], q["id"], phone)
    assert len(await textbacks(phone)) == 2

    # an answered call: an available agent takes it -> DIAL, nothing queued
    from app.models.voip import VoiceAgentProfile
    from app.services import contact_center_service as cc
    await in_company(w["A"], lambda db: _agent_available(db, w["rep2"]))
    q2 = await queue(w, members=[w["rep2"]])
    phone2 = num()
    assert await missed(w["A"], q2["id"], phone2) == "DIAL"
    # an agent's CALLBACK_REQUESTED disposition after a talk (missed=False): callback only, no SMS
    await in_company(w["A"], lambda db: cc.request_callback(db, phone2, None, None))
    assert await textbacks(phone2) == []
    assert (await _sql("SELECT count(*) FROM voice_callbacks WHERE phone_number = :p", p=phone2))[0][0] == 1
    assert VoiceAgentProfile


async def _agent_available(db, user_id):
    from app.models.voip import VoiceAgentProfile
    from app.services import contact_center_service as cc
    if await db.get(VoiceAgentProfile, user_id) is None:
        db.add(VoiceAgentProfile(user_id=user_id, phone_number=num(), available=True))
        await db.flush()
    await cc.set_presence(db, user_id, "AVAILABLE")


async def test_opted_out_number_gets_nothing(world, sim):
    w = world
    from app.services import sms_consent
    q = await queue(w)
    phone = num()
    await in_company(w["A"], lambda db: sms_consent.set_status(db, phone, "OPTED_OUT", "inbound:STOP"))
    await missed(w["A"], q["id"], phone)
    await tick(w["A"])
    rows = await textbacks(phone)
    assert len(rows) == 1 and rows[0].status == "SKIPPED_OPTED_OUT" and rows[0].attempts == 0
    assert [x for x in await sim_calls(sim) if x["to"] == phone] == []
    # a STOP that arrives after the miss but before the send also wins
    phone2 = num()
    await missed(w["A"], q["id"], phone2)
    await in_company(w["A"], lambda db: sms_consent.set_status(db, phone2, "OPTED_OUT", "inbound:STOP"))
    await tick(w["A"])
    assert (await textbacks(phone2))[0].status == "SKIPPED_OPTED_OUT"
    assert [x for x in await sim_calls(sim) if x["to"] == phone2] == []


async def test_carrier_failure_keeps_callback_and_retries_with_backoff(world, sim):
    w = world
    q = await queue(w)
    phone = num()
    await missed(w["A"], q["id"], phone)
    await sim_fault(sim, 429, 429, 429, 429)            # throttled: nothing sent, retried. A 5xx or read timeout may have been sent
    #                                                     and is not retried (M60 INT-R017): see the end of this test and test_m56_sms_sender
    t0 = datetime.now(timezone.utc)
    await tick(w["A"])
    r = (await textbacks(phone))[0]
    assert r.status == "PENDING" and r.attempts == 1 and timedelta(seconds=50) < r.next_attempt_at - t0 < timedelta(minutes=2)
    assert (await _sql("SELECT state FROM voice_callbacks WHERE phone_number = :p", p=phone))[0][0] == "PENDING"
    await tick(w["A"])                                                    # not due yet: no new attempt
    assert (await textbacks(phone))[0].attempts == 1
    await tick(w["A"], t0 + timedelta(minutes=2))                         # 429 again -> retry in 5 min
    r = (await textbacks(phone))[0]
    assert r.status == "PENDING" and r.attempts == 2 and r.next_attempt_at - t0 > timedelta(minutes=4)
    await tick(w["A"], t0 + timedelta(minutes=10))                        # third failure: FAILED, callback still open
    r = (await textbacks(phone))[0]
    assert r.status == "FAILED" and r.attempts == 3 and r.next_attempt_at is None
    assert (await _sql("SELECT state FROM voice_callbacks WHERE phone_number = :p", p=phone))[0][0] == "PENDING"
    assert [x for x in await sim_calls(sim) if x["to"] == phone] == []
    # a recovery after one failure sends exactly once
    await sim_fault(sim, 429)
    phone2 = num()
    await missed(w["A"], q["id"], phone2)
    await tick(w["A"])
    await tick(w["A"], datetime.now(timezone.utc) + timedelta(minutes=2))
    assert (await textbacks(phone2))[0].status == "SENT" and len([x for x in await sim_calls(sim) if x["to"] == phone2]) == 1
    # M60 INT-R017: a 5xx may have been taken by the carrier: FAILED at once, never a second text (the callback stays open)
    await sim_fault(sim, 503)
    phone3 = num()
    await missed(w["A"], q["id"], phone3)
    await tick(w["A"])
    r = (await textbacks(phone3))[0]
    assert r.status == "FAILED" and r.attempts == 1 and r.next_attempt_at is None


async def test_language_preset_and_booking_link(world, sim):
    w = world
    from app.models.meetings import BookingPage
    slug = f"povu-sales-{w['s']}"

    async def page(db):
        bp = BookingPage(slug=slug, title="POVU sales call", duration_minutes=15)
        db.add(bp)
        await db.flush()
        return bp.id
    bp_id = await in_company(w["A"], page)
    q = await queue(w, members=[w["rep"]], language="sw", booking_page_id=str(bp_id))
    async with client(w["rep"]) as c:                                     # the only member is in a meeting
        r = await c.put(f"{CC}/presence", json={"preset": "IN_MEETING"})
        assert r.status_code == 200 and r.json()["status"] == "AWAY" and r.json()["preset"] == "IN_MEETING", r.text
    phone = num()
    await missed(w["A"], q["id"], phone)
    r = (await textbacks(phone))[0]
    assert r.language == "sw" and r.preset == "IN_MEETING" and "mkutano" in r.body
    assert f"https://erp.povu-demo.test/book/{slug}" in r.body and "Au chagua muda" in r.body
    async with client(w["rep"]) as c:                                     # CUSTOM needs its text
        assert (await c.put(f"{CC}/presence", json={"preset": "CUSTOM"})).status_code == 422
        assert (await c.put(f"{CC}/presence", json={"preset": "CUSTOM", "custom_text": "Tuko Mombasa leo, tutapiga kesho."})).status_code == 200
    phone2 = num()
    await missed(w["A"], q["id"], phone2)
    r = (await textbacks(phone2))[0]
    assert r.preset == "CUSTOM" and "Tuko Mombasa leo" in r.body
    async with client(w["rep"]) as c:
        assert (await c.put(f"{CC}/presence", json={"preset": "DRIVING"})).status_code == 200
    async with client(w["mgr"]) as c:                                     # Turkish queue with its own DRIVING override
        tr = (await c.put(f"{CC}/queues/{q['id']}", json={**{k: q[k] for k in ("name", "direction", "strategy", "max_wait_seconds", "overflow")},
              "member_user_ids": [str(w["rep"])], "language": "tr", "textback_templates": {"DRIVING": "{company}: yoldayız, dönünce ararız.{link}"}}))
        assert tr.status_code == 200 and tr.json()["language"] == "tr", tr.text
        bad = await c.put(f"{CC}/queues/{q['id']}", json={**{k: q[k] for k in ("name", "direction", "strategy", "max_wait_seconds", "overflow")},
                          "booking_page_id": str(uuid.uuid4())})
        assert bad.status_code == 422
    phone3 = num()
    await missed(w["A"], q["id"], phone3)
    r = (await textbacks(phone3))[0]
    assert r.language == "tr" and r.preset == "DRIVING" and r.body.startswith(f"{w['A_name']}: yoldayız, dönünce ararız.")
    async with client(w["rep"]) as c:                                     # back to work: the default wording
        assert (await c.put(f"{CC}/presence", json={"status": "OFFLINE"})).status_code == 200
    phone4 = num()
    await missed(w["A"], q["id"], phone4)
    assert (await textbacks(phone4))[0].preset == "AVAILABLE"


async def test_cost_timeline_inbox_inbound_reply_and_stop(world, sim):
    w = world
    from app.models.sales import Customer
    from app.services import crm_inbox_service, customer_timeline_service
    sim.state.use_at()
    phone = num()

    async def shop(db):
        cu = Customer(code=f"POVU-TB-{w['s']}", name="Duka Safi Kawangware", phone=phone, currency="KES")
        db.add(cu)
        await db.flush()
        return cu.id
    cust = await in_company(w["A"], shop)
    q = await queue(w)
    await missed(w["A"], q["id"], phone)
    await tick(w["A"])
    r = (await textbacks(phone))[0]
    assert r.status == "SENT" and r.provider == "africastalking" and r.cost == "KES 0.8000" and r.customer_id == cust
    tl = await in_company(w["A"], lambda db: customer_timeline_service.timeline(db, cust, SimpleNamespace(is_superuser=True)))
    ev = [e for e in tl["events"] if e["type"] == "sms"]
    assert len(ev) == 1 and "KES 0.8000" in ev[0]["detail"] and ev[0]["status"] == "SENT"

    form = {"from": phone, "to": "POVU", "text": "Nipigie saa nane tafadhali", "id": f"at-in-{uuid.uuid4().hex[:8]}", "date": "2026-12-05"}
    async with client() as c:
        assert (await c.post("/api/v1/public/sms/inbound/wrong-token", data=form)).status_code == 404
        r1 = await c.post(f"/api/v1/public/sms/inbound/{TOKEN}", data=form)
        r2 = await c.post(f"/api/v1/public/sms/inbound/{TOKEN}", data=form)          # carrier retry: stored once
        assert r1.status_code == 200 and r1.json()["stored"] is True and r2.json()["stored"] is False, r1.text
        assert (await c.post(f"/api/v1/public/sms/inbound/{TOKEN}", data={**form, "text": "STOP", "id": form["id"] + "s"})).json()["consent"] == "OPTED_OUT"
    msgs = await _sql("SELECT direction, body, company_id FROM crm_channel_messages WHERE channel = 'SMS' AND thread_id = :p ORDER BY created_at", p=phone)
    assert [m.direction for m in msgs] == ["OUT", "IN", "IN"] and all(m.company_id == w["A"] for m in msgs)
    assert (await _sql("SELECT status FROM sms_opt_outs WHERE phone = :p", p=phone))[0][0] == "OPTED_OUT"

    async def conv(db):
        await crm_inbox_service.sync(db)
        from sqlalchemy import select

        from app.models.crm import CRMConversation
        return (await db.execute(select(CRMConversation).where(CRMConversation.channel == "SMS",
                                                               CRMConversation.source_ref == f"sms:{phone}"))).scalar_one()
    c = await in_company(w["A"], conv)
    assert c.subject.startswith("SMS:")
    async with client(w["mgr"]) as cl:                                    # a reply to an opted-out number is refused
        r = await cl.post(f"/api/v1/crm-channels/conversations/{c.id}/reply", json={"text": "Sawa, tutapiga saa nane."})
        assert r.status_code == 409 and "STOP" in r.text, r.text


async def test_company_isolation_and_rls(world, sim):
    w = world
    q = await queue(w)
    phone = num()
    await missed(w["A"], q["id"], phone)
    assert (await tick(w["B"])).get("SENT", 0) == 0                       # company B's worker never sends A's text-back
    assert (await textbacks(phone))[0].status == "PENDING"
    async with client(w["coast"]) as c:
        assert all(t["phone_number"] != phone for t in (await c.get(f"{CC}/textbacks")).json())
    async with client(w["mgr"]) as c:
        assert any(t["phone_number"] == phone for t in (await c.get(f"{CC}/textbacks")).json())
    await tick(w["A"])
    assert (await textbacks(phone))[0].status == "SENT"
    rls = await _sql("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'voice_textbacks'")
    assert rls[0] == (True, True)
