"""M60 WooCommerce end to end on a disposable PostgreSQL (M60_DB=1) against the local simulator: idempotent import, SKU matching,
registered buyer -> native customer, pending orders not imported, stock push, signed webhook cancel-after-sync, invoiced order ->
exception, periodic reconcile, manual console/endpoint dispatch. Synthetic POVU data only."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from decimal import Decimal

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.core import provider_http
from app.core.config import settings
from m60_commerce_world import make_world
from tests.provider_sim.woocommerce_app import BASE, SIM_KEY, SIM_SECRET, create_woocommerce_app

pytestmark = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the task-owned disposable PostgreSQL (M60_DB=1)")
WH_SECRET = "synthetic-woo-webhook-secret"


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest_asyncio.fixture
async def world(monkeypatch):
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        w = await make_world(db, stock=Decimal("42"))
    app = create_woocommerce_app()
    for k, v in {"PROVIDER_EGRESS": "local", "WOOCOMMERCE_SITE_URL": BASE, "WOOCOMMERCE_CONSUMER_KEY": SIM_KEY,
                 "WOOCOMMERCE_CONSUMER_SECRET": SIM_SECRET, "WOOCOMMERCE_WEBHOOK_SECRET": WH_SECRET,
                 "WOOCOMMERCE_CUSTOMER_ID": str(w["customer"]), "WOOCOMMERCE_WAREHOUSE_ID": str(w["warehouse"])}.items():
        monkeypatch.setattr(settings, k, v)
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    w["sim"] = app
    yield w
    provider_http.set_test_transport(None)


def _order(w, n, status="processing", qty=2, sku=None, **kw):
    oid = int(w["s"], 16) % 100000 * 10 + n
    return {"id": oid, "number": str(oid), "status": status, "currency": "KES", "date_created_gmt": "2026-11-10T08:00:00",
            "date_paid_gmt": "2026-11-10T08:01:00" if status in ("processing", "completed") else None, "customer_id": 0,
            "billing": {"first_name": "Amani", "last_name": "Test", "email": "amani@example.invalid", "city": "Nairobi"},
            "line_items": [{"id": oid * 10, "name": "POVU Alcohol 1L", "sku": sku or w["sku"], "quantity": qty, "total": "300.00", "total_tax": "48.00"}],
            "refunds": [], **kw}


async def _put(w, *orders):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=w["sim"]), base_url=BASE) as c:
        for o in orders:
            await c.post("/_sim/orders", json=o)


async def _import(db, w):
    from app.services import woocommerce_service as woo
    c = woo.WooClient.from_settings()
    try:
        r = await woo.import_orders(db, c, None, w["user"])
        await db.commit()
        return r
    finally:
        await c.aclose()


async def _so(db, o):
    from app.models.sales import SalesOrder
    return (await db.execute(select(SalesOrder).where(SalesOrder.order_no == f"WOO-{o['number']}"))).scalar_one()


async def _hook(topic, payload, secret=WH_SECRET):
    from app.main import app
    body = json.dumps(payload).encode()
    sig = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pub.test") as c:
        return await c.post("/api/v1/public/ecommerce/woocommerce/webhook", content=body,
                            headers={"X-WC-Webhook-Signature": sig, "X-WC-Webhook-Topic": topic, "Content-Type": "application/json"})


@pytest.mark.asyncio
async def test_import_is_idempotent_matches_skus_and_skips_unpaid(world):
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import CrmCustomerMapping, EcommerceOrderMapping, SyncStatus
    from app.models.sales import Customer, CustomerChannel, OrderSource, SOLine, SOStatus
    good = _order(world, 1, customer_id=77)
    unknown = _order(world, 2, sku="POVU-NOT-IN-ERP")
    pending, cancelled = _order(world, 3, "pending"), _order(world, 4, "cancelled")
    await _put(world, good, unknown, pending, cancelled)
    async with AsyncSessionLocal() as db:
        r = await _import(db, world)
        assert (r.imported, r.failed, r.skipped) == (1, 1, 2), r.errors
        so = await _so(db, good)
        assert so.status == SOStatus.DRAFT and so.source == OrderSource.ECOMMERCE and so.warehouse_id == world["warehouse"]
        line = (await db.execute(select(SOLine).where(SOLine.so_id == so.id))).scalar_one()
        assert (line.ordered_quantity, line.unit_price, line.tax_rate) == (Decimal("2"), Decimal("150.0000"), Decimal("0.1600"))
        link = (await db.execute(select(CrmCustomerMapping).where(CrmCustomerMapping.crm_provider == "WOOCOMMERCE",
                                                                  CrmCustomerMapping.external_crm_id == "77"))).scalar_one()
        buyer = await db.get(Customer, link.customer_id)
        assert buyer.channel == CustomerChannel.ONLINE and so.customer_id == buyer.id != world["customer"]
        failed = (await db.execute(select(EcommerceOrderMapping).where(EcommerceOrderMapping.external_order_id == str(unknown["id"])))).scalar_one()
        assert failed.sync_status == SyncStatus.FAILED and "POVU-NOT-IN-ERP" in failed.error_message
        again = await _import(db, world)                       # second run: the good one is skipped, the FAILED one retried (still failing)
        assert (again.imported, again.failed) == (0, 1)
        assert (await db.execute(select(func.count()).select_from(EcommerceOrderMapping).where(
            EcommerceOrderMapping.source_platform == "WOOCOMMERCE", EcommerceOrderMapping.external_order_id == str(good["id"])))).scalar_one() == 1
        # the pending order moves on to processing: now it is imported
        await _put(world, {**pending, "status": "processing", "date_paid_gmt": "2026-11-10T09:00:00"})
        assert (await _import(db, world)).imported == 1


@pytest.mark.asyncio
async def test_stock_push_uses_erp_available_quantity(world):
    from app.db.session import AsyncSessionLocal
    from app.services import woocommerce_service as woo
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=world["sim"]), base_url=BASE) as c:
        await c.post("/_sim/products", json={"id": 1, "sku": world["sku"]})
        await c.post("/_sim/products", json={"id": 2, "sku": "NOT-IN-ERP"})
    async with AsyncSessionLocal() as db:
        cl = woo.WooClient.from_settings()
        try:
            r = await woo.sync_inventory(db, cl)
            await db.commit()
        finally:
            await cl.aclose()
    assert (r.synced, r.unmatched, r.failed) == (1, 1, 0)
    assert world["sim"].state.sim["products"][1]["stock_quantity"] == 42


@pytest.mark.asyncio
async def test_signed_webhook_cancels_open_order_and_flags_invoiced_one(world):
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import EcommerceOrderMapping
    from app.models.sales import SOStatus
    unpaid, paid = _order(world, 5, "on-hold"), _order(world, 6, "processing")
    await _put(world, unpaid, paid)
    async with AsyncSessionLocal() as db:
        assert (await _import(db, world)).imported == 2
    assert (await _hook("order.updated", {**unpaid, "status": "cancelled"}, secret="wrong")).status_code == 401
    ping = await _hook("order.updated", {"x": 1})
    assert ping.status_code == 200
    assert (await _hook("order.updated", {**unpaid, "status": "cancelled"})).json()["cancelled"] == 1
    assert (await _hook("order.updated", {**unpaid, "status": "cancelled"})).json()["cancelled"] == 0
    assert (await _hook("order.deleted", paid)).json()["exceptions"] == 1       # invoiced: never silently cancelled
    assert (await _hook("order.deleted", paid)).json()["exceptions"] == 0
    async with AsyncSessionLocal() as db:
        assert (await _so(db, unpaid)).status == SOStatus.CANCELLED
        assert (await _so(db, paid)).status != SOStatus.CANCELLED
        m = (await db.execute(select(EcommerceOrderMapping).where(EcommerceOrderMapping.external_order_id == str(paid["id"])))).scalar_one()
        assert m.error_message.startswith("RECONCILE[")


@pytest.mark.asyncio
async def test_periodic_pass_catches_a_missed_cancel_and_console_runs_all_configured_stores(world):
    from datetime import datetime, timezone
    from app.db.session import AsyncSessionLocal
    from app.models.sales import SOStatus
    from app.services import ecommerce_jobs, ecommerce_platforms as platforms
    o = _order(world, 7, "on-hold")
    await _put(world, o)
    async with AsyncSessionLocal() as db:
        await _import(db, world)
    assert [p.code for p in platforms.configured_platforms()] == ["WOOCOMMERCE"]
    await _put(world, {**o, "status": "cancelled"})
    async with AsyncSessionLocal() as db:
        out = await ecommerce_jobs.tick(db, datetime.now(timezone.utc))
        assert out["WOOCOMMERCE"]["cancelled"] == 1
        assert (await _so(db, o)).status == SOStatus.CANCELLED
