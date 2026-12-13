"""Products without a price must not hide the orderable ones (M52 walk, 2026-12-13), on a disposable PostgreSQL (M52_DB=1).

The portal catalogue took 50 active products by name and then dropped those without a price, and the field catalogue did the
same with 60: once enough unpriced products sorted first, the customer saw "No products found" and the rep's phone kept an
empty price list. Both now price first and then page. Synthetic POVU data only.
"""
import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_unpriced_products_do_not_empty_the_catalogues():
    from app.core.deps import get_current_user
    from app.core.external_auth import get_portal_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.field_sales import RouteStop, SalesRep, SalesRoute
    from app.models.master import Product, ProductCategory
    from app.models.sales import Customer, CustomerChannel
    from app.models.user import User

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        u = User(email=f"rep-{s}@example.com", username=f"m52cat{s}", full_name="Baraka Otieno", hashed_password="x")
        db.add(u)
        await db.flush()
        rep = SalesRep(code=f"RC-{s}", name="Baraka Otieno", user_id=u.id)
        db.add(rep)
        await db.flush()
        route = SalesRoute(code=f"R-C-{s}", name="Kisumu route", assigned_rep_id=rep.id)
        db.add(route)
        await db.flush()
        shop = Customer(code=f"DUKA-C-{s}", name=f"Duka Bora {s}", channel=CustomerChannel.RETAIL, currency="KES")
        db.add(shop)
        await db.flush()
        db.add(RouteStop(route_id=route.id, customer_id=shop.id, stop_sequence=1))
        # 70 unpriced products that sort before the one priced product
        db.add_all([Product(sku=f"POVU-NP-{s}-{i:02d}", name=f"{s} A POVU sample {i:02d}", category=ProductCategory.HOUSEHOLD)
                    for i in range(70)])
        soap = Product(sku=f"POVU-BAR-{s}", name=f"{s} Z POVU Bar Soap 200g", category=ProductCategory.HOUSEHOLD,
                       selling_price=Decimal("60"))
        db.add(soap)
        await db.commit()
        ids = SimpleNamespace(user=u, shop=shop.id, soap=str(soap.id))

    staff = SimpleNamespace(id=ids.user.id, username=ids.user.username, email=ids.user.email, full_name=ids.user.full_name,
                            is_superuser=False, is_active=True, access_scopes=[],
                            roles=[SimpleNamespace(name="r", is_active=True, permissions=[], access_scopes=[])])
    app.dependency_overrides[get_current_user] = lambda: staff
    app.dependency_overrides[get_portal_user] = lambda: SimpleNamespace(
        id=uuid.uuid4(), portal_account_id=uuid.uuid4(), full_name="Duka Bora owner",
        account=SimpleNamespace(linked_customer_id=str(ids.shop), linked_distributor_id=None, can_view_prices=True))
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            field = (await c.get("/api/v1/field/catalog", params={"customer_id": str(ids.shop), "search": s})).json()
            assert [i["product_id"] for i in field["items"]] == [ids.soap]
            portal = (await c.get("/api/v1/portal-self/catalog", params={"search": s})).json()
            assert [i["product_id"] for i in portal["items"]] == [ids.soap]
            assert portal["items"][0]["unit_price"] == 60.0 and portal["has_more"] is False
            assert (await c.get("/api/v1/portal-self/catalog", params={"search": s, "page": 2})).json()["items"] == []
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_portal_user, None)
