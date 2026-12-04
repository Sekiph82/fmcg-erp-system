"""M53.S01.T003: partner (portal user) phone OTP sign-in to POVU CONNECT through the real app on a disposable PostgreSQL.

Code only to the number on record, same answer for unknown numbers, wrong / replayed / expired / exhausted codes refused, address+number
lockout, shared numbers and inactive accounts get nothing, a right code gives a 2-minute Synapse JWT login for p-<portal user id>.
"""
from __future__ import annotations

import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
API = "/api/v1/portal-self/connect/otp"
SECRET = "connect-jwt-test-" + uuid.uuid4().hex


@pytest_asyncio.fixture
async def world(monkeypatch):
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal, engine
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.services import sms_sender

    sent = []

    async def fake_sms(to, code):
        sent.append((to, code))
    monkeypatch.setattr(sms_sender, "send_otp_sms", fake_sms)
    monkeypatch.setattr(settings, "CONNECT_JWT_SECRET", SECRET)
    s = uuid.uuid4().hex[:8]
    num = lambda: "07" + "".join(str(secrets.randbelow(10)) for _ in range(8))   # noqa: E731
    phones = {k: num() for k in ("amina", "shared", "closed", "gone")}
    async with AsyncSessionLocal() as db:
        accs = {}
        for k, st in (("ok", PortalAccountStatus.ACTIVE), ("closed", PortalAccountStatus.SUSPENDED)):
            accs[k] = PortalAccount(account_code=f"PA-{k}-{s}", account_type=PortalAccountType.DISTRIBUTOR, portal_status=st)
            db.add(accs[k])
        await db.flush()
        people = [("amina", "ok", phones["amina"][:4] + " " + phones["amina"][4:], True),   # stored with a space
                  ("s1", "ok", phones["shared"], True), ("s2", "ok", phones["shared"], True),
                  ("closed", "closed", phones["closed"], True), ("gone", "ok", phones["gone"], False)]
        ids = {}
        for name, acc, phone, active in people:
            u = PortalUser(portal_account_id=accs[acc].id, full_name=f"POVU partner {name}", email=f"{name}-{s}@povu-demo.example.com",
                           phone=phone, role_type=PortalUserRole.BUYER, is_active=active)
            db.add(u)
            await db.flush()
            ids[name] = u.id
        await db.commit()
    from app.main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c, phones, ids, sent
    await engine.dispose()


async def _set(uid, **kw):
    from app.db.session import AsyncSessionLocal
    from app.models.portal import PortalUser
    async with AsyncSessionLocal() as db:
        u = await db.get(PortalUser, uid)
        for k, v in kw.items():
            setattr(u, k, v)
        await db.commit()


@DB
@pytest.mark.asyncio
async def test_phone_code_gives_a_single_use_connect_login(world):
    c, phones, ids, sent = world
    intl = "+254 " + phones["amina"][1:]
    unknown = await c.post(f"{API}/start", json={"phone": "0799" + phones["amina"][4:][::-1]})
    r = await c.post(f"{API}/start", json={"phone": intl})
    assert r.status_code == unknown.status_code == 202 and r.json() == unknown.json()     # no number enumeration
    assert len(sent) == 1 and sent[0][0] == "+254" + phones["amina"][1:]                  # only to the number on record
    code = sent[0][1]
    wrong = "%06d" % ((int(code) + 1) % 10 ** 6)
    assert (await c.post(f"{API}/verify", json={"phone": intl, "code": wrong})).status_code == 401
    ok = await c.post(f"{API}/verify", json={"phone": phones["amina"], "code": code})
    assert ok.status_code == 200, ok.text
    claims = jwt.decode(ok.json()["login_token"], SECRET, algorithms=["HS256"], audience="povu-connect", issuer="povu-erp")
    assert claims["sub"] == f"p-{ids['amina'].hex}" and claims["exp"] - claims["iat"] <= 120
    assert ok.json()["display_name"] == "POVU partner amina"
    assert (await c.post(f"{API}/verify", json={"phone": intl, "code": code})).status_code == 401   # replay

    await c.post(f"{API}/start", json={"phone": intl})                                    # expired code
    await _set(ids["amina"], connect_otp_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    assert (await c.post(f"{API}/verify", json={"phone": intl, "code": sent[-1][1]})).status_code == 401
    await c.post(f"{API}/start", json={"phone": intl})                                    # exhausted code (5 wrong tries)
    await _set(ids["amina"], connect_otp_attempts=5)
    assert (await c.post(f"{API}/verify", json={"phone": intl, "code": sent[-1][1]})).status_code == 401


@DB
@pytest.mark.asyncio
async def test_shared_inactive_and_guessing_get_nothing(world):
    c, phones, ids, sent = world
    for k in ("shared", "closed", "gone"):                    # two people on one number, suspended account, inactive person
        assert (await c.post(f"{API}/start", json={"phone": phones[k]})).status_code == 202
    assert sent == []
    codes = [(await c.post(f"{API}/verify", json={"phone": phones["shared"], "code": "%06d" % i})).status_code for i in range(8)]
    assert codes[:4] == [401] * 4 and codes[-1] == 429                                    # guessing locks the number + address


@DB
@pytest.mark.asyncio
async def test_off_until_configured(world, monkeypatch):
    from app.core.config import settings
    c, phones, _, sent = world
    monkeypatch.setattr(settings, "CONNECT_JWT_SECRET", "")
    assert (await c.post(f"{API}/start", json={"phone": phones["amina"]})).status_code == 503 and sent == []


@DB
@pytest.mark.asyncio
async def test_every_resolver_key_is_in_the_compiled_allow_list():   # keys only in m52_resolver_keys never resolved (fixed in 0121)
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal, engine
    from app.db.tenancy import RESOLVER_KEYS
    try:
        async with AsyncSessionLocal() as db:
            src = (await db.execute(text("SELECT pg_get_functiondef('app_resolve_company(text,text,text)'::regprocedure)"))).scalar()
        assert [k for k in RESOLVER_KEYS if f"('{k[0]}', '{k[1]}')" not in src] == []
    finally:
        await engine.dispose()
