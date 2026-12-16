"""M57.S03.T005 FormuLab formula_release import through the real app (needs ECO_DB=1, a disposable PostgreSQL).

The FormuLab server is a MOCK: the request is the contract's golden fixture (contracts/v1/fixtures/valid/formula_release.json) with
this database's ERP ids, sent with a mock-IdP client-credentials token. Real-server acceptance waits for FormuLab ECO-02.
Synthetic POVU home-care data only.
"""
import copy
import json
import uuid
import os
import time
from pathlib import Path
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
FIXTURE = Path(__file__).resolve().parents[2] / "contracts" / "v1" / "fixtures" / "valid" / "formula_release.json"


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


def _perm_user(user, *codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=user.id, username=user.username, email=user.email, full_name=user.full_name, is_superuser=False,
                           is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms,
                                                                                    access_scopes=[])])


@DB
@pytest.mark.asyncio
async def test_formula_release_becomes_a_draft_recipe_with_independent_approval():
    from sqlalchemy import select

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import IdentityLink, ServiceAccount
    from app.models.master import Material, MaterialType, Product, ProductCategory, UnitOfMeasure
    from app.models.recipe import Recipe, RecipeStatus
    from app.models.user import User
    from app.services.ecosystem_contract import canonical_sha256

    s = uuid4().hex[:8]
    rnd_sub = str(uuid4())
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        rnd = User(email=f"rnd-{s}@povu.example", username=f"rnd{s}", full_name="POVU R&D manager", hashed_password="x")
        plant = User(email=f"pm-{s}@povu.example", username=f"pm{s}", full_name="POVU plant manager", hashed_password="x")
        planner = User(email=f"pl-{s}@povu.example", username=f"pl{s}", full_name="POVU planner", hashed_password="x")
        prod = Product(sku=f"POVU-DW-500-{s}", name=f"POVU dishwash liquid 500 ml {s}", category=ProductCategory.HOUSEHOLD,
                       uom=UnitOfMeasure.PCS)
        sles = Material(code=f"RM-SLES-70-{s}", name=f"POVU SLES 70% {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        water = Material(code=f"RM-WATER-DI-{s}", name=f"POVU DI water {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([rnd, plant, planner, prod, sles, water])
        await db.flush()
        db.add_all([IdentityLink(user_id=rnd.id, issuer=ISS, subject=rnd_sub),
                    ServiceAccount(name="FormuLab server", client_id=f"formulab-{s}", app="formulab", company_id=company.id,
                                   scopes=["formula_release.import"])])
        await db.commit()
        cid = str(company.id)
        U = {"rnd": _perm_user(rnd, "recipe.view", "recipe.approve", "recipe.composition"),
             "plant": _perm_user(plant, "recipe.view", "recipe.approve"),
             "planner": _perm_user(planner, "recipe.view")}

    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    doc["release_id"], doc["company_id"] = str(uuid4()), cid
    doc["product"] = {"id": str(prod.id), "code": prod.sku}
    doc["lines"][0]["material"] = {"id": str(sles.id), "code": sles.code}
    doc["lines"][1]["material"] = {"id": str(water.id), "code": water.code}
    doc["approval"]["approver"]["user_id"] = rnd_sub
    digest = canonical_sha256({k: doc[k] for k in ("product", "source", "basis", "lines")})
    doc["content_sha256"] = doc["approval"]["content_sha256"] = digest
    svc = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'formulab-{s}', scope='formula_release.import')}"}
    url = "/api/v1/ecosystem/formula-releases"

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.post(url, json=doc)).status_code == 401                                   # no service account
        tampered = copy.deepcopy(doc)
        tampered["lines"][0]["percent"], tampered["lines"][1]["percent"] = "15.0", "85.0"
        r = await c.post(url, json=tampered, headers=svc)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "digest_mismatch", r.text
        r = await c.post(url, json={**doc, "status": "draft"}, headers=svc)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "contract_validation_failed"
        unlinked = copy.deepcopy(doc)
        unlinked["approval"]["approver"]["user_id"] = str(uuid4())
        r = await c.post(url, json=unlinked, headers=svc)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "approver_not_linked"
        wrong_code = copy.deepcopy(doc)
        wrong_code["product"]["code"] = "POVU-OTHER"
        wrong_code["content_sha256"] = wrong_code["approval"]["content_sha256"] = canonical_sha256(
            {k: wrong_code[k] for k in ("product", "source", "basis", "lines")})
        r = await c.post(url, json=wrong_code, headers=svc)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "reference_code_mismatch"

        r = await c.post(url, json=doc, headers=svc)
        assert r.status_code == 201, r.text
        rid = r.json()["recipe_id"]
        assert r.json()["status"] == "DRAFT" and r.json()["content_sha256"] == digest
        again = await c.post(url, json=doc, headers=svc)                                          # idempotent
        assert again.status_code == 200 and again.json()["recipe_id"] == rid

        def who(k):
            app.dependency_overrides[get_current_user] = lambda: U[k]
        try:
            who("planner")      # field-level secrecy: no recipe.composition -> no quantities
            rel = {x["recipe_id"]: x for x in (await c.get("/api/v1/recipes/formula-releases")).json()}[rid]   # staff review list
            assert rel["recipe_status"] == "DRAFT" and rel["content_sha256"] == digest and "items" not in rel
            assert rel["formulab_approver"] and rel["product"]["sku"]
            d = (await c.get(f"/api/v1/recipes/{rid}")).json()
            assert d["composition_restricted"] is True and {i["quantity"] for i in d["items"]} == {None}
            who("rnd")
            d = (await c.get(f"/api/v1/recipes/{rid}")).json()
            assert sorted(float(i["quantity"]) for i in d["items"]) == [12.5, 87.5]
            # independent ERP approval: not the FormuLab approver, and only with a fresh second factor
            r = await c.post(f"/api/v1/recipes/{rid}/approve")
            assert r.status_code == 403 and r.json()["detail"]["code"] == "independent_approval_required"
            who("plant")
            r = await c.post(f"/api/v1/recipes/{rid}/approve")
            assert r.status_code == 401 and r.json()["detail"]["code"] == "step_up_required"
            from app.core.totp import create_stepup_token
            hdr = {"X-Step-Up-Token": create_stepup_token(str(U["plant"].id), "recipe.approve")}
            r = await c.post(f"/api/v1/recipes/{rid}/approve", headers=hdr)
            assert r.status_code == 409 and r.json()["detail"]["code"] == "pilot_required", r.text   # M60 C4: pilot (or QA waiver) first
            from app.models.ecosystem_imports import FormulaReleaseImport
            async with AsyncSessionLocal() as wdb:      # a recorded QA waiver stands in for a pilot here (waiver rules: M60 pilot test)
                imp = (await wdb.execute(select(FormulaReleaseImport).where(FormulaReleaseImport.recipe_id == uuid.UUID(rid)))).scalar_one()
                imp.pilot_waiver = {"by": "qa", "role": "QA manager", "reason": "equivalent supplier swap, same composition", "at": "x"}
                await wdb.commit()
            r = await c.post(f"/api/v1/recipes/{rid}/approve", headers=hdr)
            assert r.status_code == 200 and r.json()["status"] == "APPROVED", r.text
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    async with AsyncSessionLocal() as db:
        rec = await db.get(Recipe, rid)
        assert rec.status == RecipeStatus.APPROVED and rec.version == "FL3"
