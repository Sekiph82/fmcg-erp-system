"""M52 barcode returns: sales-return lines entered by hand or by scan, checked against the original order.

Synthetic POVU data on a disposable PostgreSQL through the real app (needs M52_RETURNS_DB=1 and DATABASE_URL on a
disposable database, never the dev database). A return that names its sales order may only hold products invoiced on
it and lots shipped on it, capped at sold minus already returned (rejected returns do not count); the price comes from
the invoice. A scanned GS1-128 label (GS separator kept) resolves to the lot that is then returned. Approval restocks
resaleable goods as before, a quality return on hold.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

pytestmark = pytest.mark.skipif(os.environ.get("M52_RETURNS_DB") != "1", reason="requires a disposable PostgreSQL (M52_RETURNS_DB=1)")

GS = "\x1d"
SALES = ("sales.view", "sales.create", "sales.edit", "sales.approve", "inventory.view")


def _as(uid, *codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=uid, username=f"u{uid.hex[:8]}", email=f"{uid.hex[:8]}@povu-demo.test", full_name="POVU returns",
                           is_superuser=False, is_active=True, access_scopes=[],
                           roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])


@pytest_asyncio.fixture(autouse=True)
async def _engine():
    from app.core import token_blocklist
    token_blocklist._get_redis = lambda: None      # in-memory blocklist: never the dev Redis
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest_asyncio.fixture
async def world():
    from app.db.session import AsyncSessionLocal, engine
    from app.models.gs1 import BarcodeType, ProductGS1Config
    from app.models.inventory import Lot
    from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    from app.models.sales import (Customer, Invoice, InvoiceLine, InvoiceStatus, SalesOrder, Shipment, ShipmentLine,
                                  ShipmentStatus, SOLine, SOStatus)
    from app.models.user import User
    from app.services.barcode_resolver import gs1_check_digit

    assert engine.url.host in {"127.0.0.1", "localhost", "::1"} and engine.url.port != 5432, "never the dev database"
    s = uuid.uuid4().hex[:8]
    body = "616" + str(int(s, 16))[:9].rjust(9, "0")
    gtin13 = body + str(gs1_check_digit(body))
    exp = date.today() + timedelta(days=300)
    today = date.today()
    async with AsyncSessionLocal() as db:
        user = User(email=f"rt-{s}@povu-demo.test", username=f"rt{s}", full_name="POVU returns clerk", hashed_password="x")
        wh = Warehouse(code=f"RT-W-{s}", name=f"POVU FG store {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
        soap = Product(sku=f"POVU-SAFI-{s}", barcode=f"RB{s}", name=f"POVU Safi dish soap 500 ml {s}",
                       category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS, selling_price=Decimal("120"))
        gel = Product(sku=f"POVU-GEL-{s}", name=f"POVU AllClean gel 1 L {s}", category=ProductCategory.HOUSEHOLD,
                      uom=UnitOfMeasure.PCS, selling_price=Decimal("90"))
        cust = Customer(code=f"RT-C-{s}", name=f"POVU Duka {s}", email=f"rt-{s}@povu-demo.test", currency="KES")
        other = Customer(code=f"RT-D-{s}", name=f"POVU Duka two {s}", email=f"rt2-{s}@povu-demo.test", currency="KES")
        db.add_all([user, wh, soap, gel, cust, other])
        await db.flush()
        db.add(ProductGS1Config(product_id=soap.id, gtin=gtin13.zfill(14), barcode_type=BarcodeType.GS1_128))
        lot_a = Lot(lot_number=f"SAFI-A-{s}", product_id=soap.id, expiry_date=exp)
        lot_b = Lot(lot_number=f"SAFI-B-{s}", product_id=soap.id, expiry_date=exp)
        lot_c = Lot(lot_number=f"SAFI-C-{s}", product_id=soap.id, expiry_date=exp)      # never shipped on the order
        lot_g = Lot(lot_number=f"GEL-A-{s}", product_id=gel.id, expiry_date=exp)
        so = SalesOrder(order_no=f"RT-SO-{s}", customer_id=cust.id, order_date=today, requested_delivery_date=today,
                        status=SOStatus.INVOICED, currency="KES")
        db.add_all([lot_a, lot_b, lot_c, lot_g, so])
        await db.flush()
        sol = SOLine(so_id=so.id, line_no=1, product_id=soap.id, ordered_quantity=Decimal("10"), unit="PCS",
                     unit_price=Decimal("100"), discount_pct=Decimal("0"), tax_rate=Decimal("0"))
        sh = Shipment(shipment_no=f"RT-SH-{s}", so_id=so.id, warehouse_id=wh.id, status=ShipmentStatus.DELIVERED, scheduled_date=today)
        db.add_all([sol, sh])
        await db.flush()
        db.add_all([ShipmentLine(shipment_id=sh.id, so_line_id=sol.id, product_id=soap.id, lot_id=lot_a.id, quantity=Decimal("6"), unit="PCS"),
                    ShipmentLine(shipment_id=sh.id, so_line_id=sol.id, product_id=soap.id, lot_id=lot_b.id, quantity=Decimal("4"), unit="PCS")])
        inv = Invoice(invoice_no=f"RT-INV-{s}", so_id=so.id, shipment_id=sh.id, customer_id=cust.id, invoice_date=today,
                      due_date=today + timedelta(days=30), status=InvoiceStatus.ISSUED, currency="KES",
                      subtotal=Decimal("1000"), tax_amount=Decimal("0"), total_amount=Decimal("1000"), paid_amount=Decimal("0"))
        db.add(inv)
        await db.flush()
        db.add(InvoiceLine(invoice_id=inv.id, product_id=soap.id, quantity=Decimal("10"), unit="PCS", unit_price=Decimal("100"),
                           discount_pct=Decimal("0"), tax_rate=Decimal("0"), line_total=Decimal("1000")))
        await db.commit()
        return SimpleNamespace(s=s, uid=user.id, wh=wh.id, so=str(so.id), order_no=so.order_no, cust=str(cust.id), other=str(other.id),
                               soap=str(soap.id), soap_name=soap.name, gel=str(gel.id), gel_name=gel.name,
                               lot_a=str(lot_a.id), lot_a_no=lot_a.lot_number, lot_b=str(lot_b.id), lot_c=str(lot_c.id),
                               lot_c_no=lot_c.lot_number, lot_g=str(lot_g.id), gtin13=gtin13, exp=exp, inv=inv.id)


def _client(user):
    from app.core.deps import get_current_user
    from app.main import app
    app.dependency_overrides[get_current_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp.test")


def _ret(w, lines, *, so=True, customer=None, reason="DAMAGED"):
    return {"return_no": f"RT-RET-{uuid.uuid4().hex[:10]}", "customer_id": customer or w.cust,
            **({"original_so_id": w.so} if so else {}), "return_date": date.today().isoformat(), "reason": reason, "lines": lines}


def _line(product, qty, lot=None, **kw):
    return {"product_id": product, "quantity": qty, **({"lot_id": lot} if lot else {}), **kw}


@pytest.mark.asyncio
async def test_returnable_and_refusals_against_the_order(world):
    w = world
    async with _client(_as(w.uid, *SALES)) as c:
        r = await c.get("/api/v1/returns/returnable", params={"original_so_id": w.so})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["order_no"] == w.order_no and body["customer_id"] == w.cust
        [item] = body["items"]
        assert item["product_id"] == w.soap and Decimal(item["sold"]) == 10 and Decimal(item["remaining"]) == 10
        assert Decimal(item["unit_price"]) == 100 and item["unit"] == "PCS"
        assert {(x["lot_id"], Decimal(x["remaining"])) for x in item["lots"]} == {(w.lot_a, 6), (w.lot_b, 4)}

        async def refused(payload, text):
            res = await c.post("/api/v1/returns/", json=payload)
            assert res.status_code == 422, res.text
            assert res.json()["detail"] == text, res.json()
        await refused(_ret(w, [_line(w.gel, 1)]), f"{w.gel_name} was not sold on order {w.order_no}.")
        await refused(_ret(w, [_line(w.soap, 1, w.lot_c)]), f"Lot {w.lot_c_no} of {w.soap_name} was not shipped on order {w.order_no}.")
        await refused(_ret(w, [_line(w.soap, 1, w.lot_g)]), f"Lot GEL-A-{w.s} is not a lot of {w.soap_name}.")
        await refused(_ret(w, [_line(w.soap, 7, w.lot_a)]),
                      f"Only 6 of lot {w.lot_a_no} ({w.soap_name}) can still be returned on order {w.order_no} (shipped 6, already returned 0).")
        await refused(_ret(w, [_line(w.soap, 4, w.lot_a), _line(w.soap, 3, w.lot_a)]),       # two lines of one lot add up
                      f"Only 6 of lot {w.lot_a_no} ({w.soap_name}) can still be returned on order {w.order_no} (shipped 6, already returned 0).")
        await refused(_ret(w, [_line(w.soap, 6, w.lot_a), _line(w.soap, 4, w.lot_b), _line(w.soap, 1)]),
                      f"Only 10 PCS of {w.soap_name} can still be returned on order {w.order_no} (sold 10, already returned 0).")
        await refused(_ret(w, [_line(w.soap, 0, w.lot_a)]), "Return quantity must be greater than zero")
        await refused(_ret(w, [_line(w.soap, 1)], customer=w.other), f"Order {w.order_no} belongs to another customer.")
        await refused(_ret(w, [_line(str(uuid.uuid4()), 1)]), "Returned product not found")
        res = await c.get("/api/v1/returns/returnable", params={"original_so_id": str(uuid.uuid4())})
        assert res.status_code == 404

    async with _client(_as(w.uid, "hr.view")) as c:
        assert (await c.get("/api/v1/returns/returnable", params={"original_so_id": w.so})).status_code == 403
        assert (await c.post("/api/v1/returns/", json=_ret(w, [_line(w.soap, 1)]))).status_code == 403


@pytest.mark.asyncio
async def test_scanned_gs1_label_lines_are_saved_capped_and_priced_from_the_invoice(world):
    w = world
    async with _client(_as(w.uid, *SALES)) as c:
        # a keyboard-wedge GS1-128 case label: AIM id, GTIN, lot, GS separator, expiry; the separator survives the body
        raw = f"]C101{w.gtin13.zfill(14)}10{w.lot_a_no}{GS}17{w.exp:%y%m%d}"
        scan = (await c.get("/api/v1/barcodes/resolve", params={"code": raw})).json()["data"]
        assert scan["product_id"] == w.soap and scan["lot_id"] == w.lot_a and scan["expiry_date"] == w.exp.isoformat()

        payload = _ret(w, [_line(scan["product_id"], 2, scan["lot_id"], unit_price=999, notes=f"scan {raw}"),
                           _line(w.soap, 1, w.lot_b, condition="DAMAGED")])
        r = await c.post("/api/v1/returns/", json=payload)
        assert r.status_code == 201, r.text
        ret = r.json()
        assert ret["line_count"] == 2 and ret["status"] == "DRAFT" and ret["original_so_id"] == w.so
        by_lot = {l["lot_id"]: l for l in ret["lines"]}
        assert Decimal(by_lot[w.lot_a]["unit_price"]) == 100           # the invoice price, not the client's 999
        assert by_lot[w.lot_a]["lot_number"] == w.lot_a_no and by_lot[w.lot_a]["product_name"] == w.soap_name
        assert by_lot[w.lot_a]["notes"] == f"scan {raw}"                 # GS kept in a JSON body
        assert by_lot[w.lot_b]["condition"] == "DAMAGED"
        assert (await c.post("/api/v1/returns/", json={**payload, "lines": []})).status_code == 409   # same return number

        body = (await c.get("/api/v1/returns/returnable", params={"original_so_id": w.so})).json()
        [item] = body["items"]
        assert Decimal(item["returned"]) == 3 and Decimal(item["remaining"]) == 7
        assert {x["lot_id"]: Decimal(x["remaining"]) for x in item["lots"]} == {w.lot_a: 4, w.lot_b: 3}
        r = await c.post("/api/v1/returns/", json=_ret(w, [_line(w.soap, 8)]))
        assert r.status_code == 422
        assert r.json()["detail"] == f"Only 7 PCS of {w.soap_name} can still be returned on order {w.order_no} (sold 10, already returned 3)."

        # a rejected return gives its quantity back
        assert (await c.patch(f"/api/v1/returns/{ret['id']}", json={"status": "REJECTED"})).status_code == 200
        [item] = (await c.get("/api/v1/returns/returnable", params={"original_so_id": w.so})).json()["items"]
        assert Decimal(item["remaining"]) == 10

        got = (await c.get(f"/api/v1/returns/{ret['id']}")).json()
        assert got["line_count"] == 2 and {l["lot_number"] for l in got["lines"]} == {w.lot_a_no, f"SAFI-B-{w.s}"}


@pytest.mark.asyncio
async def test_approval_restocks_resaleable_lines_and_holds_quality_returns(world):
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import MovementType, Stock, StockMovement

    w = world
    async with _client(_as(w.uid, *SALES)) as c:
        ids = []
        for reason, lot, qty in (("DAMAGED", w.lot_a, 2), ("QUALITY_ISSUE", w.lot_b, 1)):
            r = await c.post("/api/v1/returns/", json=_ret(w, [_line(w.soap, qty, lot, condition="RESALEABLE")], reason=reason))
            assert r.status_code == 201, r.text
            ids.append(r.json())
        for ret in ids:
            assert (await c.patch(f"/api/v1/returns/{ret['id']}", json={"status": "SUBMITTED"})).status_code == 200
            a = await c.post(f"/api/v1/returns/{ret['id']}/approve")
            assert a.status_code == 200, a.text
            assert a.json()["status"] == "PROCESSED" and a.json()["credit_note_no"]
    async with AsyncSessionLocal() as db:
        moves = (await db.execute(select(StockMovement).where(StockMovement.reference_number.in_([r["return_no"] for r in ids]))
                                  )).scalars().all()
        assert {(str(m.lot_id), m.quantity, m.movement_type) for m in moves} == {
            (w.lot_a, Decimal("2"), MovementType.RETURN), (w.lot_b, Decimal("1"), MovementType.RETURN)}
        stock = {(str(s_.lot_id), s_.is_blocked): s_.quantity_on_hand for s_ in (await db.execute(
            select(Stock).where(Stock.warehouse_id == w.wh))).scalars()}
        assert stock == {(w.lot_a, False): Decimal("2"), (w.lot_b, True): Decimal("1")}     # quality return on hold


@pytest.mark.asyncio
async def test_return_without_an_order_still_checks_the_lot(world):
    w = world
    async with _client(_as(w.uid, *SALES)) as c:
        r = await c.post("/api/v1/returns/", json=_ret(w, [_line(w.gel, 1, w.lot_a)], so=False))
        assert r.status_code == 422 and r.json()["detail"] == f"Lot {w.lot_a_no} is not a lot of {w.gel_name}."
        r = await c.post("/api/v1/returns/", json=_ret(w, [_line(w.soap, 1, str(uuid.uuid4()))], so=False))
        assert r.status_code == 422 and r.json()["detail"] == "Returned lot not found"
        r = await c.post("/api/v1/returns/", json=_ret(w, [_line(w.gel, 3, w.lot_g, unit_price=90)], so=False))
        assert r.status_code == 201, r.text
        assert r.json()["line_count"] == 1 and r.json()["lines"][0]["lot_number"] == f"GEL-A-{w.s}"
