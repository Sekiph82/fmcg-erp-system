"""Shared synthetic world for the M60.G10 dealer network DB tests (POVU products only; two dealers, retailers, portal accounts)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

TASK_DB_ENV = "M60_G10_DISPOSABLE_TEST_DATABASE"
TASK_DB_NAME_ENV = "M60_G10_DISPOSABLE_TEST_DATABASE_NAME"
RUN = os.environ.get(TASK_DB_ENV) == "1"
skip_without_db = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL")
PW = "Dealer-Pass-2026-x"


def migrate_head() -> None:
    """The template DB may predate this task's migration: bring the disposable DB to head (a no-op when already there)."""
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, (r.stderr or r.stdout)[-1500:]


STAFF_ID = uuid.uuid4()


async def ensure_staff_user(db) -> None:
    """The staff stub's id is stored as assigned_by_id (a real FK), so the row must exist."""
    from app.core.security import hash_password
    from app.models.user import User
    if await db.get(User, STAFF_ID) is None:
        db.add(User(id=STAFF_ID, email=f"g10-mgr-{uuid.uuid4().hex[:6]}@example.com", username=f"g10mgr{uuid.uuid4().hex[:6]}", full_name="POVU Sales Manager",
                    hashed_password=hash_password(uuid.uuid4().hex), is_active=True))
        await db.commit()


def staff(perms=("sales.view", "sales.edit", "sales.create")):
    return SimpleNamespace(id=STAFF_ID, username="mgr", email="mgr@example.com", full_name="Sales Manager", is_superuser=False,
                           is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, access_scopes=[],
                           permissions=[SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".")[1], is_active=True) for c in perms])])


async def build_world(db) -> SimpleNamespace:
    """Gold tier price list; dealers X (Nairobi, tier) and Y (Mombasa); retailers R1/R2 (Nairobi), R3 (Mombasa), R4 unassigned;
    products P1/P2 (POVU-ALC-1L style) with a floor on P1; portal accounts for the dealers and retailers; X holds 100 of P1."""
    from app.core.security import hash_password
    from app.models.dealer_network import DealerTier
    from app.models.distribution import Distributor
    from app.models.master import Product, ProductCategory
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.price_list import PLHeader, PLLine, PLStatus, PLType
    from app.models.sales import Customer, CustomerChannel

    await ensure_staff_user(db)
    s = uuid.uuid4().hex[:8]
    w = SimpleNamespace(s=s)
    p1 = Product(sku=f"POVU-ALC-1L-{s}", name=f"POVU AllClean 1 L {s}", category=ProductCategory.HOUSEHOLD, selling_price=Decimal("150"), standard_cost=Decimal("80"))
    p2 = Product(sku=f"POVU-DSH-500-{s}", name=f"POVU Dish Soap 500 ml {s}", category=ProductCategory.HOUSEHOLD, selling_price=Decimal("90"), standard_cost=Decimal("50"))
    db.add_all([p1, p2])
    await db.flush()
    pl = PLHeader(price_list_code=f"GOLD-{s}", price_list_name=f"Dealer Gold {s}", currency="KES", pl_type=PLType.DISTRIBUTOR,
                  valid_from=date.today() - timedelta(days=1), status=PLStatus.ACTIVE)
    db.add(pl)
    await db.flush()
    db.add_all([PLLine(header_id=pl.id, product_id=p1.id, uom=p1.uom.value, base_price=Decimal("100"), currency="KES"),
                PLLine(header_id=pl.id, product_id=p2.id, uom=p2.uom.value, base_price=Decimal("60"), currency="KES")])
    gold = DealerTier(code=f"GOLD-{s}", name="Gold", price_list_id=pl.id)
    db.add(gold)

    def cust(key, name, region, channel=CustomerChannel.RETAIL, credit=None, terms=0):
        return Customer(code=f"{key}-{s}", name=f"{name} {s}", channel=channel, currency="KES", region=region, credit_limit=credit,
                        payment_terms_days=terms)
    cx = cust("DX", "Dealer X Wholesale", "Nairobi", CustomerChannel.DISTRIBUTOR, Decimal("5000"), 30)
    cy = cust("DY", "Dealer Y Wholesale", "Mombasa", CustomerChannel.DISTRIBUTOR)
    r1, r2, r3, r4 = (cust("R1", "Duka Umoja", "Nairobi"), cust("R2", "Duka Kasarani", "Nairobi"), cust("R3", "Duka Nyali", "Mombasa"),
                      cust("R4", "Duka Kisumu", "Kisumu"))
    db.add_all([cx, cy, r1, r2, r3, r4])
    await db.flush()
    dx = Distributor(code=f"DX-{s}", name=f"Dealer X {s}", region="Nairobi", territory="Nairobi east", customer_id=cx.id, payment_terms_days=30)
    dy = Distributor(code=f"DY-{s}", name=f"Dealer Y {s}", region="Mombasa", territory="Mombasa island", customer_id=cy.id)
    db.add_all([dx, dy])
    await db.flush()
    w.__dict__.update(p1=p1.id, p2=p2.id, p1_sku=p1.sku, gold=gold.id, pl=pl.id, dx=dx.id, dy=dy.id, cx=cx.id, cy=cy.id,
                      r1=r1.id, r2=r2.id, r3=r3.id, r4=r4.id)
    accounts = {}
    for key, cid, did, kind in (("dx", cx.id, dx.id, PortalAccountType.DISTRIBUTOR), ("dy", cy.id, dy.id, PortalAccountType.DISTRIBUTOR),
                                ("r1", r1.id, None, PortalAccountType.RETAILER), ("r2", r2.id, None, PortalAccountType.RETAILER),
                                ("r3", r3.id, None, PortalAccountType.RETAILER), ("r4", r4.id, None, PortalAccountType.RETAILER)):
        acc = PortalAccount(account_code=f"PA-{key}-{s}", account_type=kind, linked_customer_id=str(cid), linked_distributor_id=str(did) if did else None,
                            portal_status=PortalAccountStatus.ACTIVE)
        db.add(acc)
        await db.flush()
        accounts[key] = acc
        db.add(PortalUser(portal_account_id=acc.id, full_name=f"{key.upper()} Owner", email=f"{key}-{s}@example.com", password_hash=hash_password(PW),
                          role_type=PortalUserRole.OWNER, is_active=True))
    await db.flush()
    w.accounts = {k: a.id for k, a in accounts.items()}
    await db.commit()
    return w
