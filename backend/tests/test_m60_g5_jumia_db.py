"""M60 Jumia Seller Center end to end on a disposable PostgreSQL (M60_DB=1) against the local simulator, plus the multi-store case:
WooCommerce and Jumia both active, one console sync imports both. Synthetic POVU data only."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.core import provider_http
from app.core.config import settings
from m60_commerce_world import make_world
from tests.provider_sim import jumia_app, woocommerce_app

pytestmark = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the task-owned disposable PostgreSQL (M60_DB=1)")


class _Router(httpx.AsyncBaseTransport):
    """One in-process wire for two simulators, chosen by host."""
    def __init__(self, apps):
        self.t = {h: httpx.ASGITransport(app=a) for h, a in apps.items()}

    async def handle_async_request(self, request):
        return await self.t[request.url.host].handle_async_request(request)


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest_asyncio.fixture
async def world(monkeypatch):
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        w = await make_world(db, stock=Decimal("30"))
    j, k = jumia_app.create_jumia_app(), woocommerce_app.create_woocommerce_app()
    for key, v in {"PROVIDER_EGRESS": "local", "JUMIA_BASE_URL": jumia_app.BASE, "JUMIA_USER_ID": jumia_app.SIM_USER,
                   "JUMIA_API_KEY": jumia_app.SIM_KEY, "JUMIA_CUSTOMER_ID": str(w["customer"]), "JUMIA_WAREHOUSE_ID": str(w["warehouse"]),
                   "WOOCOMMERCE_SITE_URL": woocommerce_app.BASE, "WOOCOMMERCE_CONSUMER_KEY": woocommerce_app.SIM_KEY,
                   "WOOCOMMERCE_CONSUMER_SECRET": woocommerce_app.SIM_SECRET, "WOOCOMMERCE_CUSTOMER_ID": str(w["customer"]),
                   "WOOCOMMERCE_WAREHOUSE_ID": str(w["warehouse"])}.items():
        monkeypatch.setattr(settings, key, v)
    provider_http.set_test_transport(_Router({"jumia-sim.test": j, "woo-sim.test": k}))
    w.update(jumia=j, woo=k)
    yield w
    provider_http.set_test_transport(None)


def _item(w, oid, n, status="pending", sku=None):
    return {"OrderItemId": oid * 100 + n, "Sku": sku or w["sku"], "Name": "POVU Alcohol 1L", "PaidPrice": "116.00", "TaxAmount": "16.00",
            "Currency": "KES", "Status": status}


async def _seed(w, n, items, payment="Prepaid"):
    oid = int(w["s"], 16) % 100000 * 10 + n
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=w["jumia"]), base_url=jumia_app.BASE) as c:
        await c.post("/_sim/orders", json={"order": {"OrderId": oid, "OrderNumber": f"J{oid}", "CreatedAt": "2026-11-10 08:00:00",
                                                     "UpdatedAt": "2026-11-10 08:00:00", "PaymentMethod": payment,
                                                     "CustomerFirstName": "Amani", "CustomerLastName": "Test"},
                                           "items": [_item(w, oid, i + 1, **it) for i, it in enumerate(items)]})
    return oid


async def _so(db, oid):
    from app.models.sales import SalesOrder
    return (await db.execute(select(SalesOrder).where(SalesOrder.order_no == f"JUM-J{oid}"))).scalar_one()


@pytest.mark.asyncio
async def test_import_stock_status_and_reconcile(world):
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import EcommerceOrderMapping, SyncStatus
    from app.models.sales import Invoice, SOLine, SOStatus
    from app.services import jumia_service as jum
    cod = await _seed(world, 1, [{}, {}], payment="PayOnDelivery")
    prepaid = await _seed(world, 2, [{}])
    unknown = await _seed(world, 3, [{"sku": "POVU-NOT-IN-ERP"}])
    dead = await _seed(world, 4, [{"status": "canceled"}])
    cl = jum.JumiaClient.from_settings()
    async with AsyncSessionLocal() as db:
        r = await jum.import_orders(db, cl, None, world["user"])
        await db.commit()
        assert (r.imported, r.failed, r.skipped) == (2, 1, 1), r.errors
        so = await _so(db, cod)
        line = (await db.execute(select(SOLine).where(SOLine.so_id == so.id))).scalar_one()
        assert (line.ordered_quantity, line.unit_price, line.tax_rate) == (Decimal("2"), Decimal("100.0000"), Decimal("0.1600"))
        assert so.status == SOStatus.DRAFT
        assert (await db.execute(select(Invoice).where(Invoice.so_id == so.id))).first() is None            # cash on delivery: not paid yet
        assert (await db.execute(select(Invoice).where(Invoice.so_id == (await _so(db, prepaid)).id))).first() is not None
        bad = (await db.execute(select(EcommerceOrderMapping).where(EcommerceOrderMapping.external_order_id == str(unknown)))).scalar_one()
        assert bad.sync_status == SyncStatus.FAILED
        assert (await jum.import_orders(db, cl, None, world["user"])).imported == 0                          # idempotent
        await db.commit()

        # stock push by SellerSku, stock = ERP available
        res = await jum.sync_inventory(db, cl)
        await db.commit()
        assert res.synced >= 1 and res.failed == 0
        assert world["jumia"].state.sim["stock"][world["sku"]]["quantity"] == 30

        # ERP -> Jumia status update
        assert await jum.mark_ready_to_ship(db, cl, str(cod), "TRK-9", "POVU Courier") == 2

        # Jumia cancels the COD order's items after import: the periodic pass cancels the open ERP order
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=world["jumia"]), base_url=jumia_app.BASE) as c:
            await c.post("/_sim/cancel", json={"OrderId": cod})
            await c.post("/_sim/cancel", json={"OrderId": prepaid})
        out = await jum.reconcile_recent(db, cl, datetime(2026, 1, 1, tzinfo=timezone.utc))
        assert (out.cancelled, out.exceptions, out.failed) == (1, 1, 0)       # COD cancelled; prepaid is invoiced -> exception, not rewritten
        assert (await _so(db, cod)).status == SOStatus.CANCELLED
        assert (await _so(db, prepaid)).status != SOStatus.CANCELLED
    await cl.aclose()


@pytest.mark.asyncio
async def test_two_stores_active_one_console_sync_imports_both(world):
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import EcommerceOrderMapping
    from app.services import ecommerce_platforms as platforms, integration_console_service as console
    from app.models.user import User
    assert {p.code for p in platforms.configured_platforms()} == {"JUMIA", "WOOCOMMERCE"}
    j = await _seed(world, 5, [{}])
    woo_order = {"id": int(world["s"], 16) % 100000 * 10 + 6, "number": "W6", "status": "processing", "currency": "KES",
                 "date_created_gmt": "2026-11-10T08:00:00", "date_paid_gmt": "2026-11-10T08:01:00", "customer_id": 0,
                 "billing": {"first_name": "A", "last_name": "B", "email": "a@example.invalid"}, "refunds": [],
                 "line_items": [{"id": 1, "name": "x", "sku": world["sku"], "quantity": 1, "total": "100.00", "total_tax": "16.00"}]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=world["woo"]), base_url=woocommerce_app.BASE) as c:
        await c.post("/_sim/orders", json=woo_order)
    async with AsyncSessionLocal() as db:
        user = await db.get(User, world["user"])
        out = await console.run_sync(db, "ECOMMERCE_SYNC", user)
        assert out["status"] == "SUCCESS" and out["result"]["imported"] == 2, out
        plats = {m for m in (await db.execute(select(EcommerceOrderMapping.source_platform).where(
            EcommerceOrderMapping.external_order_id.in_([str(j), str(woo_order["id"])])))).scalars()}
        assert plats == {"JUMIA", "WOOCOMMERCE"}
