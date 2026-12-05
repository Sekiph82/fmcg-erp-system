"""M56.S06.T001 voice AI agent (ERP half) on a disposable DB (ECO_DB=1), app as a NON-superuser role, through the real internal API
(`/api/v1/voice-ai`, service token, company from the dialled number). Synthetic POVU data only; no LiveKit, no carrier, no model.

Covers: token gate; an order-status turn returns the grounded answer for the caller's own order and writes a CallLog with the
transcript; a refund request is refused and the call lands in the queue's waiting list; a safety phrase with a lot number creates a
lot-linked SAFETY complaint; no consent = no recording stored, consent = recording kept with retention; another customer's order and
another company's caller get nothing; a restarted worker resumes the same session and a crashed one is closed by the hub job (no open
CallLog); the DTMF callback number must be E.164.
"""
import asyncio
import os
import uuid
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
ROLE, ROLE_PW = "m56va_app", "m56vaapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

TOKEN = "m56-voice-ai-token"
API = "/api/v1/voice-ai/sessions"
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
    from app.models.company import Company
    from app.models.inventory import Lot
    from app.models.m49_voice import VoiceQueue
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.sales import Customer, CustomerChannel, SalesOrder, SOStatus
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6].upper()
    n = str(int(s, 16) % 10_000_000).zfill(7)
    w = {"s": s, "did_a": f"25420{n}", "did_b": f"25430{n}", "phone": f"+25471{n}", "lot": f"LT{s}9"}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        B = Company(name=f"POVU Coast {s}", short_code=f"PV{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)
        duka = Customer(code=f"DUKA-{s}", name=f"Duka Bora {s}", channel=CustomerChannel.RETAIL, currency="KES")
        other = Customer(code=f"MAMA-{s}", name=f"Mama Mboga {s}", channel=CustomerChannel.RETAIL, currency="KES")
        q = VoiceQueue(name=f"POVU care {s}", direction="INBOUND", member_user_ids=[], language="en", did=w["did_a"], ai_agent=True)
        db.add_all([duka, other, q, Lot(lot_number=w["lot"], notes="synthetic POVU AllClean 1 L lot")])
        await db.flush()
        acc = PortalAccount(account_code=f"PA-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(duka.id),
                            portal_status=PortalAccountStatus.ACTIVE, preferred_language="en")
        db.add(acc)
        await db.flush()
        db.add_all([PortalUser(portal_account_id=acc.id, full_name="Amina Achieng", email=f"amina-{s}@example.com", phone=w["phone"],
                               password_hash=hash_password("unused-" + s), role_type=PortalUserRole.BUYER, is_active=True),
                    SalesOrder(order_no=f"WEB-{s}", customer_id=duka.id, order_date=date.today(), currency="KES",
                               requested_delivery_date=date.today() + timedelta(days=1), status=SOStatus.CONFIRMED),
                    SalesOrder(order_no=f"WEB-X{s}", customer_id=other.id, order_date=date.today(), currency="KES",
                               requested_delivery_date=date.today() + timedelta(days=1), status=SOStatus.CONFIRMED)])
        await db.commit()
        await db.execute(text("INSERT INTO voice_queues (id, name, direction, strategy, member_user_ids, max_wait_seconds, language, "
                              "textback_templates, overflow, is_active, did, ai_agent, company_id, created_at, updated_at) VALUES "
                              "(gen_random_uuid(), :n, 'INBOUND', 'LONGEST_IDLE', '[]', 60, 'sw', '{}', 'CALLBACK', true, :d, true, :b, "
                              "now(), now())"), {"n": f"POVU coast care {s}", "d": w["did_b"], "b": B.id})
        await db.commit()
        w.update(A=A.id, B=B.id, queue=q.id, duka=duka.id)
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "VOICE_AI_TOKEN", TOKEN)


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


async def post(path, body=None, token=TOKEN):
    from app.main import app
    h = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://voice-agent.internal") as c:
        return await c.post(API + path, json=body or {}, headers=h)


async def call(world, did=None, caller=None):
    r = await post("", {"room": f"sip-{uuid.uuid4().hex[:10]}", "did": did or world["did_a"], "caller": caller or world["phone"]})
    assert r.status_code == 200, r.text
    return r.json()


async def say(sid, words):
    r = await post(f"/{sid}/turn", {"text": words})
    assert r.status_code == 200, r.text
    return r.json()


async def test_token_gate(world, monkeypatch):
    from app.core.config import settings
    body = {"room": "sip-gate", "did": world["did_a"], "caller": world["phone"]}
    assert (await post("", body, token=None)).status_code == 404
    assert (await post("", body, token="wrong")).status_code == 404
    monkeypatch.setattr(settings, "VOICE_AI_TOKEN", "")
    assert (await post("", body)).status_code == 404                    # not configured: off
    monkeypatch.setattr(settings, "VOICE_AI_TOKEN", TOKEN)
    assert (await post("", {**body, "did": "254700000001"})).status_code == 404   # no AI agent on that number


