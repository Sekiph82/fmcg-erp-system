"""M57.S03.T011 PackLab independent-review findings through the real app (needs ECO_DB=1 for the DB test).

1. Least privilege: a service-account token gets only the scopes it requests (OAuth scope, Entra scp / app roles) that the account
   also holds; nothing requested or nothing matching = no scope (403), never the account's full set.
2. A release that references artifacts is imported only when every artifact is stored for the same company and READY.
The PackLab server and the IdP are MOCKS (mock-IdP client-credentials tokens, contract fixtures). Synthetic POVU data only.
"""
import copy
import hashlib
import json
import os
import time
from pathlib import Path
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


def test_requested_scopes_union_of_scope_scp_roles():
    from app.services.ecosystem_identity import requested_scopes
    assert requested_scopes({}) == set()
    assert requested_scopes({"scope": "feed.read artifacts.write"}) == {"feed.read", "artifacts.write"}
    assert requested_scopes({"scp": "feed.read"}) == {"feed.read"}
    assert requested_scopes({"roles": ["packaging_release.import"]}) == {"packaging_release.import"}
    assert requested_scopes({"scope": "a", "scp": ["b"], "roles": "c d", "aud": "x"}) == {"a", "b", "c", "d"}
    assert requested_scopes({"scope": None, "roles": {"k": 1}}) == set()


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


@DB
@pytest.mark.asyncio
async def test_scopes_are_least_privilege_and_artifacts_must_be_ready():
    from sqlalchemy import select, text

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_artifacts import EcosystemArtifact
    from app.models.ecosystem_identity import IdentityLink, ServiceAccount
    from app.models.master import Material, MaterialType, UnitOfMeasure
    from app.models.user import User
    from app.services.packaging_import import release_digest

    s = uuid4().hex[:8]
    eng_sub = str(uuid4())
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        other = Company(name=f"Other {s}", short_code=f"O{s}"[:20])
        eng = User(email=f"pe-{s}@povu.example", username=f"pe{s}", full_name="POVU packaging engineer", hashed_password="x")
        btl = Material(code=f"PK-BTL-750-PET-{s}", name=f"POVU 750 ml bottle {s}", material_type=MaterialType.PACKAGING,
                       uom=UnitOfMeasure.PCS)
        db.add_all([other, eng, btl])
        await db.flush()
        db.add_all([IdentityLink(user_id=eng.id, issuer=ISS, subject=eng_sub),
                    ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=company.id,
                                   scopes=["packaging_release.import", "artifacts.write"])])
        await db.commit()
        cid, other_id = str(company.id), other.id

    def sha(tag):
        return hashlib.sha256(f"{tag}-{s}".encode()).hexdigest()

    def release(digest):
        doc = json.loads((VALID / "packaging_spec_release__no_artifacts.json").read_text(encoding="utf-8"))
        doc["release_id"], doc["company_id"] = str(uuid4()), cid
        doc["packaging_item"] = {"id": str(btl.id), "code": btl.code}
        doc["approval"]["approver"]["user_id"] = eng_sub
        doc["artifacts"] = [{"artifact_id": str(uuid4()), "media_type": "application/pdf", "byte_size": 2048,
                             "content_sha256": digest, "file_name": "povu-bottle-750-drawing.pdf", "kind": "drawing"}]
        _, d = release_digest(doc)
        doc["content_sha256"] = doc["approval"]["content_sha256"] = d
        return doc

    url = "/api/v1/ecosystem/packaging-releases"
    hdr = lambda **claims: {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', **claims)}"}  # noqa: E731
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        # 1. least privilege
        doc = release(sha("missing"))
        assert (await c.post(url, json=doc, headers=hdr())).status_code == 403                               # no scope claim
        assert (await c.post(url, json=doc, headers=hdr(scope="feed.read commands.write"))).status_code == 403   # none held
        r = await c.post("/api/v1/ecosystem/artifacts/upload-requests", json={}, headers=hdr(scope="packaging_release.import"))
        assert r.status_code == 403                                                                          # partial: only what was asked
        r = await c.post("/api/v1/ecosystem/artifacts/upload-requests", json={}, headers=hdr(roles=["packaging_release.import"]))
        assert r.status_code == 403                                                                          # Entra roles-only, same rule

        # 2. referenced artifacts: missing, PENDING, another company's -> refused; READY in this company -> imported
        for claims in ({"scope": "packaging_release.import feed.read"}, {"roles": ["packaging_release.import"]}):
            r = await c.post(url, json=doc, headers=hdr(**claims))
            assert r.status_code == 409 and r.json()["detail"]["code"] == "artifact_not_available", r.text
        async with AsyncSessionLocal() as db:
            db.add(EcosystemArtifact(content_sha256=sha("pending"), byte_size=2048, media_type="application/pdf",
                                     file_name="p.pdf", status="PENDING"))
            await db.execute(text("INSERT INTO ecosystem_artifacts (id, company_id, content_sha256, byte_size, media_type, file_name, "
                                  "status) VALUES (:i, :c, :h, 2048, 'application/pdf', 'f.pdf', 'READY')"),
                             {"i": uuid4(), "c": other_id, "h": sha("foreign")})
            db.add(EcosystemArtifact(content_sha256=sha("ready"), byte_size=2048, media_type="application/pdf",
                                     file_name="r.pdf", status="READY"))
            db.add(EcosystemArtifact(content_sha256=sha("size"), byte_size=999, media_type="application/pdf",
                                     file_name="s.pdf", status="READY"))
            await db.commit()
        for tag in ("pending", "foreign", "size"):
            r = await c.post(url, json=release(sha(tag)), headers=hdr(scope="packaging_release.import"))
            assert r.status_code == 409 and r.json()["detail"]["code"] == "artifact_not_available", (tag, r.text)
        r = await c.post(url, json=copy.deepcopy(release(sha("ready"))), headers=hdr(roles=["packaging_release.import"]))
        assert r.status_code == 201 and r.json()["status"] == "DRAFT", r.text
