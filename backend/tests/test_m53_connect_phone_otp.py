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


@DB
@pytest.mark.asyncio
async def test_staff_phone_change_needs_step_up_and_ends_connect_sessions(world, monkeypatch):
    from types import SimpleNamespace
    from app.core import provider_http
    from app.core.config import settings
    from app.core.deps import get_current_user
    from app.core.totp import create_stepup_token
    from app.main import app
    c, phones, ids, sent = world
    staff = SimpleNamespace(id=uuid.uuid4(), username="povu-sales", email="sales@povu-demo.example.com", full_name="POVU Sales",
                            is_superuser=False, is_active=True, access_scopes=[], roles=[SimpleNamespace(
                                name="r", is_active=True, access_scopes=[], permissions=[
                                    SimpleNamespace(code=p, module=p.split(".")[0], action=p.split(".")[1], is_active=True)
                                    for p in ("sales.view", "sales.edit", "partner_portal.manage_access")])])
    calls, down = [], []

    def synapse(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path))
        if down:
            return httpx.Response(500, json={})
        if req.url.path.endswith("/account/whoami"):
            return httpx.Response(200, json={"user_id": "@povu-erp-connector:connect.povu-demo.test"})
        if req.url.path.endswith("/devices"):
            return httpx.Response(200, json={"devices": [{"device_id": "PHONE1"}, {"device_id": "TAB2"}]})
        if req.url.path.endswith("/delete_devices"):
            return httpx.Response(200, json={})
        return httpx.Response(400)
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://127.0.0.1:8009")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "test-admin-token")
    provider_http.set_test_transport(httpx.MockTransport(synapse))
    app.dependency_overrides[get_current_user] = lambda: staff
    url = f"/api/v1/portal/users/{ids['amina']}/phone"
    step = {"X-Step-Up-Token": create_stepup_token(str(staff.id), "portal_user.change_phone")}
    new = "07" + "".join(str(secrets.randbelow(10)) for _ in range(8))
    try:
        await c.post(f"{API}/start", json={"phone": phones["amina"]})              # a code is pending on the old number
        assert (await c.post(url, json={"phone": new})).status_code == 401          # no fresh second factor
        assert (await c.post(url, json={"phone": phones["shared"]}, headers=step)).status_code == 409
        down.append(1)                                                               # CONNECT down: nothing changes
        assert (await c.post(url, json={"phone": new}, headers=step)).status_code == 502
        down.clear()
        r = await c.post(url, json={"phone": new}, headers=step)
        assert r.status_code == 200, r.text
        assert ("POST", f"/_synapse/admin/v2/users/@p-{ids['amina'].hex}:connect.povu-demo.test/delete_devices") in [
            (m, p.replace("%40", "@").replace("%3A", ":")) for m, p in calls]
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        provider_http.set_test_transport(None)
    assert (await c.post(f"{API}/verify", json={"phone": new, "code": sent[0][1]})).status_code == 401   # old pending code voided
    n = len(sent)
    await c.post(f"{API}/start", json={"phone": phones["amina"]})                    # old number: nothing
    await c.post(f"{API}/start", json={"phone": new})
    assert len(sent) == n + 1 and sent[-1][0] == "+254" + new[1:]


@DB
@pytest.mark.asyncio
async def test_sms_failure_and_code_caps_reveal_nothing(world, monkeypatch):
    from app.core import rate_limit
    from app.services import sms_sender
    c, phones, _, sent = world

    async def broken(to, code):
        raise RuntimeError("SMS provider down")
    monkeypatch.setattr(sms_sender, "send_otp_sms", broken)
    unknown = "07" + "".join(str(secrets.randbelow(10)) for _ in range(8))
    known, other = await c.post(f"{API}/start", json={"phone": phones["amina"]}), await c.post(f"{API}/start", json={"phone": unknown})
    assert known.status_code == other.status_code == 202 and known.json() == other.json()       # SMS failure is not an oracle

    addr = iter(f"198.51.100.{i}" for i in range(1, 50))                                       # a new address for every call
    monkeypatch.setattr(rate_limit, "client_ip", lambda request: next(addr))
    for number in (phones["amina"], unknown):
        codes = [(await c.post(f"{API}/start", json={"phone": number})).status_code for _ in range(6)]
        assert 429 in codes and codes.index(429) <= 5, codes                                    # capped per number, any address
    assert [x for x in (sent or [])] == []                                                      # (SMS was down throughout)


@DB
@pytest.mark.asyncio
async def test_supplier_contact_phone_sign_in(world):   # M54.S02.T001: supplier portal contacts sign in the same way, as s-<id>
    from app.db.session import AsyncSessionLocal
    from app.models.supplier_portal import SPAccount, SPAccountStatus, SPActivityLog, SPActivityType, SPUser, SPUserRole
    from app.models.master import Supplier
    from sqlalchemy import select
    c, phones, ids, sent = world
    s = uuid.uuid4().hex[:8]
    tel, held = "07" + "".join(str(secrets.randbelow(10)) for _ in range(8)), "07" + "".join(str(secrets.randbelow(10)) for _ in range(8))
    async with AsyncSessionLocal() as db:
        sups = [Supplier(code=f"SUP-{k}-{s}", name=f"POVU {k} supplier {s}") for k in ("pack", "resin")]
        db.add_all(sups)
        await db.flush()
        ok = SPAccount(supplier_id=sups[0].id, portal_status=SPAccountStatus.ACTIVE)
        hold = SPAccount(supplier_id=sups[1].id, portal_status=SPAccountStatus.SUSPENDED)
        db.add_all([ok, hold])
        await db.flush()
        juma = SPUser(account_id=ok.id, full_name=f"Juma Supplier {s}", email=f"juma-{s}@povu-demo.example.com", phone=tel,
                      role_type=SPUserRole.OWNER)
        db.add_all([juma, SPUser(account_id=hold.id, full_name="On hold", email=f"hold-{s}@povu-demo.example.com", phone=held,
                                 role_type=SPUserRole.OWNER)])
        await db.commit()
    sup = "/api/v1/supplier-self/connect/otp"
    assert (await c.post(f"{sup}/start", json={"phone": held})).status_code == 202 and sent == []   # suspended supplier: nothing
    assert (await c.post(f"{API}/start", json={"phone": tel})).status_code == 202 and sent == []    # not a partner number
    assert (await c.post(f"{sup}/start", json={"phone": tel})).status_code == 202 and len(sent) == 1
    assert (await c.post(f"{API}/verify", json={"phone": tel, "code": sent[0][1]})).status_code == 401  # partner route: no
    ok = await c.post(f"{sup}/verify", json={"phone": tel, "code": sent[0][1]})
    assert ok.status_code == 200, ok.text
    claims = jwt.decode(ok.json()["login_token"], SECRET, algorithms=["HS256"], audience="povu-connect", issuer="povu-erp")
    assert claims["sub"] == f"s-{juma.id.hex}" and ok.json()["display_name"] == f"Juma Supplier {s}"
    assert (await c.post(f"{sup}/verify", json={"phone": tel, "code": sent[0][1]})).status_code == 401   # used once
    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(SPActivityLog).where(SPActivityLog.user_id == juma.id,
                                                             SPActivityLog.activity_type == SPActivityType.LOGIN))).scalars().first()
