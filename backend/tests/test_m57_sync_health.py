"""M57.S03.T009 sync health through the real app (needs ECO_DB=1). Specialist servers and the IdP are MOCKS (mock-IdP client-credentials
token); synthetic POVU data only.

A service account that reads the feed with X-Client-Version shows its client version, last read sequence and lag; a later change
makes it lag; a command that failed unexpectedly is listed as a dead letter; pending proposals are counted; staff without users.view
are refused.
"""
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
ISS, AUD = "https://idp.povu.example/realms/povu", "povu-erp-api"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _token(sub, **extra):
    now = int(time.time())
    return jwt.encode({"iss": ISS, "aud": AUD, "sub": sub, "iat": now, "exp": now + 300, **extra}, KEY, algorithm="RS256",
                      headers={"kid": "k1"})


@pytest_asyncio.fixture(autouse=True)
async def _mock_idp(monkeypatch):
    from app.services import ecosystem_identity as eid
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))

    async def fetch(_issuer):
        return {"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}

    async def issuer(_db):
        return ISS
    monkeypatch.setattr(eid, "fetch_jwks", fetch)
    monkeypatch.setattr(eid, "_issuer", issuer)
    eid._JWKS.clear()
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _staff(*codes, uid=None):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=uid or uuid4(), username="admin", email="admin@povu.example", full_name="POVU administrator",
                           is_superuser=False, is_active=True, access_scopes=[],
                           roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])


@DB
@pytest.mark.asyncio
async def test_sync_health_shows_lag_client_versions_dead_letters_and_pending_proposals():
    from sqlalchemy import select, text

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.master import Material, MaterialType, UnitOfMeasure
    from app.models.user import User

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        reviewer = User(email=f"rv-{s}@povu.example", username=f"rv{s}", full_name="POVU master-data reviewer", hashed_password="x")
        db.add_all([reviewer, ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=company.id,
                                   scopes=["feed.read", "commands.write"]),
                    Material(code=f"PK-JC5L-{s}", name=f"POVU 5 L jerrycan {s}", material_type=MaterialType.PACKAGING,
                             uom=UnitOfMeasure.PCS)])
        await db.commit()
        cid, reviewer_id = company.id, reviewer.id
        # a dead letter and a pending proposal as the command API stores them
        await db.execute(text(
            "INSERT INTO sync_commands (id, company_id, idempotency_key, payload_sha256, type, status, service_account_id, "
            " issued_by_subject, payload, result) SELECT gen_random_uuid(), :c, :k1, repeat('a', 64), 'stock.movement', 'rejected', "
            " id, 'sub-1', '{}'::jsonb, '{\"status\": \"rejected\", \"error\": {\"code\": \"internal_error\", "
            " \"message\": \"The command could not be applied.\"}}'::jsonb FROM service_accounts WHERE client_id = :cl"),
            {"c": cid, "k1": f"k1-{s}", "cl": f"packlab-{s}"})
        await db.execute(text(
            "INSERT INTO sync_commands (id, company_id, idempotency_key, payload_sha256, type, status, service_account_id, "
            " issued_by_subject, payload, result) SELECT gen_random_uuid(), :c, :k2, repeat('b', 64), 'crosswalk.link', "
            " 'pending_approval', id, 'sub-1', '{}'::jsonb, '{\"status\": \"pending_approval\"}'::jsonb FROM service_accounts "
            " WHERE client_id = :cl"), {"c": cid, "k2": f"k2-{s}", "cl": f"packlab-{s}"})
        await db.commit()

    hdr = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='feed.read')}",
           "X-Client-Version": "packlab-server/0.5.8"}
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            cursor = ""
            while True:                                         # read the whole feed like a client
                r = await c.get("/api/v1/sync/feed", params={"cursor": cursor, "limit": 500}, headers=hdr)
                assert r.status_code == 200, r.text
                page = r.json()
                cursor = page["next_cursor"]
                if not page["events"]:
                    break
            app.dependency_overrides[get_current_user] = lambda: _staff("products.view")
            assert (await c.get("/api/v1/identity/sync-health")).status_code == 403
            app.dependency_overrides[get_current_user] = lambda: _staff("users.view")
            h = (await c.get("/api/v1/identity/sync-health")).json()
            acc = next(a for a in h["accounts"] if a["client_id"] == f"packlab-{s}")
            assert acc["client_version"] == "packlab-server/0.5.8" and acc["last_seen_at"] and acc["last_feed_at"]
            assert acc["last_feed_sequence"] == h["head_sequence"] and acc["read_lag"] == 0     # M60: lag = head - ACKNOWLEDGED sequence
            assert acc["acked_sequence"] is None and acc["lag"] == h["head_sequence"]
            assert any(d["type"] == "stock.movement" for d in h["dead_letters"])
            assert h["pending_proposals"] >= 1 and h["commands_7d"].get("rejected", 0) >= 1

            async with AsyncSessionLocal() as db:             # a new change: the reader is behind once it is numbered
                await db.execute(text("UPDATE materials SET name = name || ' (rev)' WHERE code = :c"), {"c": f"PK-JC5L-{s}"})
                await db.commit()
            hdr2 = {**hdr, "Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='feed.read')}"}
            await c.post("/api/v1/sync/snapshots", headers=hdr2)   # any feed reader numbers pending changes
            h = (await c.get("/api/v1/identity/sync-health")).json()
            acc = next(a for a in h["accounts"] if a["client_id"] == f"packlab-{s}")
            assert acc["lag"] >= 1, acc

            # a decision does not depend on the company IdP being configured (the real-app run found a 401 here)
            from fastapi import HTTPException

            from app.services import ecosystem_identity as eid

            async def no_idp(_db):
                raise HTTPException(401, detail="No company identity provider is configured for Bearer tokens.")
            eid._issuer, saved = no_idp, eid._issuer
            try:
                app.dependency_overrides[get_current_user] = lambda: _staff("products.view", "products.edit", uid=reviewer_id)
                pid = next(p["command_id"] for p in (await c.get("/api/v1/ecosystem-proposals")).json()
                           if p["type"] == "crosswalk.link" and p["issued_by_subject"] == "sub-1")
                r = await c.post(f"/api/v1/ecosystem-proposals/{pid}/decide", json={"approve": False, "note": "not this one"})
                assert r.status_code == 200 and r.json()["decision"] == "rejected", r.text
            finally:
                eid._issuer = saved
    finally:
        app.dependency_overrides.pop(get_current_user, None)
