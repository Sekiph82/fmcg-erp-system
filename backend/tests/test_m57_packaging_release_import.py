"""M57.S03.T006 PackLab packaging_spec_release import and the ERP release gate through the real app (needs ECO_DB=1).

The PackLab server is a MOCK: requests are the contract's golden fixtures (packaging_spec_release, __designed_jerrycan,
__no_artifacts) with this database's ERP ids, sent with a mock-IdP client-credentials token. Real-server acceptance waits for
PackLab PL-0502+. Synthetic POVU packaging data only.
"""
import copy
import json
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
VALID = Path(__file__).resolve().parents[2] / "contracts" / "v1" / "fixtures" / "valid"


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
async def test_packaging_release_import_and_release_gate():
    from sqlalchemy import select

    from app.core.deps import get_current_user
    from app.core.totp import create_stepup_token
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import IdentityLink, ServiceAccount
    from app.models.master import Material, MaterialType, UnitOfMeasure
    from app.models.user import User
    from app.services.packaging_import import release_digest

    s = uuid4().hex[:8]
    eng_sub = str(uuid4())
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        eng = User(email=f"pe-{s}@povu.example", username=f"pe{s}", full_name="POVU packaging engineer", hashed_password="x")
        qa = User(email=f"qa-{s}@povu.example", username=f"qa{s}", full_name="POVU QA manager", hashed_password="x")
        jc = Material(code=f"PK-JC-5L-HDPE-{s}", name=f"POVU 5 L jerrycan {s}", material_type=MaterialType.PACKAGING,
                      uom=UnitOfMeasure.PCS)
        btl = Material(code=f"PK-BTL-500-PET-{s}", name=f"POVU 500 ml bottle {s}", material_type=MaterialType.PACKAGING,
                       uom=UnitOfMeasure.PCS)
        db.add_all([eng, qa, jc, btl])
        await db.flush()
        db.add_all([IdentityLink(user_id=eng.id, issuer=ISS, subject=eng_sub),
                    ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=company.id,
                                   scopes=["packaging_release.import"])])
        from app.models.ecosystem_artifacts import EcosystemArtifact     # S03.T011: referenced files must be uploaded (READY)
        for name in ("packaging_spec_release", "packaging_spec_release__designed_jerrycan"):
            for a in json.loads((VALID / f"{name}.json").read_text(encoding="utf-8"))["artifacts"]:
                db.add(EcosystemArtifact(content_sha256=a["content_sha256"], byte_size=a["byte_size"], media_type=a["media_type"],
                                         file_name=a["file_name"], status="READY"))
        await db.commit()
        cid = str(company.id)
        U = {"eng": _perm_user(eng, "quality.view", "quality.create", "quality.approve"),
             "qa": _perm_user(qa, "quality.view", "quality.create", "quality.approve")}

    def prepare(name, item):
        doc = json.loads((VALID / f"{name}.json").read_text(encoding="utf-8"))
        doc["release_id"], doc["company_id"] = str(uuid4()), cid
        doc["packaging_item"] = {"id": str(item.id), "code": item.code}
        doc["approval"]["approver"]["user_id"] = eng_sub
        _, digest = release_digest(doc)
        doc["content_sha256"] = doc["approval"]["content_sha256"] = digest
        return doc

    svc = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='packaging_release.import')}"}
    url = "/api/v1/ecosystem/packaging-releases"
    designed, measured, bare = (prepare("packaging_spec_release__designed_jerrycan", jc), prepare("packaging_spec_release", btl),
                                prepare("packaging_spec_release__no_artifacts", btl))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.post(url, json=designed)).status_code == 401
        est = copy.deepcopy(measured)
        est["dimensions"][0]["evidence"] = {"provenance": "estimate", "scale_state": "relative"}
        r = await c.post(url, json=est, headers=svc)                               # unknown/estimated geometry never imported
        assert r.status_code == 422 and r.json()["detail"]["code"] == "contract_validation_failed"
        tampered = copy.deepcopy(designed)
        tampered["empty_weight"]["value"] = "190"                                  # 1.2.0: every spec field is digested
        r = await c.post(url, json=tampered, headers=svc)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "digest_mismatch"
        no_key = copy.deepcopy(bare)                                               # 1.2.1: [] is canonical, the key may be omitted
        del no_key["artifacts"]
        r = await c.post(url, json=no_key, headers=svc)
        assert r.status_code == 201, r.text
        ids = {}
        for k, doc in (("designed", designed), ("measured", measured)):
            r = await c.post(url, json=doc, headers=svc)
            assert r.status_code == 201 and r.json()["status"] == "DRAFT", r.text
            ids[k] = r.json()["id"]
        assert (await c.post(url, json=designed, headers=svc)).json()["id"] == ids["designed"]    # idempotent

        def who(k):
            app.dependency_overrides[get_current_user] = lambda: U[k]
        step = lambda k: {"X-Step-Up-Token": create_stepup_token(str(U[k].id), "packaging_spec.approve")}  # noqa: E731
        try:
            who("eng")       # the PackLab approver cannot release it in ERP
            r = await c.post(f"/api/v1/packaging-specs/{ids['measured']}/approve", headers=step("eng"))
            assert r.status_code == 403 and r.json()["detail"]["code"] == "independent_approval_required"
            who("qa")
            assert (await c.post(f"/api/v1/packaging-specs/{ids['measured']}/approve")).status_code == 401   # step-up
            r = await c.post(f"/api/v1/packaging-specs/{ids['measured']}/approve", headers=step("qa"))
            assert r.status_code == 200 and r.json()["status"] == "APPROVED", r.text
            # designed geometry: no production approval before first-article metric_verified evidence
            r = await c.post(f"/api/v1/packaging-specs/{ids['designed']}/approve", headers=step("qa"))
            assert r.status_code == 409 and r.json()["detail"]["code"] == "first_article_required"
            fa = f"/api/v1/packaging-specs/{ids['designed']}/first-article"
            bad = {"reference": "FAI-0001", "measurements": [{"name": "overall_height", "value": "290.4", "unit": "mm",
                                                               "scale_state": "metric_unverified", "calibration_ref": "CAL-HT-01"}]}
            assert (await c.post(fa, json=bad)).json()["detail"]["code"] == "first_article_incomplete"
            out = {**bad, "measurements": [{**bad["measurements"][0], "scale_state": "metric_verified", "value": "292.5"}]}
            assert (await c.post(fa, json=out)).json()["detail"]["code"] == "first_article_out_of_tolerance"
            ok = {**bad, "measurements": [{**bad["measurements"][0], "scale_state": "metric_verified"}]}
            assert (await c.post(fa, json=ok)).status_code == 200
            r = await c.post(f"/api/v1/packaging-specs/{ids['designed']}/approve", headers=step("qa"))
            assert r.status_code == 200 and r.json()["status"] == "APPROVED", r.text
            d = (await c.get(f"/api/v1/packaging-specs/{ids['designed']}")).json()
            assert d["first_article"]["reference"] == "FAI-0001" and d["source_revision_id"].startswith("packaging-asset:")
            # staff UI (packaging-specs page): material code/name in list and detail, the release's READY files to download
            assert d["material"]["code"] == jc.code and [a["file_name"] for a in d["artifacts"]] == \
                [a["file_name"] for a in designed["artifacts"]]
            listed = {x["id"]: x for x in (await c.get("/api/v1/packaging-specs")).json()}
            assert listed[ids["measured"]]["material"]["code"] == btl.code
        finally:
            app.dependency_overrides.pop(get_current_user, None)
