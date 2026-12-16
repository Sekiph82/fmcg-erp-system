"""M60 Jumia Seller Center client: request signing, orders/items, status updates, stock push, normalisation, against the simulator."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from app.core import provider_http
from app.core.config import settings
from app.services import jumia_service as jum
from tests.provider_sim.jumia_app import BASE, SIM_KEY, SIM_USER, create_jumia_app


@pytest.fixture
def sim(monkeypatch):
    app = create_jumia_app()
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    yield app
    provider_http.set_test_transport(None)


def item(oid, n, sku="POVU-ALC-1L", status="pending", paid="116.00", tax="16.00"):
    return {"OrderItemId": oid * 100 + n, "Sku": sku, "Name": "POVU Alcohol 1L", "PaidPrice": paid, "TaxAmount": tax, "Currency": "KES", "Status": status}


async def seed(app, oid, items, number=None, payment="Prepaid", created="2026-11-10 08:00:00"):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        await c.post("/_sim/orders", json={"order": {"OrderId": oid, "OrderNumber": number or str(oid + 500000000), "CreatedAt": created,
                                                     "UpdatedAt": created, "PaymentMethod": payment, "CustomerFirstName": "Amani",
                                                     "CustomerLastName": "Test", "AddressShipping": {"City": "Nairobi", "Country": "Kenya"}},
                                           "items": items})


def client(key=SIM_KEY):
    return jum.JumiaClient(BASE, SIM_USER, key)


def test_signature_is_hmac_sha256_over_sorted_encoded_query():
    import hashlib, hmac
    p = {"UserID": "a b@x.test", "Action": "GetOrders", "Version": "1.0", "Signature": "ignored"}
    want = hmac.new(b"k", b"Action=GetOrders&UserID=a%20b%40x.test&Version=1.0", hashlib.sha256).hexdigest()
    assert jum.sign(p, "k") == want


@pytest.mark.asyncio
async def test_bad_signature_is_refused_and_single_order_collapse_is_handled(sim):
    bad = client("wrong-key")
    with pytest.raises(jum.JumiaError, match="Signature"):
        await bad.orders()
    await bad.aclose()
    await seed(sim, 1, [item(1, 1)])                         # one order: the API returns an object, not a list
    c = client()
    got = await c.orders()
    assert [o["OrderId"] for o in got] == [1]
    assert (await c.with_items(got))[0]["_items"][0]["Sku"] == "POVU-ALC-1L"
    await c.aclose()


@pytest.mark.asyncio
async def test_paging_and_updated_after(sim):
    for n in range(1, 251):
        await seed(sim, n, [item(n, 1)])
    c = client()
    assert len(await c.orders()) == 250
    assert await c.orders(updated_after=datetime.now(timezone.utc) + timedelta(days=1)) == []
    await c.aclose()


def test_units_are_grouped_and_dead_items_dropped():
    o = {"OrderId": 5, "OrderNumber": "N5", "CreatedAt": "2026-11-10 08:00:00", "PaymentMethod": "PayOnDelivery",
         "_items": [item(5, 1), item(5, 2), item(5, 3, status="canceled"), item(5, 4, sku="POVU-ALC-5L", paid="580.00", tax="80.00")]}
    n = jum.to_norm(o)
    by = {l.sku: l for l in n.lines}
    assert by["POVU-ALC-1L"].quantity == 2 and by["POVU-ALC-1L"].unit_net == Decimal("100.00") and by["POVU-ALC-1L"].tax_rate == Decimal("0.1600")
    assert by["POVU-ALC-5L"].quantity == 1 and n.paid is False and n.created.isoformat() == "2026-11-10T08:00:00+00:00"
    p = jum.to_platform_order(o)
    assert p.lines == {"POVU-ALC-1L": Decimal(2), "POVU-ALC-5L": Decimal(1)} and not p.cancelled
    assert jum.to_platform_order({**o, "_items": [item(5, 1, status="canceled")]}).cancelled


@pytest.mark.asyncio
async def test_ready_to_ship_and_product_update(sim):
    await seed(sim, 7, [item(7, 1), item(7, 2, status="canceled")])
    c = client()
    n = await jum.mark_ready_to_ship(None, c, "7", "TRK-1", "POVU Courier")
    assert n == 1
    st = (await httpx.AsyncClient(transport=httpx.ASGITransport(app=sim), base_url=BASE).get("/_sim/state")).json()
    assert [i["Status"] for i in st["items"]["7"]] == ["ready_to_ship", "canceled"]
    await c.update_products([{"sku": "POVU-ALC-1L", "quantity": 9, "price": Decimal("116")}, {"sku": "A&B", "quantity": 0}])
    await c.aclose()
    assert sim.state.sim["stock"]["POVU-ALC-1L"] == {"quantity": 9, "price": 116.0} and sim.state.sim["stock"]["A&B"]["quantity"] == 0


def test_base_url_rules():
    with pytest.raises(jum.JumiaError, match="HTTPS"):
        jum.JumiaClient("http://sellercenter-api.jumia.co.ke", "u", "k")
    jum.JumiaClient("https://sellercenter-api.jumia.co.ke", "u", "k")
