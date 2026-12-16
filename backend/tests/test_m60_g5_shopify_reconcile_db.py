"""M60 INT-080 Shopify cancel / edit / refund reconcile after import, on a disposable PostgreSQL (M60_DB=1), mocked Admin API.
Synthetic POVU data only. Covers cancel-after-sync, invoiced order -> exception (not rewritten, once), edited quantities, refund
topic that re-reads the order, bad signature, replay, the periodic pass and the hub job."""
from __future__ import annotations

import json
import os
from decimal import Decimal

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.core.config import settings
from m60_commerce_world import make_world, shopify_sig
from test_shopify_client import make_order

pytestmark = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the task-owned disposable PostgreSQL (M60_DB=1)")
SECRET = "synthetic-shopify-client-secret"


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest_asyncio.fixture
async def world(monkeypatch):
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        w = await make_world(db)
    monkeypatch.setattr(settings, "SHOPIFY_CUSTOMER_ID", str(w["customer"]))
    monkeypatch.setattr(settings, "SHOPIFY_WAREHOUSE_ID", str(w["warehouse"]))
    monkeypatch.setattr(settings, "SHOPIFY_SHOP_DOMAIN", "synthetic-store.myshopify.com")
    monkeypatch.setattr(settings, "SHOPIFY_ACCESS_TOKEN", "shpat_synthetic")
    monkeypatch.setattr(settings, "SHOPIFY_WEBHOOK_SECRET", SECRET)
    w["api"] = {"orders": []}
    return w


def _order(w, n, qty=2, **kw):
    base = int(w["s"], 16) % 1000000 * 10 + n
    return make_order(base, line_items=[{"id": base, "sku": w["sku"], "quantity": qty, "price": "150.00", "total_discount": "0.00",
                                         "tax_lines": [{"rate": 0.16}]}], **kw)


def _client(w):
    from app.services import shopify_service as shop

    def handler(request: httpx.Request):
        if request.url.path.endswith("/orders.json"):
            return httpx.Response(200, json={"orders": w["api"]["orders"]})
        for o in w["api"]["orders"]:
            if request.url.path.endswith(f"/orders/{o['id']}.json"):
                return httpx.Response(200, json={"order": o})
        return httpx.Response(404)
    return shop.ShopifyClient("synthetic-store.myshopify.com", "t", "2024-10", httpx.MockTransport(handler))


async def _import(db, w, orders):
    from app.services import shopify_service as shop
    w["api"]["orders"] = orders
    client = _client(w)
    try:
        res = await shop.import_orders(db, client, None, w["user"])
        await db.commit()
        return res
    finally:
        await client.aclose()


async def _hook(topic, payload, secret=SECRET):
    from app.main import app
    body = json.dumps(payload).encode()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pub.test") as c:
        return await c.post("/api/v1/public/ecommerce/shopify/webhook", content=body, headers={
            "X-Shopify-Hmac-Sha256": shopify_sig(body, secret), "X-Shopify-Topic": topic,
            "X-Shopify-Shop-Domain": "synthetic-store.myshopify.com", "Content-Type": "application/json"})


async def _so(db, order):
    from app.models.sales import SalesOrder
    return (await db.execute(select(SalesOrder).where(SalesOrder.order_no == f"SHOP-{order['name'].lstrip('#')}"))).scalar_one()


async def _activities(db, so):
    from app.models.chatter import Activity
    return (await db.execute(select(func.count()).select_from(Activity).where(Activity.reference_id == str(so.id)))).scalar_one()


@pytest.mark.asyncio
async def test_cancel_after_sync_cancels_the_open_erp_order_once(world):
    from app.db.session import AsyncSessionLocal
    from app.models.sales import SOStatus
    order = _order(world, 1, financial_status="pending")
    async with AsyncSessionLocal() as db:
        assert (await _import(db, world, [order])).imported == 1
        assert (await _so(db, order)).status == SOStatus.DRAFT
    bad = await _hook("orders/cancelled", {**order, "cancelled_at": "2026-11-11T08:00:00Z"}, secret="wrong")
    assert bad.status_code == 401
    cancelled = {**order, "cancelled_at": "2026-11-11T08:00:00Z"}
    r = await _hook("orders/cancelled", cancelled)
    assert r.status_code == 200 and r.json()["cancelled"] == 1
    async with AsyncSessionLocal() as db:
        assert (await _so(db, order)).status == SOStatus.CANCELLED
    again = await _hook("orders/cancelled", cancelled)    # replay is harmless
    assert again.status_code == 200 and again.json()["cancelled"] == 0


