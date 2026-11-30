"""M57.S03.T003 Bearer authentication through the real app (needs ECO_DB=1, a disposable PostgreSQL).

The company IdP is a MOCK here: a locally generated RSA key and its JWKS stand in for the IdP's discovery + JWKS endpoints (real-IdP
acceptance waits for the factory IdP). Everything the ERP does with the token (signature, issuer, audience, expiry, subject link,
registered device, service-account separation, API-portal key checks, step-up) runs for real. Synthetic POVU data only.
"""
import hashlib
import json
import os
import time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
ISS = "https://idp.povu.example/realms/povu"
AUD = "povu-erp-api"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks():
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    return {"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}


def _token(sub, key=KEY, kid="k1", **over):
    now = int(time.time())
    claims = {"iss": ISS, "aud": AUD, "sub": sub, "iat": now, "exp": now + 300, "auth_time": now, **over}
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256", headers={"kid": kid})


@pytest_asyncio.fixture(autouse=True)
async def _mock_idp(monkeypatch):
    from app.services import ecosystem_identity as eid
    calls = []

    async def fetch(issuer):
        calls.append(issuer)
        return _jwks()

    async def issuer(_db):
        return ISS
    monkeypatch.setattr(eid, "fetch_jwks", fetch)
    monkeypatch.setattr(eid, "_issuer", issuer)
    eid._JWKS.clear()
    yield calls
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_desktop_service_account_and_api_key_bearer_paths(_mock_idp):
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.api_portal import ApiKey, ApiKeyUsageLog
    from app.models.company import Company
    from app.models.ecosystem_identity import IdentityDevice, IdentityLink, ServiceAccount
    from app.models.user import User
    from sqlalchemy import func, select

    s = uuid4().hex[:8]
    sub, raw_key = str(uuid4()), "erp_" + uuid4().hex
    async with AsyncSessionLocal() as db:
        u = User(email=f"qc-{s}@povu.example", username=f"qc{s}", full_name="POVU QC analyst", hashed_password="x")
        db.add(u)
        await db.flush()
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        dev = IdentityDevice(user_id=u.id, app="formulab", name="QC lab PC 2")
        db.add_all([dev, IdentityLink(user_id=u.id, issuer=ISS, subject=sub),
                    ServiceAccount(name="FormuLab server", client_id=f"formulab-{s}", app="formulab", company_id=company.id,
                                   scopes=["formula_release.import"]),
                    ApiKey(user_id=str(u.id), key_name="POVU BI read", key_prefix=raw_key[:12],
                           key_hash=hashlib.sha256(raw_key.encode()).hexdigest(), scopes="read", rate_limit_per_min=60)])
        await db.commit()
        dev_id, uid = str(dev.id), u.id

    def h(tok, device=dev_id):
        return {"Authorization": f"Bearer {tok}", **({"X-Device-Id": device} if device else {})}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        good = _token(sub)
        r = await c.get("/api/v1/identity/devices", headers=h(good))
        assert r.status_code == 200 and [d["id"] for d in r.json()] == [dev_id], r.text
        assert (await c.get("/api/v1/recipes/", headers=h(good))).status_code == 403     # ERP roles still decide
        # every broken token is refused
        for bad, why in ((_token(sub, aud="other-api"), "audience"), (_token(sub, iss="https://evil.example"), "issuer"),
                         (_token(sub, exp=int(time.time()) - 120, iat=int(time.time()) - 600), "expired"),
                         (_token(sub, key=OTHER), "signature"), (_token(sub, kid="nope"), "unknown key"),
                         (jwt.encode({"iss": ISS, "aud": AUD, "sub": sub}, "x" * 32, algorithm="HS256"), "HS256"),
                         (_token(str(uuid4())), "unlinked subject")):
            assert (await c.get("/api/v1/identity/devices", headers=h(bad))).status_code == 401, why
        assert (await c.get("/api/v1/identity/devices", headers=h(good, device=None))).status_code == 401   # no device
        assert (await c.get("/api/v1/identity/devices", headers=h(good, device=str(uuid4())))).status_code == 401
        # revoking the device stops that installation at once
        assert (await c.post(f"/api/v1/identity/devices/{dev_id}/revoke", headers=h(good))).status_code == 200
        assert (await c.get("/api/v1/identity/devices", headers=h(good))).status_code == 401

        # a service account is never a person
        svc = _token(str(uuid4()), azp=f"formulab-{s}", scope="formula_release.import")
        r = await c.get("/api/v1/identity/devices", headers=h(svc, device=None))
        assert r.status_code == 403 and "service account" in r.text

        # API-portal keys are validated now: read-only key reads, cannot write; revoked key is refused
        r = await c.get("/api/v1/identity/devices", headers=h(raw_key, device=None))
        assert r.status_code == 200, r.text
        r = await c.post("/api/v1/identity/devices", headers=h(raw_key, device=None), json={"app": "packlab", "name": "x"})
        assert r.status_code == 403 and "read-only" in r.text
        assert (await c.get("/api/v1/identity/devices", headers=h("erp_" + uuid4().hex, device=None))).status_code == 401

    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(func.count()).select_from(ApiKeyUsageLog))).scalar() >= 2
        await db.execute(ApiKey.__table__.update().where(ApiKey.key_prefix == raw_key[:12]).values(is_active=False))
        await db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/identity/devices", headers=h(raw_key, device=None))).status_code == 401


@DB
@pytest.mark.asyncio
async def test_service_scope_dependency_and_step_up(_mock_idp):
    from fastapi import Depends, FastAPI, HTTPException, Request
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount
    from app.services import ecosystem_identity as eid

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        db.add(ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=company.id,
                              scopes=["packaging_release.import"]))
        await db.commit()

    probe = FastAPI()

    @probe.post("/import")
    async def _import(p=Depends(eid.require_service_scope("packaging_release.import"))):
        return {"client": p.service.client_id}

    @probe.post("/feed")
    async def _feed(p=Depends(eid.require_service_scope("feed.read"))):
        return {}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=probe), base_url="http://t") as c:
        tok = _token(str(uuid4()), azp=f"packlab-{s}", scope="packaging_release.import")
        assert (await c.post("/import", headers={"Authorization": f"Bearer {tok}"})).json() == {"client": f"packlab-{s}"}
        assert (await c.post("/feed", headers={"Authorization": f"Bearer {tok}"})).status_code == 403
        assert (await c.post("/import")).status_code == 401

    def req(claims=None, header=None):
        r = SimpleNamespace(state=SimpleNamespace(), headers={})
        if claims is not None:
            r.state.bearer = eid.Principal("user", user_id="u1", claims=claims)
        if header:
            r.headers = {"x-step-up-token": header}
        return r
    now = int(time.time())
    assert eid.step_up_satisfied(req({"amr": ["pwd", "otp"], "auth_time": now}), "u1", "approve")
    assert not eid.step_up_satisfied(req({"amr": ["pwd"], "auth_time": now}), "u1", "approve")            # one factor
    assert not eid.step_up_satisfied(req({"amr": ["otp"], "auth_time": now - 3600}), "u1", "approve")     # stale
    from app.core.totp import create_stepup_token
    assert eid.step_up_satisfied(req(header=create_stepup_token("u1", "approve")), "u1", "approve")
    assert not eid.step_up_satisfied(req(header=create_stepup_token("u1", "other")), "u1", "approve")
    with pytest.raises(HTTPException) as e:
        eid.require_step_up(req({"amr": ["pwd"], "auth_time": now}), SimpleNamespace(id="u1"), "approve")
    assert e.value.status_code == 401 and "insufficient_user_authentication" in e.value.headers["WWW-Authenticate"]
