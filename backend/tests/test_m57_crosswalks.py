"""M57.S03.T004 crosswalks and staff decisions on specialist proposals through the real app (needs ECO_DB=1).

Specialist servers and the IdP are MOCKS (mock-IdP client-credentials token, contract `command`/`crosswalk` documents). A crosswalk
exists only after an ERP decision by someone other than the proposer, links exactly one ERP id + code (never a name), and is
published in the change feed. Synthetic POVU data only.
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


def _staff(uid, *codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=uid, username="staff", email="staff@povu.example", full_name="POVU staff", is_superuser=False,
                           is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms,
                                                                                    access_scopes=[])])


@DB
@pytest.mark.asyncio
async def test_crosswalk_and_price_proposals_need_an_independent_erp_decision():
    from decimal import Decimal

    from sqlalchemy import func, select

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import IdentityLink, ServiceAccount
    from app.models.ecosystem_sync import EcosystemCrosswalk
    from app.models.master import Material, MaterialType, Supplier, UnitOfMeasure
    from app.models.procurement_suggestion import SupplierItemPrice, SupplierItemPriceRevision
    from app.models.user import User
    from app.services.ecosystem_contract import validate
    from app.services.ecosystem_feed import sequence_pending

    s = uuid4().hex[:8]
    chem_sub = str(uuid4())
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        chem = User(email=f"ch-{s}@povu.example", username=f"ch{s}", full_name="POVU formulation chemist", hashed_password="x",
                    is_superuser=True)
        buyer = User(email=f"by-{s}@povu.example", username=f"by{s}", full_name="POVU buyer", hashed_password="x")
        sles = Material(code=f"RM-SLES-{s}", name=f"SLES 70 % {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        cab = Material(code=f"RM-CAPB-{s}", name=f"Cocamidopropyl betaine {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        sup = Supplier(code=f"SUP-{s}", name=f"POVU surfactant supplier {s}")
        db.add_all([chem, buyer, sles, cab, sup])
        await db.flush()
        price = SupplierItemPrice(supplier_id=sup.id, material_id=sles.id, unit_price=180, currency="KES")
        db.add_all([price, IdentityLink(user_id=chem.id, issuer=ISS, subject=chem_sub),
                    ServiceAccount(name="FormuLab server", client_id=f"formulab-{s}", app="formulab", company_id=company.id,
                                   scopes=["commands.write", "feed.read"])])
        await db.commit()
        cid, ids = str(company.id), dict(sles=sles.id, cab=cab.id, price=price.id, chem=chem.id, buyer=buyer.id)
        await sequence_pending(db, company.id)
        await db.commit()

    base = json.loads((VALID / "command.json").read_text(encoding="utf-8"))
    xw = json.loads((VALID / "crosswalk.json").read_text(encoding="utf-8"))

    def cmd(type_, payload, **extra):
        doc = copy.deepcopy(base)
        doc.update(command_id=str(uuid4()), idempotency_key=f"formulab-{uuid4().hex}", company_id=cid, type=type_, payload=payload)
        doc["issued_by"]["user_id"] = chem_sub
        doc.pop("target"), doc.pop("expected_version")
        doc.update(extra)
        return doc

    def link(mat_id, code, external):
        d = copy.deepcopy(xw)
        d.update(erp={"id": str(mat_id), "code": code}, external_id=external)
        d["linked_by"]["user_id"] = chem_sub
        return d

    hdr = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'formulab-{s}', scope='commands.write feed.read')}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        async def propose(doc):
            r = await c.post("/api/v1/sync/commands", json=doc, headers=hdr)
            assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
            return r.json()["command_id"]

        p_ok = await propose(cmd("crosswalk.link", link(ids["sles"], f"RM-SLES-{s}", f"SLES70-{s}")))
        p_clash = await propose(cmd("crosswalk.link", link(ids["cab"], f"RM-CAPB-{s}", f"SLES70-{s}")))     # same external id
        p_wrong = await propose(cmd("crosswalk.link", link(ids["cab"], "RM-NOT-THIS", f"CAPB-{s}")))       # name/code mismatch
        prop = {"price": {"amount": "190.00", "currency": "KES"}, "per": {"value": "1", "unit": "kg"}, "effective_from": "2027-01-01"}
        d_price = cmd("supplier_price.propose", prop, target={"entity": "supplier_price", "id": str(ids["price"])}, expected_version=1)
        d_no = cmd("supplier_price.propose", prop, target={"entity": "supplier_price", "id": str(ids["price"])}, expected_version=1)
        p_price, p_no = await propose(d_price), await propose(d_no)
        try:
            async def decide(pid, approve=True):
                return await c.post(f"/api/v1/ecosystem-proposals/{pid}/decide", json={"approve": approve, "note": "checked"})
            app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(**{**vars(_staff(ids["chem"])), "is_superuser": True})
            r = await decide(p_ok)                                                  # the proposer cannot approve it
            assert r.status_code == 403 and r.json()["detail"]["code"] == "independent_approval_required"
            app.dependency_overrides[get_current_user] = lambda: _staff(ids["buyer"], "products.view")
            only_products = {x["command_id"] for x in (await c.get("/api/v1/ecosystem-proposals")).json()}
            assert p_ok in only_products and p_price not in only_products and p_no not in only_products   # M60 INT-034: price needs procurement.view
            app.dependency_overrides[get_current_user] = lambda: _staff(ids["buyer"], "procurement.view")
            assert {x["command_id"] for x in (await c.get("/api/v1/ecosystem-proposals")).json()} >= {p_price, p_no}
            assert p_ok not in {x["command_id"] for x in (await c.get("/api/v1/ecosystem-proposals")).json()}
            app.dependency_overrides[get_current_user] = lambda: _staff(ids["buyer"], "inventory.view")
            assert (await c.get("/api/v1/ecosystem-proposals")).status_code == 403
            app.dependency_overrides[get_current_user] = lambda: _staff(ids["buyer"], "products.view", "procurement.view")
            listed = {x["command_id"]: x for x in (await c.get("/api/v1/ecosystem-proposals")).json()}
            assert set(listed) >= {p_ok, p_price}
            assert listed[p_ok]["issued_by_name"] == "POVU formulation chemist"   # the proposer by name, not the IdP subject
            assert (await decide(p_ok)).status_code == 403                          # lacks products.edit
            app.dependency_overrides[get_current_user] = lambda: _staff(ids["buyer"], "products.view", "procurement.view", "products.edit",
                                                                        "procurement.create")
            r = await decide(p_ok)
            assert r.status_code == 200 and r.json()["decision"] == "approved", r.text
            assert (await decide(p_ok)).json()["detail"]["code"] == "already_decided"
            r = await decide(p_clash)
            assert r.status_code == 409 and r.json()["detail"]["code"] == "crosswalk_conflict"
            r = await decide(p_wrong)
            assert r.status_code == 422 and r.json()["detail"]["code"] == "erp_record_mismatch"
            assert (await decide(p_price)).status_code == 200
            assert (await decide(p_no, approve=False)).json()["decision"] == "rejected"
            decided = {x["command_id"] for x in (await c.get("/api/v1/ecosystem-proposals", params={"status": "decided"})).json()}
            assert {p_ok, p_price, p_no} <= decided and p_clash not in decided
            # the client learns the decision by replaying the same idempotency key (stored result is the decision now)
            ok = (await c.post("/api/v1/sync/commands", json=d_price, headers=hdr)).json()
            assert ok["status"] == "applied" and ok["record_id"] == str(ids["price"]), ok
            no = (await c.post("/api/v1/sync/commands", json=d_no, headers=hdr)).json()
            assert no["status"] == "rejected" and no["error"]["retryable"] is False and "checked" in no["error"]["detail"], no
            validate("command_result", ok), validate("command_result", no)
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # the approved crosswalk is in the change feed
        events = []
        cursor = ""
        while True:
            page = (await c.get("/api/v1/sync/feed", params={"cursor": cursor}, headers=hdr)).json()
            events += page["events"]
            cursor = page["next_cursor"]
            if not page["has_more"]:
                break
        xs = [e for e in events if e["entity"] == "crosswalk"]
        assert len(xs) == 1 and xs[0]["data"]["external_id"] == f"SLES70-{s}" and xs[0]["data"]["erp_id"] == str(ids["sles"])
        validate("change_event", xs[0])
        prices = [e for e in events if e["entity"] == "supplier_price" and e["record_id"] == str(ids["price"])]
        assert prices[-1]["version"] == 2 and prices[-1]["data"]["unit_price"] == 190.0

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(EcosystemCrosswalk).where(EcosystemCrosswalk.external_id.like(f"%{s}")))).scalars().all()
        assert [(r.erp_id, r.status, r.linked_by) for r in rows] == [(ids["sles"], "active", ids["buyer"])]
        p = await db.get(SupplierItemPrice, ids["price"])
        assert p.unit_price == Decimal("190") and p.changed_by == ids["buyer"]
        revs = (await db.execute(select(func.count()).select_from(SupplierItemPriceRevision)
                                 .where(SupplierItemPriceRevision.price_id == ids["price"]))).scalar()
        assert revs == 2                                                            # the old price stays in the history


@DB
@pytest.mark.asyncio
async def test_a07_two_companies_may_link_the_same_specialist_id_one_company_only_once():
    """Own audit A07: the crosswalk unique key was global (system, entity, external_id). The "already linked" check runs under the
    company's row security and cannot see another company's link, so a second company's approval of the same FormuLab id failed with
    an IntegrityError (500) that also told it the id exists elsewhere. The key is now per company."""
    import uuid
    from sqlalchemy.exc import IntegrityError
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.ecosystem_sync import EcosystemCrosswalk
    s = uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        cos = [Company(name=f"POVU crosswalk co {s}{n}", short_code=f"X{s}{n}") for n in "AB"]
        db.add_all(cos)
        await db.commit()
        ids = [c.id for c in cos]
    ext = f"FL-POVU-{s}"

    def row(code):
        return EcosystemCrosswalk(id=uuid.uuid4(), entity="product", erp_id=uuid.uuid4(), erp_code=code, system="formulab",
                                  external_id=ext, status="active")
    for cid in ids:
        with company_context(cid):
            async with AsyncSessionLocal() as db:
                db.add(row(f"POVU-DW-500-{s}"))
                await db.commit()                                   # the old global key refused company B here
    with company_context(ids[0]):
        async with AsyncSessionLocal() as db:
            db.add(row(f"POVU-DW-750-{s}"))
            with pytest.raises(IntegrityError):                      # inside one company the id still links once
                await db.commit()
