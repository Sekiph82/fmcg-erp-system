"""Contract 1.3.0: packaging_spec.qc_result and packaging_spec.revision_evidence commands through the real app (needs ECO_DB=1).

The PackLab server and the IdP are MOCKS (mock-IdP client-credentials token, contract `command` documents built from the golden
fixtures). The ERP decides the QC verdict against the released tolerances; neither command approves or changes the spec.
Synthetic POVU packaging data only.
"""
import copy
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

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


def _fixture(name):
    return json.loads((VALID / f"{name}.json").read_text(encoding="utf-8"))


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
async def test_qc_result_verdict_and_revision_evidence():
    from sqlalchemy import select

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.audit_log import AuditLog
    from app.models.company import Company
    from app.models.ecosystem_identity import IdentityLink, ServiceAccount
    from app.models.ecosystem_packaging import PackagingQcResult, PackagingSpec
    from app.models.master import Material, MaterialType, UnitOfMeasure
    from app.models.user import User
    from app.services.ecosystem_contract import validate
    from app.services.packaging_import import release_digest

    s = uuid4().hex[:8]
    qa_sub, clerk_sub = str(uuid4()), str(uuid4())
    release = _fixture("packaging_spec_release")
    release["release_id"] = str(uuid4())
    body, digest = release_digest(release)
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        qa = User(email=f"qa-{s}@povu.example", username=f"qa{s}", full_name="POVU QC inspector", hashed_password="x",
                  is_superuser=True)
        clerk = User(email=f"cl-{s}@povu.example", username=f"cl{s}", full_name="POVU clerk without rights", hashed_password="x")
        btl = Material(code=f"PK-BTL-500-PET-{s}", name=f"POVU 500 ml bottle {s}", material_type=MaterialType.PACKAGING,
                       uom=UnitOfMeasure.PCS)
        svc = ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=company.id,
                             scopes=["commands.write"])
        db.add_all([qa, clerk, btl, svc])
        await db.flush()
        spec = PackagingSpec(release_id=UUID(release["release_id"]), material_id=btl.id, source_asset_id=release["source"]["asset_id"],
                             source_revision_id=release["source"]["revision_id"], family="bottle", dimensions=release["dimensions"],
                             release_body=body, content_sha256=digest, status="DRAFT", needs_first_article=0,
                             approver_subject=qa_sub, source_approver_user_id=qa.id,
                             released_at=datetime(2026, 11, 30, 9, tzinfo=timezone.utc), service_account_id=svc.id)
        db.add_all([spec, IdentityLink(user_id=qa.id, issuer=ISS, subject=qa_sub),
                    IdentityLink(user_id=clerk.id, issuer=ISS, subject=clerk_sub)])
        await db.commit()
        cid, spec_id, qa_id, btl_ref = str(company.id), spec.id, qa.id, {"id": str(btl.id), "code": btl.code}

    base = _fixture("command")

    def cmd(type_, payload, who=qa_sub):
        doc = copy.deepcopy(base)
        doc.update(command_id=str(uuid4()), idempotency_key=f"packlab-{uuid4().hex}", company_id=cid, type=type_, payload=payload,
                   source_system="packlab")
        doc["issued_by"]["user_id"] = who
        doc.pop("target"), doc.pop("expected_version")
        return doc

    def qc(inspection, **changes):
        p = _fixture("packaging_qc_result_payload")
        p.update(release_id=release["release_id"], content_sha256=digest, inspection_id=inspection)
        for name, m in changes.items():
            next(x for x in p["measurements"] if x["name"] == name).update(m)
        return p

    hdr = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='commands.write')}"}
    url = "/api/v1/sync/commands"

    async def stored(record_id):
        async with AsyncSessionLocal() as db:
            return await db.get(PackagingQcResult, record_id)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        async def post(doc):
            r = await c.post(url, json=doc, headers=hdr)
            assert r.status_code == 200, r.text
            validate("command_result", r.json())
            return r

        # pass: every measured dimension in tolerance and metric_verified
        good = cmd("packaging_spec.qc_result", qc(f"QC-{s}-1"))
        r = await post(good)
        assert r.json()["status"] == "applied" and r.json()["entity"] == "packaging_qc_result", r.text
        ok_id = r.json()["record_id"]
        row = await stored(ok_id)
        assert row.verdict == "pass" and row.inspector_user_id == qa_id and all(x["pass"] for x in row.results)
        again = await post(good)                                                # command replay
        assert again.json() == r.json() and again.headers["Idempotent-Replay"] == "true"
        r = await post(cmd("packaging_spec.qc_result", qc(f"QC-{s}-1")))         # same inspection, same content, new command
        assert r.json()["status"] == "applied" and r.json()["record_id"] == ok_id
        r = await post(cmd("packaging_spec.qc_result", qc(f"QC-{s}-1", overall_height={"value": "210.4"})))
        assert r.json()["status"] == "rejected" and "inspection id" in r.json()["error"]["detail"]

        # fail: out of tolerance, and an unverified scale, are stored as fail with the reason per dimension
        r = await post(cmd("packaging_spec.qc_result", qc(f"QC-{s}-2", overall_height={"value": "211.0"},
                                                          neck_finish_diameter={"scale_state": "metric_unverified"})))
        assert r.json()["status"] == "applied"
        row = await stored(r.json()["record_id"])
        res = {x["name"]: x for x in row.results}
        assert row.verdict == "fail" and res["overall_height"]["in_tolerance"] is False
        assert res["neck_finish_diameter"]["in_tolerance"] is True and res["neck_finish_diameter"]["metric_verified"] is False
        r = await post(cmd("packaging_spec.qc_result", qc(f"QC-{s}-3", overall_height={"unit": "cm", "value": "21.02"})))
        assert (await stored(r.json()["record_id"])).verdict == "fail"          # unit must equal the released unit

        # refusals
        unknown = qc(f"QC-{s}-4")
        unknown["measurements"].append({"name": "wall_thickness", "value": "0.4", "unit": "mm", "scale_state": "metric_verified"})
        r = await post(cmd("packaging_spec.qc_result", unknown))
        assert r.json()["status"] == "rejected" and r.json()["error"]["code"] == "validation_failed"
        assert "dimension" in r.json()["error"]["detail"]
        r = await post(cmd("packaging_spec.qc_result", {**qc(f"QC-{s}-5"), "content_sha256": "0" * 64}))
        assert r.json()["status"] == "rejected" and "digest" in r.json()["error"]["detail"]
        r = await post(cmd("packaging_spec.qc_result", {**qc(f"QC-{s}-6"), "verdict": "pass"}))    # the client never decides
        assert r.json()["status"] == "rejected" and r.json()["error"]["code"] == "validation_failed"
        r = await post(cmd("packaging_spec.qc_result", qc(f"QC-{s}-7"), who=clerk_sub))
        assert r.json()["status"] == "rejected" and r.json()["error"]["code"] == "forbidden"
        assert "quality.create" in r.json()["error"]["detail"]

        # revision evidence: audit log only, never an approval
        ev = _fixture("packaging_revision_evidence_payload")
        ev.update(source_event_id=f"packlab-event:{s}", release_id=release["release_id"], content_sha256=digest)
        ev["actor"]["user_id"] = qa_sub
        r = await post(cmd("packaging_spec.revision_evidence", ev))
        assert r.json() == {"command_id": r.json()["command_id"], "status": "applied"}
        stranger = {**ev, "source_event_id": f"packlab-event:{s}-2", "actor": {**ev["actor"], "user_id": str(uuid4())}}
        assert (await post(cmd("packaging_spec.revision_evidence", stranger))).json()["status"] == "applied"
        r = await post(cmd("packaging_spec.revision_evidence", {**ev, "event": "erp_approved"}))
        assert r.json()["status"] == "rejected" and r.json()["error"]["code"] == "validation_failed"

        # packaging_spec.import_release through the command API takes the contract form {"release": ...}, not a bare release
        rel2 = copy.deepcopy(release)
        rel2.update(release_id=str(uuid4()), company_id=cid, packaging_item=btl_ref, artifacts=[])
        rel2["approval"]["approver"]["user_id"] = qa_sub
        _, d2 = release_digest(rel2)
        rel2["content_sha256"] = rel2["approval"]["content_sha256"] = d2
        r = await post(cmd("packaging_spec.import_release", {"release": rel2}))
        assert r.json()["status"] == "applied" and r.json()["entity"] == "packaging_spec_release", r.text
        r = await post(cmd("packaging_spec.import_release", rel2))
        assert r.json()["status"] == "rejected" and r.json()["error"]["code"] == "validation_failed"

        # read-only list on the staff detail
        perms = [SimpleNamespace(code=x, module="quality", action=x.split(".")[1], is_active=True) for x in ("quality.view",)]
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=qa_id, username=f"qa{s}", email=f"qa-{s}@povu.example", full_name="POVU QC inspector", is_superuser=False,
            is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])
        try:
            d = (await c.get(f"/api/v1/packaging-specs/{spec_id}")).json()
        finally:
            app.dependency_overrides.pop(get_current_user, None)
        assert sorted((q["inspection_id"], q["verdict"]) for q in d["qc_results"]) == \
            [(f"QC-{s}-1", "pass"), (f"QC-{s}-2", "fail"), (f"QC-{s}-3", "fail")]

    async with AsyncSessionLocal() as db:
        spec = await db.get(PackagingSpec, spec_id)
        assert spec.status == "DRAFT" and spec.first_article is None and spec.approved_by is None     # nothing approved
        logs = (await db.execute(select(AuditLog).where(AuditLog.event_type == "ECOSYSTEM_SOURCE_EVIDENCE",
                                                        AuditLog.target_id == release["release_id"]))).scalars().all()
        by_event = {x.details["source_event_id"]: x for x in logs}
        assert set(by_event) == {f"packlab-event:{s}", f"packlab-event:{s}-2"}
        mine = by_event[f"packlab-event:{s}"]
        assert mine.actor_id == qa_id and mine.target_name == f"approved {ev['revision_id']}"
        assert mine.details["actor_linked_erp_user"] is True and mine.details["content_sha256"] == digest
        assert by_event[f"packlab-event:{s}-2"].details["actor_linked_erp_user"] is False
