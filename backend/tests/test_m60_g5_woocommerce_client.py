"""M60 WooCommerce REST v3 client + webhook signature + order normalisation against the local simulator (no DB, no network)."""
from __future__ import annotations

import base64
import hashlib
import hmac
from decimal import Decimal

import httpx
import pytest

from app.core import provider_http
from app.core.config import settings
from app.services import woocommerce_service as woo
from tests.provider_sim.woocommerce_app import BASE, SIM_KEY, SIM_SECRET, create_woocommerce_app


@pytest.fixture
def sim(monkeypatch):
    app = create_woocommerce_app()
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    yield app
    provider_http.set_test_transport(None)


def order(n, status="processing", sku="POVU-ALC-1L", qty=2, **kw):
    return {"id": n, "number": str(n), "status": status, "currency": "KES", "date_created_gmt": "2026-11-10T08:00:00",
            "date_paid_gmt": "2026-11-10T08:01:00" if status in ("processing", "completed") else None, "customer_id": 0,
            "billing": {"first_name": "Amani", "last_name": "Test", "email": "a@example.invalid"},
            "line_items": [{"id": n * 10, "name": "POVU Alcohol 1L", "sku": sku, "quantity": qty, "total": "300.00", "total_tax": "48.00"}],
            "refunds": [], **kw}


async def seed(app, *orders):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        for o in orders:
            await c.post("/_sim/orders", json=o)


def client():
    return woo.WooClient(BASE, SIM_KEY, SIM_SECRET)


@pytest.mark.asyncio
async def test_orders_are_paged_and_modified_after_filters(sim):
    await seed(sim, *[order(n) for n in range(1, 251)])     # 250 orders = 3 pages of 100
    c = client()
    got = await c.orders()
    assert [o["id"] for o in got][:3] == [1, 2, 3] and len(got) == 250
    assert sum(1 for call in sim.state.sim["calls"] if call[1] == "/orders") == 3
    from datetime import datetime, timedelta, timezone
    assert await c.orders(modified_after=datetime.now(timezone.utc) + timedelta(days=1)) == []
    await c.aclose()


@pytest.mark.asyncio
async def test_wrong_keys_and_transient_errors(sim, monkeypatch):
    bad = woo.WooClient(BASE, SIM_KEY, "wrong")
    with pytest.raises(woo.WooError, match="refused"):
        await bad.orders()
    await bad.aclose()

    async def no_sleep(_):
        return None
    monkeypatch.setattr(woo.asyncio, "sleep", no_sleep)
    await seed(sim, order(1))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=sim), base_url=BASE) as c:
        await c.post("/_sim/fail", json={"path": "/orders", "status": 503, "times": 1})
    c = client()
    assert len(await c.orders()) == 1                         # one 503, then the retry succeeds
    await c.aclose()


@pytest.mark.asyncio
async def test_stock_push_for_simple_and_variable_products(sim):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=sim), base_url=BASE) as c:
        await c.post("/_sim/products", json={"id": 1, "sku": "POVU-ALC-1L"})
        await c.post("/_sim/products", json={"id": 2, "sku": "", "type": "variable", "variations": [{"id": 21, "sku": "POVU-ALC-5L"}]})
    cl = client()
    keepers = await cl.stock_keepers()
    assert {(k["id"], k["parent_id"], k["sku"]) for k in keepers} == {(1, None, "POVU-ALC-1L"), (21, 2, "POVU-ALC-5L")}
    for k in keepers:
        await cl.set_stock(k, 7)
    await cl.aclose()
    assert sim.state.sim["products"][1]["stock_quantity"] == 7 and sim.state.sim["variations"][21]["stock_quantity"] == 7
    assert sim.state.sim["products"][1]["manage_stock"] is True


def test_site_url_rules():
    with pytest.raises(woo.WooError, match="HTTPS"):
        woo.WooClient("http://shop.example.com", "k", "s")
    with pytest.raises(woo.WooError):
        woo.WooClient("ftp://shop.example.com", "k", "s")
    woo.WooClient("https://shop.example.com/store", "k", "s")
    woo.WooClient("http://woo-sim.test", "k", "s")           # local simulator may use http


def test_webhook_signature():
    body, secret = b'{"id": 5}', "whsec-synthetic"
    sig = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    assert woo.verify_webhook(body, sig, secret)
    assert not woo.verify_webhook(body + b" ", sig, secret) and not woo.verify_webhook(body, sig, "") and not woo.verify_webhook(body, None, secret)


def test_normalisation_net_price_and_tax_rate():
    n = woo.to_norm(order(7, customer_id=33))
    line = n.lines[0]
    assert (n.external_id, n.buyer_id, n.paid, line.unit_net, line.tax_rate) == ("7", "33", True, Decimal("150"), Decimal("0.1600"))
    assert n.created.isoformat() == "2026-11-10T08:00:00+00:00"
    assert woo.to_norm(order(8, "on-hold")).paid is False
    p = woo.to_platform_order(order(9, "cancelled"))
    assert p.cancelled and p.lines == {"POVU-ALC-1L": Decimal("2")}
    assert woo.to_platform_order(order(10, "refunded")).fully_refunded
    assert woo.to_platform_order(order(11, refunds=[{"id": 1, "total": "-10.00"}])).partially_refunded
