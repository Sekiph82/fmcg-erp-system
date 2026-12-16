"""M60 G2 shared fixtures for the ecosystem command tests (ECO_DB=1): mock IdP, a company with a stock controller, one POVU product,
one warehouse and a service account. FormuLab/PackLab/IdP are MOCKS. Synthetic POVU data only."""
import copy
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
ISS, AUD = "https://idp.povu.example/realms/povu", "povu-erp-api"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
VALID = Path(__file__).resolve().parents[2] / "contracts" / "v1" / "fixtures" / "valid"


def token(sub, **extra):
    now = int(time.time())
    return jwt.encode({"iss": ISS, "aud": AUD, "sub": sub, "iat": now, "exp": now + 300, **extra}, KEY, algorithm="RS256",
                      headers={"kid": "k1"})


@pytest_asyncio.fixture(autouse=True)
async def mock_idp(monkeypatch):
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


async def seed(scopes=("commands.write", "feed.read"), company_id=None):
    """-> dict(s, cid, boss_sub, ids, hdr, cmd, move). A fresh company-less seed uses the first company."""
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.ecosystem_identity import IdentityLink, ServiceAccount
    from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    from app.models.user import User
    s = uuid4().hex[:8]
    boss_sub = str(uuid4())
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        boss = User(email=f"wh-{s}@povu.example", username=f"wh{s}", full_name="POVU stock controller", hashed_password="x",
                    is_superuser=True)
        prod = Product(sku=f"POVU-DW-500-{s}", name=f"POVU dishwash 500 ml {s}", category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
        wh = Warehouse(code=f"WH-FG-{s}", name=f"POVU finished goods {s}", warehouse_type=WarehouseType.FINISHED_GOODS,
                       company_id=company.id)
        db.add_all([boss, prod, wh])
        await db.flush()
        db.add_all([IdentityLink(user_id=boss.id, issuer=ISS, subject=boss_sub),
                    ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=company.id,
                                   scopes=list(scopes))])
        await db.commit()
        cid, ids = str(company.id), dict(prod=prod.id, wh=wh.id, boss=boss.id)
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

    hdr = {"Authorization": f"Bearer {token(str(uuid4()), azp=f'packlab-{s}', scope=' '.join(scopes))}"}
    return dict(s=s, cid=cid, boss_sub=boss_sub, ids=ids, hdr=hdr, cmd=cmd, move=move)


async def stock_qty(ids):
    from decimal import Decimal

    from sqlalchemy import func, select

    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Stock
    async with AsyncSessionLocal() as db:
        v = (await db.execute(select(func.sum(Stock.quantity_on_hand)).where(Stock.product_id == ids["prod"],
                                                                              Stock.warehouse_id == ids["wh"]))).scalar()
        return v or Decimal("0")


async def add_bins(env, codes=("A1", "B1"), wh_id=None, zone_type="FINISHED_GOODS"):
    """Storage locations `codes` in the seed warehouse (or wh_id); -> {code: location id}."""
    from app.db.session import AsyncSessionLocal
    from app.models.wms import StorageLocation, WarehouseZone, ZoneType
    async with AsyncSessionLocal() as db:
        z = WarehouseZone(warehouse_id=wh_id or env["ids"]["wh"], code=f"Z{uuid4().hex[:6]}", name="POVU zone",
                          zone_type=ZoneType(zone_type))
        db.add(z)
        await db.flush()
        locs = {c: StorageLocation(zone_id=z.id, code=c, name=f"Bin {c}") for c in codes}
        db.add_all(locs.values())
        await db.commit()
        return {c: l.id for c, l in locs.items()}


async def add_product(env, uom, suffix):
    from app.db.session import AsyncSessionLocal
    from app.models.master import Product, ProductCategory
    async with AsyncSessionLocal() as db:
        pr = Product(sku=f"POVU-{suffix}-{env['s']}", name=f"POVU {suffix} {env['s']}", category=ProductCategory.HOUSEHOLD, uom=uom)
        db.add(pr)
        await db.commit()
        return pr.id, pr.sku


