"""M57.S03.T002 command API through the real app (needs ECO_DB=1).

FormuLab/PackLab servers and the IdP are MOCKS (mock-IdP client-credentials token, contract `command` documents). Every result and
error is validated against the released contract. Synthetic POVU data only.
"""
import copy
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
async def test_commands_idempotency_reauthorization_versions_and_stock_ledger():
    from decimal import Decimal

    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import IdentityLink, ServiceAccount
    from app.models.inventory import Stock
    from app.models.master import Material, MaterialType, Product, ProductCategory, Supplier, UnitOfMeasure, Warehouse, WarehouseType
    from app.models.procurement_suggestion import SupplierItemPrice
    from app.models.user import User
    from app.services.ecosystem_contract import validate
    from app.services.ecosystem_feed import sequence_pending

    s = uuid4().hex[:8]
    boss_sub, clerk_sub = str(uuid4()), str(uuid4())
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        boss = User(email=f"wh-{s}@povu.example", username=f"wh{s}", full_name="POVU stock controller", hashed_password="x",
                    is_superuser=True)
        clerk = User(email=f"cl-{s}@povu.example", username=f"cl{s}", full_name="POVU clerk without rights", hashed_password="x")
        prod = Product(sku=f"POVU-DW-500-{s}", name=f"POVU dishwash 500 ml {s}", category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
        wh = Warehouse(code=f"WH-FG-{s}", name=f"POVU finished goods {s}", warehouse_type=WarehouseType.FINISHED_GOODS,
                       company_id=company.id)
        sup = Supplier(code=f"SUP-{s}", name=f"POVU surfactant supplier {s}")
        mat = Material(code=f"RM-SLES-{s}", name=f"SLES 70 % {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([boss, clerk, prod, wh, sup, mat])
        await db.flush()
        price = SupplierItemPrice(supplier_id=sup.id, material_id=mat.id, unit_price=180, currency="KES")
        db.add_all([price, IdentityLink(user_id=boss.id, issuer=ISS, subject=boss_sub),
                    IdentityLink(user_id=clerk.id, issuer=ISS, subject=clerk_sub),
                    ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=company.id,
                                   scopes=["commands.write", "feed.read"])])
        await db.commit()
        cid, ids = str(company.id), dict(prod=prod.id, wh=wh.id, price=price.id, mat=mat.id)
        await sequence_pending(db, company.id)     # the price now has feed version 1
        await db.commit()

    base = json.loads((VALID / "command.json").read_text(encoding="utf-8"))

    def cmd(type_, payload, who=boss_sub, **extra):
        doc = copy.deepcopy(base)
        doc.update(command_id=str(uuid4()), idempotency_key=f"packlab-{uuid4().hex}", company_id=cid, type=type_, payload=payload,
                   source_system="packlab")
        doc["issued_by"]["user_id"] = who
        doc.pop("target"), doc.pop("expected_version")
        doc.update(extra)
        return doc

    def move(direction, qty, reason="Pilot pallet (synthetic)", **p):
        return {"item": {"id": str(ids["prod"]), "code": f"POVU-DW-500-{s}"}, "warehouse": {"id": str(ids["wh"]), "code": f"WH-FG-{s}"},
                "quantity": {"value": str(qty), "unit": "pcs"}, "direction": direction, "reason": reason, **p}

    hdr = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='commands.write')}"}
    feed_only = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='feed.read')}"}
    url = "/api/v1/sync/commands"

    async def stock_qty():
        async with AsyncSessionLocal() as db:
            st = (await db.execute(select(Stock).where(Stock.product_id == ids["prod"], Stock.warehouse_id == ids["wh"]))).scalar_one_or_none()
            return st.quantity_on_hand if st else Decimal("0")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        async def post(doc, ok=200, headers=hdr):
            r = await c.post(url, json=doc, headers=headers)
            assert r.status_code == ok, r.text
            validate("command_result" if ok == 200 else "error", r.json())
            return r

        assert (await c.post(url, json=cmd("stock.movement", move("in", 50)), headers=feed_only)).status_code == 403   # scope
        bad = cmd("stock.movement", move("in", 50))
        del bad["issued_by"]
        assert (await post(bad, 422)).json()["code"] == "validation_failed"
        other = cmd("stock.movement", move("in", 50), company_id=str(uuid4()))
        assert (await post(other, 403)).json()["code"] == "forbidden"

        receipt = cmd("stock.movement", move("in", 50))
        r = await post(receipt)
        assert r.json()["status"] == "applied" and r.headers["Idempotent-Replay"] == "false"
        again = await post(receipt)                                                       # replay: same outcome, applied once
        assert again.json() == r.json() and again.headers["Idempotent-Replay"] == "true" and await stock_qty() == 50
        changed = copy.deepcopy(receipt)
        changed["payload"]["quantity"]["value"] = "500"
        assert (await post(changed, 409)).json()["code"] == "idempotency_conflict"

        r = await post(cmd("stock.movement", move("out", 80)))                              # ERP rule: no negative stock
        assert r.json()["status"] == "rejected" and r.json()["error"]["code"] == "validation_failed" and await stock_qty() == 50
        r = await post(cmd("stock.count", move("in", 45, reason="Cycle count bay A (synthetic)")))
        assert r.json()["status"] == "pending_approval" and r.json()["approval_request_id"] and await stock_qty() == 50   # M60: a count waits for the manager
        await post(cmd("stock.movement", move("out", 5)))
        r = await post(cmd("stock.movement", move("in", 10)))
        mv = r.json()["record_id"]
        r = await post(cmd("stock.correction", move("in", 10, reason="Booked twice (synthetic)", reverses_movement_id=mv)))
        assert r.json()["status"] == "applied" and await stock_qty() == 45
        mat_move = move("in", 5)
        mat_move["item"] = {"id": str(ids["mat"]), "code": f"RM-SLES-{s}"}
        r = await post(cmd("stock.movement", mat_move))                                     # materials: ERP receipt/production
        assert r.json()["status"] == "rejected" and "materials" in r.json()["error"]["detail"]

        # re-authorization on receipt: the person must be linked and hold the right now
        r = await post(cmd("stock.movement", move("in", 1), who=str(uuid4())))
        assert r.json()["status"] == "rejected" and r.json()["error"]["code"] == "forbidden"
        r = await post(cmd("stock.movement", move("in", 1), who=clerk_sub))
        assert r.json()["status"] == "rejected" and "inventory.create" in r.json()["error"]["detail"] and await stock_qty() == 45

        # expected_version against the change feed; proposals wait for ERP staff
        prop = {"price": {"amount": "190.00", "currency": "KES"}, "per": {"value": "1", "unit": "kg"}, "effective_from": "2027-01-01"}
        target = {"entity": "supplier_price", "id": str(ids["price"])}
        stale = await post(cmd("supplier_price.propose", prop, target=target, expected_version=7), 409)
        assert stale.json()["code"] == "version_conflict" and stale.json()["current_version"] == 1
        r = await post(cmd("supplier_price.propose", prop, target=target, expected_version=1))
        assert r.json()["status"] == "pending_approval" and r.json()["approval_request_id"]
    async with AsyncSessionLocal() as db:
        p = await db.get(SupplierItemPrice, ids["price"])
        assert p.unit_price == Decimal("180")                                               # a proposal changes nothing
