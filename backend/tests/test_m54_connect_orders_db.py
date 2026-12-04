"""M54.S01.T002 self-service ordering (+ order detail/tracking and invoice pay link) from POVU CONNECT on a disposable PostgreSQL: the partner portal ordering routes accept the
person's Matrix session (the homeserver says whose token it is) only for @p-<portal user> accounts and only on the ordering routes;
the catalogue/quote/order are the ERP's own (server prices, quote saves nothing), a retried submit gives the same order, the order
says it came from POVU CONNECT, and another account's order is not visible."""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
API = "/api/v1/portal-self"


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_connect_partner_orders(monkeypatch):
    from sqlalchemy import func, select
    from app.api.v1.endpoints import connect_push_public as cp
    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.master import Product, ProductCategory, UnitOfMeasure
    from app.models.portal import (PortalAccount, PortalAccountStatus, PortalAccountType, PortalActivityLog, PortalActivityType,
                                   PortalUser, PortalUserRole)
    from app.models.sales import Customer, CustomerChannel, Invoice, InvoiceStatus, SalesOrder, SOStatus

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        duka = Customer(code=f"DUKA-{s}", name=f"Duka Bora {s}", channel=CustomerChannel.RETAIL, currency="KES")
        other = Customer(code=f"MAMA-{s}", name=f"Mama Mboga {s}", channel=CustomerChannel.RETAIL, currency="KES")
        safi = Product(sku=f"POVU-SAFI-500-{s}", name=f"POVU Safi dish liquid 500 ml {s}", category=ProductCategory.HOUSEHOLD,
                       uom=UnitOfMeasure.PCS, selling_price=Decimal("150"), standard_cost=Decimal("90"))
        db.add_all([duka, other, safi])
        await db.flush()
        users = {}
        for key, cust, role in (("buyer", duka, PortalUserRole.BUYER), ("viewer", duka, PortalUserRole.FINANCE), ("other", other, PortalUserRole.BUYER)):
            acc = PortalAccount(account_code=f"PA-{key}-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(cust.id),
                                portal_status=PortalAccountStatus.ACTIVE, can_view_prices=True)
            db.add(acc)
            await db.flush()
            u = PortalUser(portal_account_id=acc.id, full_name=f"Amina {key}", email=f"{key}-{s}@example.com",
                           password_hash=hash_password("unused-" + s), role_type=role, is_active=True)
            db.add(u)
            await db.flush()
            users[key] = u.id
        await db.commit()
        safi_id, duka_id = safi.id, duka.id

    # M54.S01.T003 order draft in the assistant chat: the ERP's price for this account, nothing saved, the link opens the cart in Orders
    import re
    from types import SimpleNamespace
    from app.core.config import settings
    from app.services import service_agent as sa
    monkeypatch.setattr(settings, "CONNECT_PUBLIC_URL", "https://connect.povu-demo.example.com")
    async with AsyncSessionLocal() as db:
        acc_id = (await db.get(PortalUser, users["buyer"])).portal_account_id
        n_orders = lambda: db.execute(select(func.count()).select_from(SalesOrder).where(SalesOrder.customer_id == duka_id))  # noqa: E731
        before = (await n_orders()).scalar_one()
        r = await sa.respond(db, SimpleNamespace(portal_account_id=acc_id, id=None),
                             f"Nataka oda: 12 x POVU-SAFI-500-{s} na 3 POVU-NOPE-{s}", re.compile("person"))
        assert r.kind == "draft" and r.text.startswith("Rasimu ya oda, bado hakuna kilichoagizwa"), r.text
        assert f"POVU Safi dish liquid 500 ml {s} (POVU-SAFI-500-{s}) x 12: KES 1,800.00" in r.text and "Jumla KES 1,800.00" in r.text
        assert f"https://connect.povu-demo.example.com/?cart=POVU-SAFI-500-{s}:12" in r.text and f"POVU-NOPE-{s.upper()}" in r.text
        assert (await n_orders()).scalar_one() == before   # a draft is not an order
        r = await sa.respond(db, SimpleNamespace(portal_account_id=None, id=None), f"order 2 POVU-SAFI-500-{s}", re.compile("person"))
        assert r.kind == "refused"
        await db.rollback()

    tokens = {f"tok-{k}": f"@p-{v.hex}:connect.povu-demo.test" for k, v in users.items()}
    tokens["tok-staff"] = "@amina.wanjiru:connect.povu-demo.test"

    async def who(authorization):
        mx = tokens.get((authorization or "").removeprefix("Bearer "))
        if mx is None:
            raise HTTPException(401, "Sign in to POVU CONNECT first.")
        return mx
    monkeypatch.setattr(cp, "_matrix_user", who)
    h = lambda k: {"Authorization": f"Bearer tok-{k}"}   # noqa: E731
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    order = {"client_ref": f"connect-{s}", "requested_delivery_date": tomorrow, "lines": [{"product_id": str(safi_id), "quantity": "40"}]}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        # who may use the Matrix session: partner accounts, ordering routes only
        assert (await c.get(f"{API}/catalog", headers=h("nobody"))).status_code == 401
        assert (await c.get(f"{API}/catalog", headers=h("staff"))).status_code == 401
        assert (await c.get(f"{API}/invoices", headers=h("buyer"))).status_code == 401   # not an ordering route
        assert (await c.post(f"{API}/password", json={"current_password": "x", "new_password": "y" * 12}, headers=h("buyer"))).status_code == 401

        cat = (await c.get(f"{API}/catalog", params={"search": f"SAFI-500-{s}"}, headers=h("buyer"))).json()
        assert [(i["sku"], i["unit_price"]) for i in cat["items"]] == [(f"POVU-SAFI-500-{s}", 150.0)] and cat["currency"] == "KES"
        assert (await c.get(f"{API}/payment-options", headers=h("buyer"))).json()["allowed"] == ["credit", "mpesa", "cash"]

        q = await c.post(f"{API}/orders/quote", json=order, headers=h("buyer"))
        assert q.status_code == 200 and q.json()["total"] == 6000.0 and q.json()["lines"][0]["line_total"] == 6000.0
        assert (await c.post(f"{API}/orders/quote", json=order, headers=h("viewer"))).status_code == 403   # finance role cannot order
        async with AsyncSessionLocal() as db:
            assert (await db.execute(select(func.count()).select_from(SalesOrder).where(SalesOrder.customer_id == duka_id))).scalar_one() == 0

        r1 = await c.post(f"{API}/orders", json=order, headers=h("buyer"))
        r2 = await c.post(f"{API}/orders", json=order, headers=h("buyer"))   # double tap / retry
        assert r1.status_code == 201 and r1.json()["status"] == "DRAFT" and r1.json()["duplicate"] is False
        assert r2.json()["id"] == r1.json()["id"] and r2.json()["duplicate"] is True
        oid = r1.json()["id"]
        mine = (await c.get(f"{API}/orders", headers=h("buyer"))).json()
        assert [o["order_no"] for o in mine] == [r1.json()["order_no"]]
        det = (await c.get(f"{API}/orders/{oid}", headers=h("buyer"))).json()
        assert det["order_no"] == r1.json()["order_no"] and det["tracking"]["stage"] == "received" and det["tracking"]["eta_date"] == tomorrow
        assert [(l["sku"], l["ordered_quantity"]) for l in det["lines"]] == [(f"POVU-SAFI-500-{s}", 40.0)]
        async with AsyncSessionLocal() as db:   # POVU invoices the order: the shop pays from the app with a fresh payment link
            inv = Invoice(invoice_no=f"INV-{s}", so_id=uuid.UUID(oid), customer_id=duka_id, invoice_date=date.today(),
                          due_date=date.today() + timedelta(days=30), status=InvoiceStatus.ISSUED, currency="KES",
                          subtotal=Decimal("6000"), tax_amount=Decimal("960"), total_amount=Decimal("6960"))
            db.add(inv)
            await db.commit()
            inv_id = inv.id
        assert [i["invoice_no"] for i in (await c.get(f"{API}/orders/{oid}", headers=h("buyer"))).json()["invoices"]] == [f"INV-{s}"]
        pay = await c.post(f"{API}/invoices/{inv_id}/pay-link", headers=h("buyer"))
        assert pay.status_code == 200 and "/pay/" in pay.json()["url"], pay.text
        assert (await c.post(f"{API}/invoices/{inv_id}/pay-link", headers=h("other"))).status_code == 404   # not their invoice
        assert (await c.get(f"{API}/orders/{oid}", headers=h("other"))).status_code == 404   # another shop's order
        assert (await c.get(f"{API}/orders", headers=h("other"))).json() == []

        # stale price: the price changed after the review step; the order takes the ERP's price at submit, never the reviewed one
        async with AsyncSessionLocal() as db:
            (await db.get(Product, safi_id)).selling_price = Decimal("160")
            await db.commit()
        stale = {**order, "client_ref": f"stale-{s}", "lines": [{"product_id": str(safi_id), "quantity": "10"}]}
        r3 = (await c.post(f"{API}/orders", json=stale, headers=h("buyer"))).json()
        assert (await c.get(f"{API}/orders/{r3['id']}", headers=h("buyer"))).json()["total"] == 1600.0
        # withdraw: only the account's ordering people, only while staff have not confirmed it; a retry is harmless
        assert (await c.post(f"{API}/orders/{r3['id']}/cancel", headers=h("other"))).status_code == 404
        assert (await c.post(f"{API}/orders/{r3['id']}/cancel", headers=h("viewer"))).status_code == 403
        for _ in range(2):
            x = await c.post(f"{API}/orders/{r3['id']}/cancel", headers=h("buyer"))
            assert x.status_code == 200 and x.json()["status"] == "CANCELLED", x.text
        assert (await c.get(f"{API}/orders/{r3['id']}", headers=h("buyer"))).json()["tracking"]["stage"] == "cancelled"
        async with AsyncSessionLocal() as db:
            assert "Cancelled by Amina buyer" in (await db.get(SalesOrder, uuid.UUID(r3["id"]))).notes
            assert (await db.execute(select(PortalActivityLog.notes).where(PortalActivityLog.reference_id == r3["id"],
                                                                         PortalActivityLog.activity_type == PortalActivityType.OTHER))).scalar_one() == "order_cancelled"
            (await db.get(SalesOrder, uuid.UUID(oid))).status = SOStatus.CONFIRMED
            await db.commit()
        assert (await c.post(f"{API}/orders/{oid}/cancel", headers=h("buyer"))).status_code == 409   # confirmed: the sales team decides

    async with AsyncSessionLocal() as db:
        so = await db.get(SalesOrder, uuid.UUID(oid))
        assert so.notes.startswith("POVU CONNECT order by Amina buyer")
        # a deactivated portal user loses access even with a live Matrix session
        u = await db.get(PortalUser, users["buyer"])
        u.is_active = False
        await db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get(f"{API}/orders", headers=h("buyer"))).status_code == 401