async def test_order_status_grounded_with_transcript_and_no_recording_without_consent(world):
    st = await call(world)
    assert "recorded" in st["text"] and "press 1" in st["text"]
    sid = st["session_id"]
    r = await say(sid, f"Where is my order WEB-{world['s']}?")
    assert f"WEB-{world['s']}" in r["text"] and "confirmed" in r["text"].lower() and r["action"] is None
    end = (await post(f"/{sid}/end", {"recording_url": "https://media.povu-demo.test/rec/1.mp3"})).json()
    assert end["recording_stored"] is False                              # consent never given: nothing stored
    row = (await _sql("SELECT c.transcript, c.recording_url, c.recording_consent, c.status, c.customer_id, c.ended_at "
                      "FROM voice_ai_sessions v JOIN call_logs c ON c.id = v.call_id WHERE v.id = :i", i=sid))[0]
    assert f"Caller: Where is my order WEB-{world['s']}" in row.transcript and "Agent: " in row.transcript
    assert row.recording_url is None and row.recording_consent is False and row.status == "COMPLETED" and row.ended_at
    assert row.customer_id == world["duka"]


async def test_consent_keeps_recording(world):
    sid = (await call(world))["session_id"]
    r = await say(sid, "yes")
    assert "help" in r["text"]
    assert (await post(f"/{sid}/end", {"recording_url": "https://media.povu-demo.test/rec/2.mp3"})).json()["recording_stored"] is True
    row = (await _sql("SELECT c.recording_url, c.recording_expires_at, c.consent_note FROM voice_ai_sessions v "
                      "JOIN call_logs c ON c.id = v.call_id WHERE v.id = :i", i=sid))[0]
    assert row.recording_url.endswith("/2.mp3") and row.recording_expires_at and "greeting" in row.consent_note


async def test_refund_refused_and_handed_to_the_queue(world):
    sid = (await call(world))["session_id"]
    r = await say(sid, "I want a refund for my last order")
    assert r["action"] == "transfer" and "connecting you" in r["text"]
    q = await _sql("SELECT e.state, e.phone_number FROM voice_queue_entries e JOIN voice_ai_sessions v ON v.call_id = e.call_id "
                   "WHERE v.id = :i", i=sid)
    assert len(q) == 1 and q[0].state == "WAITING"
    assert (await post(f"/{sid}/turn", {"text": "hello?"})).status_code == 409    # the AI is out of the call now
    assert (await _sql("SELECT status FROM voice_ai_sessions WHERE id = :i", i=sid))[0].status == "TRANSFERRED"


async def test_safety_phrase_creates_lot_linked_complaint(world):
    sid = (await call(world))["session_id"]
    r = await say(sid, f"My child swallowed the AllClean liquid, lot {world['lot']}")
    assert r["action"] == "transfer"
    c = await _sql("SELECT severity, lot_number, description FROM consumer_complaints WHERE lot_number = :l", l=world["lot"])
    assert len(c) == 1 and c[0].severity == "SAFETY" and "lot record matched" in c[0].description


async def test_no_other_customer_or_company_data(world):
    sid = (await call(world))["session_id"]
    r = await say(sid, f"Status of order WEB-X{world['s']}")         # another customer's order, same company
    assert "find" in r["text"].lower()
    assert "confirmed" not in r["text"].lower()
    st = await call(world, did=world["did_b"])                       # company B's number, A's customer phone: anonymous there
    assert st["language"] == "sw"
    r = await say(st["session_id"], f"Where is my order WEB-{world['s']}?")
    assert f"WEB-{world['s']}" not in r["text"] or "sign" in r["text"].lower() or "ingia" in r["text"].lower()
    assert "confirmed" not in r["text"].lower()
    row = (await _sql("SELECT v.company_id, c.company_id AS cc, c.customer_id FROM voice_ai_sessions v JOIN call_logs c ON "
                      "c.id = v.call_id WHERE v.id = :i", i=st["session_id"]))[0]
    assert row.company_id == world["B"] and row.cc == world["B"] and row.customer_id is None


async def test_restart_resumes_and_stale_call_is_closed(world):
    room = f"sip-{uuid.uuid4().hex[:10]}"
    a = (await post("", {"room": room, "did": world["did_a"], "caller": world["phone"]})).json()
    b = (await post("", {"room": room, "did": world["did_a"], "caller": world["phone"]})).json()   # worker restarted mid-call
    assert a["session_id"] == b["session_id"]
    assert len(await _sql("SELECT 1 FROM call_logs WHERE provider_session_id = :r", r=room)) == 1
    await _sql("UPDATE voice_ai_sessions SET last_turn_at = now() - interval '30 minutes' WHERE id = :i", i=a["session_id"])
    from app.core.tenant_context import company_context
    from app.services import hub_tick
    with company_context(world["A"]):
        await hub_tick.tick()
    row = (await _sql("SELECT v.status, c.status AS cs, c.ended_at FROM voice_ai_sessions v JOIN call_logs c ON c.id = v.call_id "
                      "WHERE v.id = :i", i=a["session_id"]))[0]
    assert row.status == "ABANDONED" and row.cs == "COMPLETED" and row.ended_at is not None


async def test_dtmf_callback_must_be_e164(world):
    sid = (await call(world))["session_id"]
    assert (await post(f"/{sid}/callback", {"phone": "0712345678"})).status_code == 422
    assert (await post(f"/{sid}/callback", {"phone": "+2547123"})).status_code == 422
    r = await post(f"/{sid}/callback", {"phone": world["phone"]})
    assert r.status_code == 200 and "call you back" in r.json()["text"]
    assert await _sql("SELECT 1 FROM voice_callbacks WHERE phone_number = :p AND state = 'PENDING'", p=world["phone"])