async def add_warehouse(env, tag):
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.master import Warehouse, WarehouseType
    async with AsyncSessionLocal() as db:
        co = (await db.execute(select(Company).limit(1))).scalar_one()
        w = Warehouse(code=f"WH-{tag}-{env['s']}", name=f"POVU {tag} {env['s']}", warehouse_type=WarehouseType.FINISHED_GOODS, company_id=co.id)
        db.add(w)
        await db.commit()
        return w.id, w.code


async def stock_rows(item_col, item_id):
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Stock
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(Stock).where(item_col == item_id))).scalars().all()


async def make_user(roles=(), superuser=False):
    """A fresh active ERP user holding `roles` (created when missing); -> user id."""
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.role import Role
    from app.models.user import User
    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        rs = []
        for name in roles:
            r = (await db.execute(select(Role).where(Role.name == name))).scalar_one_or_none()
            if r is None:
                r = Role(name=name, description=f"synthetic {name}")
                db.add(r)
                await db.flush()
            rs.append(r)
        u = User(email=f"u{s}@povu.example", username=f"u{s}", full_name=f"POVU {'/'.join(roles) or 'user'} {s}", hashed_password="x",
                 is_superuser=superuser)
        db.add(u)
        await db.flush()
        for r in rs:
            await db.execute(__import__("sqlalchemy").text("INSERT INTO user_role (user_id, role_id) VALUES (:u, :r)"), {"u": u.id, "r": r.id})
        await db.commit()
        return u.id


async def load_user(db, user_id):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models.role import Role
    from app.models.user import User
    return (await db.execute(select(User).where(User.id == user_id).options(
        selectinload(User.roles).selectinload(Role.permissions), selectinload(User.access_scopes)))).scalar_one()


async def decide_as(user_id, adj_id, approve=True, note="ok"):
    """Run the manager decision as `user_id` (service level); -> adjustment dict. HTTPException propagates."""
    from app.db.session import AsyncSessionLocal
    from app.services import stock_adjustments as sa
    async with AsyncSessionLocal() as db:
        u = await load_user(db, user_id)
        adj = await sa.decide(db, adj_id, u, approve, note)
        await db.commit()
        return sa.out(adj)


async def add_material(env, uom, suffix, cost=None, lots=("LOT-A",), qty=1000, loc=None):
    """A raw material with lots and `qty` kg per lot in the seed warehouse (optionally in bin `loc`); -> (id, code, {lot: id})."""
    from decimal import Decimal

    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Lot, Stock, StockType
    from app.models.master import Material, MaterialType
    async with AsyncSessionLocal() as db:
        m = Material(code=f"RM-{suffix}-{env['s']}", name=f"POVU {suffix} {env['s']}", material_type=MaterialType.RAW, uom=uom,
                     standard_cost=cost)
        db.add(m)
        await db.flush()
        ids = {}
        for ln in lots:
            lot = Lot(lot_number=f"{ln}-{env['s']}", material_id=m.id)
            db.add(lot)
            await db.flush()
            db.add(Stock(stock_type=StockType.MATERIAL, warehouse_id=env["ids"]["wh"], material_id=m.id, lot_id=lot.id, location_id=loc,
                         quantity_on_hand=Decimal(qty), quantity_reserved=Decimal(0), quantity_available=Decimal(qty)))
            ids[ln] = lot.id
        await db.commit()
        return m.id, m.code, ids


async def approve_all(adj_id):
    """Approve through every level with two different superusers (four eyes); -> final adjustment dict."""
    from uuid import UUID
    a, b = await make_user(superuser=True), await make_user(superuser=True)
    out = await decide_as(a, UUID(str(adj_id)))
    if out["status"] == "PENDING_2":
        out = await decide_as(b, UUID(str(adj_id)))
    return out
