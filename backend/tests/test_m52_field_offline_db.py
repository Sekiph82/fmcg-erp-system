"""Field app offline queue (owner 2026-12-13), through the real app on a disposable PostgreSQL (M52_DB=1):

* a queued visit / order / collection carries captured_at: the record is dated by when the rep did it, not when the phone
  got network; a future time (beyond clock skew), a naive time or one older than 7 days is refused;
* an order names its still-queued visit by the visit's client_ref (visit_ref) and is linked to it;
* a resend of the same client_ref is a duplicate, not a second record;
* the collection's receipt code is the phone's rule applied to client_ref, and the customer sees that code, the amount and
  the status under their own portal account (only their own payments; a cancelled one stays visible).
Synthetic POVU data only.
"""
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable PostgreSQL")
F = "/api/v1/field"


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _as(user):
    return SimpleNamespace(id=user.id, username=user.username, email=user.email, full_name=user.full_name, is_superuser=False,
                           is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=[],
                                                                                    access_scopes=[])])


def test_receipt_code_rule():
    from app.api.v1.endpoints.field_app import receipt_code
    assert receipt_code("3f2a9c1e-77b0-4d2e-9a1b-0c5d6e7f8a9b") == "R-3F2A9-C1E77"
    assert receipt_code(None) is None


