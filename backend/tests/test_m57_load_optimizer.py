"""M57.S03.T008 shared load optimizer through the ERP (needs ECO_DB=1 and LOAD_OPTIMIZER_TEST_URL = a running
services/load-optimizer container; PackLab and the IdP are MOCKS). Synthetic POVU cartons on EUR pallets.

Staff (logistics.view) and a PackLab service account (scope load_plan.solve) get a load proposal from the real solver; the plan is
inside the pallets and complete; a service account without the scope and a staff user without the right are refused; invalid input
is a 422; no configured optimizer is a 503.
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

URL = os.environ.get("LOAD_OPTIMIZER_TEST_URL", "")
DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1" or not URL, reason="requires the own PostgreSQL and a running load optimizer")
ISS, AUD = "https://idp.povu.example/realms/povu", "povu-erp-api"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PLAN = {"objective": "bin_packing", "time_limit_s": 5,
        "bins": [{"id": "PAL-EUR-1500", "length_mm": 1200, "width_mm": 800, "height_mm": 1500, "max_weight_kg": 1000, "copies": 4}],
        "items": [{"id": "CTN-POVU-ALC-1Lx12", "length_mm": 400, "width_mm": 300, "height_mm": 250, "weight_kg": 13.2,
                   "copies": 60, "rotate": "upright"}]}


def _token(sub, **extra):
    now = int(time.time())
    return jwt.encode({"iss": ISS, "aud": AUD, "sub": sub, "iat": now, "exp": now + 300, **extra}, KEY, algorithm="RS256",
                      headers={"kid": "k1"})


@pytest_asyncio.fixture(autouse=True)
async def _mock_idp(monkeypatch):
    from app.core.config import settings
    from app.services import ecosystem_identity as eid
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))

    async def fetch(_issuer):
        return {"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}

    async def issuer(_db):
        return ISS
    monkeypatch.setattr(eid, "fetch_jwks", fetch)
    monkeypatch.setattr(eid, "_issuer", issuer)
    monkeypatch.setattr(settings, "LOAD_OPTIMIZER_URL", URL)
    eid._JWKS.clear()
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _staff(*codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=uuid4(), username="dispatch", email="dispatch@povu.example", full_name="POVU dispatcher",
                           is_superuser=False, is_active=True, access_scopes=[],
                           roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])


@DB
@pytest.mark.asyncio
async def test_load_plans_from_the_shared_solver_for_staff_and_packlab(monkeypatch):
    from sqlalchemy import select

    from app.core.config import settings
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        db.add_all([ServiceAccount(name="PackLab server", client_id=f"packlab-lo-{s}", app="packlab", company_id=company.id,
                                   scopes=["load_plan.solve"]),
                    ServiceAccount(name="FormuLab server", client_id=f"formulab-lo-{s}", app="formulab", company_id=company.id,
                                   scopes=["feed.read"])])
        await db.commit()

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
            app.dependency_overrides[get_current_user] = lambda: _staff("logistics.view")
            r = await c.post("/api/v1/logistics/load-plans/solve", json=PLAN)
            assert r.status_code == 200, r.text
            plan = r.json()
            assert plan["solver"] == "packingsolver" and plan["feasible"] and not plan["unplaced"]
            assert plan["bins_used"] == 2                       # 48 cartons per pallet (8 per layer x 6 layers)
            assert sum(len(b["items"]) * b["copies"] for b in plan["bins"]) == 60
            assert all(0 <= p["x_mm"] and p["z_mm"] + 250 <= 1500 for b in plan["bins"] for p in b["items"])

            bad = {**PLAN, "items": [{**PLAN["items"][0], "rotate": "sideways"}]}
            r = await c.post("/api/v1/logistics/load-plans/solve", json=bad)
            assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_load_request", r.text

            app.dependency_overrides[get_current_user] = lambda: _staff("sales.view")
            assert (await c.post("/api/v1/logistics/load-plans/solve", json=PLAN)).status_code == 403
            app.dependency_overrides.pop(get_current_user, None)

            pk = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-lo-{s}', scope='load_plan.solve')}"}
            r = await c.post("/api/v1/sync/load-plans/solve", json=PLAN, headers=pk)
            assert r.status_code == 200 and r.json()["bins_used"] == 2, r.text
            fl = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'formulab-lo-{s}', scope='feed.read')}"}
            assert (await c.post("/api/v1/sync/load-plans/solve", json=PLAN, headers=fl)).status_code == 403

            monkeypatch.setattr(settings, "LOAD_OPTIMIZER_URL", "")
            r = await c.post("/api/v1/sync/load-plans/solve", json=PLAN, headers=pk)
            assert r.status_code == 503 and r.json()["detail"]["code"] == "load_optimizer_not_configured"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