@pytest.mark.asyncio
async def test_invoiced_order_is_not_rewritten_it_raises_one_exception(world):
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import EcommerceOrderMapping
    from app.models.sales import Invoice, SOStatus
    order = _order(world, 2, financial_status="paid")        # paid marketplace orders are invoiced at import
    async with AsyncSessionLocal() as db:
        assert (await _import(db, world, [order])).imported == 1
        so = await _so(db, order)
        assert (await db.execute(select(func.count()).select_from(Invoice).where(Invoice.so_id == so.id))).scalar_one() == 1
        before = await _activities(db, so)
    cancelled = {**order, "cancelled_at": "2026-11-11T08:00:00Z"}
    for _ in range(2):                                        # the second delivery must not duplicate the exception
        assert (await _hook("orders/cancelled", cancelled)).status_code == 200
    async with AsyncSessionLocal() as db:
        so = await _so(db, order)
        assert so.status != SOStatus.CANCELLED
        assert await _activities(db, so) == before + 1
        m = (await db.execute(select(EcommerceOrderMapping).where(EcommerceOrderMapping.external_order_id == str(order["id"])))).scalar_one()
        assert m.error_message.startswith("RECONCILE[") and "credit note" in m.error_message


@pytest.mark.asyncio
async def test_edited_order_and_refund_topic(world):
    from app.db.session import AsyncSessionLocal
    from app.models.sales import SOStatus
    edited, refunded = _order(world, 3, financial_status="pending"), _order(world, 4, financial_status="pending")
    async with AsyncSessionLocal() as db:
        assert (await _import(db, world, [edited, refunded])).imported == 2
        before = await _activities(db, await _so(db, edited))
    changed = {**edited, "line_items": [{**edited["line_items"][0], "quantity": 2, "current_quantity": 1}]}
    for expected in (1, 0):                                   # flagged once; the replay is ALREADY_HANDLED
        assert (await _hook("orders/updated", changed)).json()["exceptions"] == expected
    refunded_now = {**refunded, "financial_status": "refunded", "line_items": [{**refunded["line_items"][0], "current_quantity": 0}]}
    world["api"]["orders"] = [refunded_now]
    from app.services import shopify_service as shop
    import pytest as _p
    mp = _p.MonkeyPatch()
    mp.setattr(shop.ShopifyClient, "from_settings", classmethod(lambda cls, transport=None: _client(world)))
    try:
        r = await _hook("refunds/create", {"id": 1, "order_id": refunded["id"]})
    finally:
        mp.undo()
    assert r.status_code == 200 and r.json()["cancelled"] == 1
    async with AsyncSessionLocal() as db:
        assert await _activities(db, await _so(db, edited)) == before + 1       # exactly one exception, replay did not repeat it
        assert (await _so(db, edited)).status == SOStatus.DRAFT                  # edit is flagged, not rewritten
        assert (await _so(db, refunded)).status == SOStatus.CANCELLED


@pytest.mark.asyncio
async def test_periodic_pass_and_hub_job_catch_a_missed_webhook(world, monkeypatch):
    from datetime import datetime, timezone
    from app.db.session import AsyncSessionLocal
    from app.models.sales import SOStatus
    from app.services import ecommerce_jobs
    order = _order(world, 5, financial_status="pending")
    async with AsyncSessionLocal() as db:
        await _import(db, world, [order])
    world["api"]["orders"] = [{**order, "cancelled_at": "2026-11-11T08:00:00Z"}]
    from app.services import shopify_service as shop
    monkeypatch.setattr(shop.ShopifyClient, "from_settings", classmethod(lambda cls, transport=None: _client(world)))
    async with AsyncSessionLocal() as db:
        out = await ecommerce_jobs.tick(db, datetime.now(timezone.utc))
        assert out["SHOPIFY"]["cancelled"] == 1 and out["SHOPIFY"]["failed"] == 0
        assert (await _so(db, order)).status == SOStatus.CANCELLED