async def test_offline_queue_dates_links_and_receipts():
    from sqlalchemy import select
    from app.api.v1.endpoints.field_app import receipt_code
    from app.core.deps import get_current_user
    from app.core.external_auth import get_portal_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.field_ops import CashCollection
    from app.models.field_sales import RouteStop, SalesRep, SalesRoute, VisitLog
    from app.models.master import Product, ProductCategory
    from app.models.sales import Customer, CustomerChannel, Invoice, InvoiceStatus, SalesOrder, SOStatus
    from app.models.user import User

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        u = User(email=f"rep-{s}@example.com", username=f"m52rep{s}", full_name="Amina Wanjiku", hashed_password="x")
        db.add(u)
        await db.flush()
        rep = SalesRep(code=f"RO-{s}", name="Amina Wanjiku", user_id=u.id)
        db.add(rep)
        await db.flush()
        route = SalesRoute(code=f"R-O-{s}", name="Kibera route", assigned_rep_id=rep.id)
        db.add(route)
        await db.flush()
        shop = Customer(code=f"DUKA-{s}", name=f"Duka Safi {s}", channel=CustomerChannel.RETAIL, currency="KES", phone="0712345678")
        other = Customer(code=f"KIOSK-{s}", name=f"Mama Njeri Kiosk {s}", channel=CustomerChannel.RETAIL, currency="KES")
        db.add_all([shop, other])
        await db.flush()
        db.add(RouteStop(route_id=route.id, customer_id=shop.id, stop_sequence=1))
        soap = Product(sku=f"POVU-BAR-{s}", name=f"POVU Bar Soap 200g {s}", category=ProductCategory.HOUSEHOLD,
                       selling_price=Decimal("60"))
        db.add(soap)
        so = SalesOrder(order_no=f"SO-{s}", customer_id=shop.id, order_date=date.today(), requested_delivery_date=date.today(),
                        currency="KES", status=SOStatus.CONFIRMED)
        db.add(so)
        await db.flush()
        inv = Invoice(invoice_no=f"INV-{s}", so_id=so.id, customer_id=shop.id, invoice_date=date.today(),
                      due_date=date.today() + timedelta(days=7), status=InvoiceStatus.ISSUED, currency="KES",
                      total_amount=Decimal("1000"), subtotal=Decimal("1000"))
        db.add(inv)
        await db.commit()
        ids = SimpleNamespace(user=u, shop=shop.id, other=other.id, soap=soap.id, inv=inv.id)

    now = datetime.now(timezone.utc)
    two_days = now - timedelta(days=2)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    app.dependency_overrides[get_current_user] = lambda: _as(ids.user)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            vref = f"visit-{uuid.uuid4()}"
            visit = {"client_ref": vref, "customer_id": str(ids.shop), "outcome": "NO_ORDER", "captured_at": two_days.isoformat()}
            # refused: future beyond skew, naive time, older than 7 days
            bad = [{**visit, "client_ref": f"vbad-{uuid.uuid4()}", "captured_at": (now + timedelta(hours=1)).isoformat()},
                   {**visit, "client_ref": f"vbad-{uuid.uuid4()}", "captured_at": two_days.replace(tzinfo=None).isoformat()},
                   {**visit, "client_ref": f"vbad-{uuid.uuid4()}", "captured_at": (now - timedelta(days=8)).isoformat()}]
            for b in bad:
                assert (await c.post(f"{F}/visits", json=b)).status_code == 422
            first = (await c.post(f"{F}/visits", json=visit)).json()
            assert first["duplicate"] is False
            assert (await c.post(f"{F}/visits", json=visit)).json() == {"id": first["id"], "duplicate": True}

            oref = f"order-{uuid.uuid4()}"
            order = {"client_ref": oref, "customer_id": str(ids.shop), "requested_delivery_date": tomorrow, "payment_method": "cash",
                     "visit_ref": vref, "captured_at": two_days.isoformat(),
                     "lines": [{"product_id": str(ids.soap), "quantity": "3"}]}
            o = await c.post(f"{F}/orders", json=order)
            assert o.status_code == 201, o.text

            cref = str(uuid.uuid4())
            col = {"client_ref": cref, "customer_id": str(ids.shop), "invoice_id": str(ids.inv), "method": "CASH",
                   "amount": "400.00", "captured_at": two_days.isoformat()}
            r = await c.post(f"{F}/collections", json=col)
            assert r.status_code == 201, r.text
            body = r.json()
            assert body["receipt_code"] == receipt_code(cref) and body["receipt_code"].startswith("R-")
            again = (await c.post(f"{F}/collections", json=col)).json()
            assert again["duplicate"] is True and again["receipt_code"] == body["receipt_code"]
            # online (no captured_at) still works and is dated today
            r2 = await c.post(f"{F}/collections", json={**col, "client_ref": str(uuid.uuid4()), "amount": "100.00",
                                                        "captured_at": None})
            assert r2.status_code == 201, r2.text

        async with AsyncSessionLocal() as db:
            v = (await db.execute(select(VisitLog).where(VisitLog.client_ref == vref))).scalar_one()
            assert v.visit_date == two_days.astimezone().date() and abs((v.visited_at - two_days).total_seconds()) < 1
            so = (await db.execute(select(SalesOrder).where(SalesOrder.offline_id == f"field:{oref}"))).scalar_one()
            assert so.order_date == two_days.astimezone().date()
            assert v.order_id == so.id and v.outcome.value == "ORDERED"
            cols = {x.client_ref: x for x in (await db.execute(select(CashCollection).where(CashCollection.customer_id == ids.shop))).scalars()}
            assert cols[cref].collection_date == two_days.astimezone().date()
            assert len(cols) == 2
            cols[cref].status = "CONFIRMED"
            await db.commit()

        # the customer's own portal account shows the payments with the receipt codes; another customer sees none
        app.dependency_overrides[get_portal_user] = lambda: SimpleNamespace(full_name="Duka Safi owner",
                                                                            account=SimpleNamespace(linked_customer_id=str(ids.shop)))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            rows = (await c.get("/api/v1/portal-self/field-receipts")).json()
            by_code = {x["receipt_code"]: x for x in rows}
            assert by_code[receipt_code(cref)]["amount"] == 400.0 and by_code[receipt_code(cref)]["status"] == "CONFIRMED"
            assert by_code[receipt_code(cref)]["invoice_no"] == f"INV-{s}"
            assert len(rows) == 2 and {x["status"] for x in rows} == {"CONFIRMED", "RECEIVED"}
            app.dependency_overrides[get_portal_user] = lambda: SimpleNamespace(
                full_name="Kiosk owner", account=SimpleNamespace(linked_customer_id=str(ids.other)))
            assert (await c.get("/api/v1/portal-self/field-receipts")).json() == []
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_portal_user, None)
