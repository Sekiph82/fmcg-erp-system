"""M60 ECOMMERCE_SYNC platform dispatch: the manual import / stock endpoints and the console reach Shopify, WooCommerce and Jumia
(no more "No <platform> store connector is implemented" for them); an unknown platform and an unconfigured store still answer 501
honestly. Disposable PostgreSQL (M60_DB=1), local simulators."""
from __future__ import annotations

import os
from decimal import Decimal

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from app.core import provider_http
from app.core.config import settings
from m60_commerce_world import make_world
from tests.provider_sim import jumia_app, woocommerce_app

pytestmark = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the task-owned disposable PostgreSQL (M60_DB=1)")


class _Router(httpx.AsyncBaseTransport):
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
    from app.models.user import User
    async with AsyncSessionLocal() as db:
        w = await make_world(db, stock=Decimal("12"))
        (await db.get(User, w["user"])).is_superuser = True
        await db.commit()
    j, k = jumia_app.create_jumia_app(), woocommerce_app.create_woocommerce_app()
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    for key in ("SHOPIFY_SHOP_DOMAIN", "SHOPIFY_ACCESS_TOKEN"):
        monkeypatch.setattr(settings, key, "")
    provider_http.set_test_transport(_Router({"jumia-sim.test": j, "woo-sim.test": k}))
    w.update(jumia=j, woo=k, mp=monkeypatch)
    yield w
    provider_http.set_test_transport(None)


def _configure(w, woo=False, jumia=False):
    mp = w["mp"]
    if woo:
        for k, v in {"WOOCOMMERCE_SITE_URL": woocommerce_app.BASE, "WOOCOMMERCE_CONSUMER_KEY": woocommerce_app.SIM_KEY,
                     "WOOCOMMERCE_CONSUMER_SECRET": woocommerce_app.SIM_SECRET, "WOOCOMMERCE_CUSTOMER_ID": str(w["customer"]),
                     "WOOCOMMERCE_WAREHOUSE_ID": str(w["warehouse"])}.items():
            mp.setattr(settings, k, v)
    if jumia:
        for k, v in {"JUMIA_BASE_URL": jumia_app.BASE, "JUMIA_USER_ID": jumia_app.SIM_USER, "JUMIA_API_KEY": jumia_app.SIM_KEY,
                     "JUMIA_CUSTOMER_ID": str(w["customer"]), "JUMIA_WAREHOUSE_ID": str(w["warehouse"])}.items():
            mp.setattr(settings, k, v)


@pytest.mark.asyncio
async def test_endpoints_dispatch_to_each_platform_and_refuse_unknown_or_unconfigured(world):
    from app.api.v1.endpoints import integrations as ep
    from app.db.session import AsyncSessionLocal
    from app.models.user import User
    from app.schemas.integrations import EcommerceImportRequest
    _configure(world, woo=True, jumia=True)
    order = {"id": int(world["s"], 16) % 100000 * 10 + 1, "number": "W1", "status": "completed", "currency": "KES",
             "date_created_gmt": "2026-11-10T08:00:00", "date_paid_gmt": "2026-11-10T08:01:00", "customer_id": 0, "refunds": [],
             "billing": {"first_name": "A", "last_name": "B", "email": "a@example.invalid"},
             "line_items": [{"id": 1, "name": "x", "sku": world["sku"], "quantity": 1, "total": "100.00", "total_tax": "16.00"}]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=world["woo"]), base_url=woocommerce_app.BASE) as c:
        await c.post("/_sim/orders", json=order)
        await c.post("/_sim/products", json={"id": 1, "sku": world["sku"]})
    async with AsyncSessionLocal() as db:
        user = await db.get(User, world["user"])
        r = await ep.import_ecommerce_orders(EcommerceImportRequest(platform="woocommerce"), db, user)
        assert (r.platform, r.imported, r.failed) == ("WOOCOMMERCE", 1, 0)
        s = await ep.sync_ecommerce_inventory("WOOCOMMERCE", db)
        assert (s.platform, s.products_synced, s.failed) == ("WOOCOMMERCE", 1, 0)
        assert world["woo"].state.sim["products"][1]["stock_quantity"] == 12
        s = await ep.sync_ecommerce_inventory("JUMIA", db)
        assert (s.platform, s.products_synced) == ("JUMIA", 1) and world["jumia"].state.sim["stock"][world["sku"]]["quantity"] == 12
        r = await ep.import_ecommerce_orders(EcommerceImportRequest(platform="JUMIA"), db, user)
        assert (r.platform, r.imported) == ("JUMIA", 0)                           # nothing on the Jumia side yet, but no 501
        for name, text in (("AMAZON", "No AMAZON store connector is implemented"), ("SHOPIFY", "Shopify is not configured")):
            with pytest.raises(HTTPException) as e:
                await ep.import_ecommerce_orders(EcommerceImportRequest(platform=name), db, user)
            assert e.value.status_code == 501 and text in e.value.detail["detail"]
        world["mp"].setattr(settings, "WOOCOMMERCE_SITE_URL", "")
        with pytest.raises(HTTPException) as e:
            await ep.sync_ecommerce_inventory("WOOCOMMERCE", db)
        assert e.value.status_code == 501 and "WooCommerce is not configured" in e.value.detail["detail"]


@pytest.mark.asyncio
async def test_console_reports_connected_when_any_store_is_configured_and_syncs(world):
    from app.db.session import AsyncSessionLocal
    from app.models.user import User
    from app.services import integration_console_service as console
    async with AsyncSessionLocal() as db:
        row = next(r for r in (await console.overview(db))["connectors"] if r["provider"] == "ECOMMERCE_SYNC")
        assert row["health"] == "NOT_CONNECTED"
        with pytest.raises(console.SyncRefused):
            await console.run_sync(db, "ECOMMERCE_SYNC", await db.get(User, world["user"]))
    _configure(world, jumia=True)
    async with AsyncSessionLocal() as db:
        row = next(r for r in (await console.overview(db))["connectors"] if r["provider"] == "ECOMMERCE_SYNC")
        assert row["health"] != "NOT_CONNECTED"
        out = await console.run_sync(db, "ECOMMERCE_SYNC", await db.get(User, world["user"]))
        assert out["status"] == "SUCCESS"
