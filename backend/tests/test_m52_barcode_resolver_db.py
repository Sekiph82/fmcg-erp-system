"""M52 barcode audit: one resolver behind every scan endpoint, on a disposable PostgreSQL through the real app.

Synthetic POVU data. Each scanner form (product barcode, typed SKU, GTIN-13, GS1-128 with AIM id and GS separators,
supplier GS1 weight label, material code, lot, location barcode / code, SSCC pallet, registered label) resolves through
GET /barcodes/resolve and gives the same answer on the older routes that now use the same service (/shop-floor,
/wms/scan/*, /pos/scan, /integrations/barcode/scan, /gs1/scan/dispatch-validate). A scanned pick with the wrong lot is
refused. Needs M52_BARCODE_DB=1 and DATABASE_URL on a disposable database (never the dev database).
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

pytestmark = pytest.mark.skipif(os.environ.get("M52_BARCODE_DB") != "1", reason="requires a disposable PostgreSQL (M52_BARCODE_DB=1)")

GS = "\x1d"


def _gtin13(s: str) -> str:
    from app.services.barcode_resolver import gs1_check_digit
    body = "616" + str(int(s, 16))[:9].rjust(9, "0")        # synthetic 13-digit POVU-style code
    return body + str(gs1_check_digit(body))


def _as(uid, *codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=uid, username=f"u{uid.hex[:8]}", email=f"{uid.hex[:8]}@povu-demo.test", full_name="POVU scan",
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
    from app.models.gs1 import BarcodeType, LotBarcodeRecord, ProductGS1Config, SSCCPallet, SSCCPalletLot
    from app.models.integrations import BarcodeFormat, BarcodeLabel
    from app.models.inventory import Lot, Stock, StockType
    from app.models.master import (Material, MaterialType, Product, ProductCategory, UnitOfMeasure, Warehouse,
                                   WarehouseType)
    from app.models.user import User
    from app.models.wms import PickingTask, StorageLocation, WarehouseZone, ZoneType
    from app.services.barcode_resolver import gs1_check_digit

    assert engine.url.host in {"127.0.0.1", "localhost", "::1"} and engine.url.port != 5432, "never the dev database"
    s = uuid.uuid4().hex[:8]
    gtin13 = _gtin13(s)
    exp = date.today() + timedelta(days=400)
    async with AsyncSessionLocal() as db:
        user = User(email=f"bc-{s}@povu-demo.test", username=f"bc{s}", full_name="POVU picker", hashed_password="x")
        wh = Warehouse(code=f"BC-W-{s}", name=f"POVU FG store {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
        soap = Product(sku=f"POVU-SAFI-{s}", barcode=f"PB{s}", name=f"POVU Safi dish soap 500 ml {s}",
                       category=ProductCategory.HOUSEHOLD, selling_price=Decimal("120"))
        gel = Product(sku=f"POVU-GEL-{s}", name=f"POVU AllClean gel 1 L {s}", category=ProductCategory.HOUSEHOLD)
        labsa = Material(code=f"RM-LABSA-{s}", name=f"LABSA 96% {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([user, wh, soap, gel, labsa])
        await db.flush()
        db.add(ProductGS1Config(product_id=gel.id, gtin=gtin13.zfill(14), barcode_type=BarcodeType.GS1_128))
        lot_a = Lot(lot_number=f"FG-A-{s}", product_id=gel.id, expiry_date=exp)
        lot_b = Lot(lot_number=f"FG-B-{s}", product_id=gel.id, expiry_date=exp + timedelta(days=30))
        rm_lot = Lot(lot_number=f"RM-{s}", material_id=labsa.id, expiry_date=exp)
        zone = WarehouseZone(warehouse_id=wh.id, code=f"Z-{s}", name="Pick face", zone_type=list(ZoneType)[0])
        db.add_all([lot_a, lot_b, rm_lot, zone])
        await db.flush()
        loc = StorageLocation(zone_id=zone.id, code="A-01", name="A-01", barcode=f"LOC-{s}")
        db.add(loc)
        await db.flush()
        cfg = (await db.execute(ProductGS1Config.__table__.select().where(ProductGS1Config.product_id == gel.id))).first()
        rec = LotBarcodeRecord(product_config_id=cfg.id, lot_id=lot_a.id, gtin=gtin13.zfill(14), lot_number=lot_a.lot_number,
                               barcode_type=BarcodeType.GS1_128, gs1_ai_string=f"(01){gtin13.zfill(14)}(10){lot_a.lot_number}")
        sscc17 = "3616400" + str(int(s, 16))[:10].rjust(10, "0")
        pallet = SSCCPallet(sscc_code=sscc17 + str(gs1_check_digit(sscc17)), company_prefix="616400",
                            serial_reference=sscc17[7:16], check_digit=gs1_check_digit(sscc17), pallet_id=f"PAL-{s}")
        db.add_all([rec, pallet])
        await db.flush()
        db.add(SSCCPalletLot(sscc_id=pallet.id, lot_barcode_id=rec.id, quantity=Decimal("48")))
        label = BarcodeLabel(entity_type="MATERIAL", entity_id=labsa.id, entity_name=labsa.name, barcode_value=f"MAT{s}X",
                             barcode_format=BarcodeFormat.CODE128)
        task = PickingTask(task_no=f"PK-BC-{s}", warehouse_id=wh.id, product_id=gel.id, lot_id=lot_a.id,
                           from_location_id=loc.id, requested_qty=Decimal("6"))
        db.add_all([label, task, Stock(stock_type=StockType.PRODUCT, warehouse_id=wh.id, product_id=gel.id, lot_id=lot_a.id,
                                       location_id=loc.id, quantity_on_hand=Decimal("6"))])
        await db.commit()
        return SimpleNamespace(s=s, uid=user.id, wh=wh.id, soap=str(soap.id), gel=str(gel.id), labsa=str(labsa.id),
                               lot_a=lot_a.lot_number, lot_a_id=str(lot_a.id), lot_b=lot_b.lot_number, rm_lot=rm_lot.lot_number,
                               rm_lot_id=str(rm_lot.id), gtin13=gtin13, loc=str(loc.id), sscc=pallet.sscc_code, task=str(task.id),
                               exp=exp)


def _client(user):
    from app.core.deps import get_current_user
    from app.main import app
    app.dependency_overrides[get_current_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp.test")


def _gs1_raw(w, lot):
    return f"]C101{w.gtin13.zfill(14)}10{lot}{GS}17{w.exp:%y%m%d}"     # keyboard-wedge GS1-128: AIM id, FNC1 as GS


@pytest.mark.asyncio
async def test_one_resolver_for_every_scanner_form(world):
    w = world
    async with _client(_as(w.uid, "inventory.view")) as c:
        async def res(code, **params):
            r = await c.get("/api/v1/barcodes/resolve", params={"code": code, **params})
            return r.status_code, (r.json()["data"] if r.status_code == 200 else r.text)

        st, d = await res(f"PB{w.s}")
        assert st == 200 and d["type"] == "PRODUCT" and d["product_id"] == w.soap
        st, d = await res(f"povu-safi-{w.s}")                                  # typed SKU, wrong case
        assert st == 200 and d["product_id"] == w.soap
        st, d = await res(w.gtin13)                                            # EAN-13 of the GS1 GTIN-14
        assert st == 200 and d["product_id"] == w.gel and d["packaging_level"] == "EACH"
        st, d = await res(_gs1_raw(w, w.lot_a))
        assert st == 200 and d["type"] == "GS1" and d["product_id"] == w.gel and d["lot_id"] == w.lot_a_id
        assert d["lot_number"] == w.lot_a and d["expiry_date"] == w.exp.isoformat()
        st, d = await res(f"(10){w.rm_lot}(3103)012400")                        # supplier weight label on a LABSA bag
        assert st == 200 and d["material_id"] == w.labsa and d["lot_id"] == w.rm_lot_id and d["quantity"] == "12.4"
        st, d = await res(f"RM-LABSA-{w.s}")
        assert st == 200 and d["type"] == "MATERIAL" and d["material_id"] == w.labsa
        st, d = await res(w.rm_lot)
        assert st == 200 and d["type"] == "LOT" and d["material_id"] == w.labsa
        st, d = await res(f"MAT{w.s}X")                                         # registered label
        assert st == 200 and d["type"] == "MATERIAL" and d["material_id"] == w.labsa
        st, d = await res(f"LOC-{w.s}")
        assert st == 200 and d["type"] == "LOCATION" and d["location_id"] == w.loc
        assert (await res("a-01"))[0] == 404                                    # a bare bin code needs the warehouse
        st, d = await res("a-01", warehouse_id=str(w.wh))
        assert st == 200 and d["location_id"] == w.loc
        st, d = await res(f"00{w.sscc}")
        assert st == 200 and d["type"] == "SSCC" and d["pallet_id"] == f"PAL-{w.s}" and d["check_digit_valid"]
        assert d["contents"] == [{"gtin": w.gtin13.zfill(14), "lot_number": w.lot_a, "quantity": "48.000"}]
        assert (await res(f"NOPE-{w.s}"))[0] == 404

    async with _client(_as(w.uid, "inventory.dispatch_all", "inventory.receive_all")) as c:   # warehouse picker role
        assert (await c.get("/api/v1/barcodes/resolve", params={"code": f"LOC-{w.s}"})).status_code == 200
    async with _client(_as(w.uid, "hr.view")) as c:
        assert (await c.get("/api/v1/barcodes/resolve", params={"code": f"LOC-{w.s}"})).status_code == 403


@pytest.mark.asyncio
async def test_older_routes_answer_through_the_same_resolver(world):
    w = world
    raw = _gs1_raw(w, w.lot_a)
    async with _client(_as(w.uid, "inventory.view", "sales.view", "integrations.view", "gs1.view", "shop_floor.view")) as c:
        r = await c.get("/api/v1/shop-floor/barcodes/resolve", params={"code": f"(10){w.rm_lot}(3103)012400"})
        assert r.status_code == 200 and r.json()["data"]["material_id"] == w.labsa and r.json()["data"]["quantity"] == "12.4"

        r = await c.get("/api/v1/pos/scan", params={"code": raw})
        assert r.status_code == 200, r.text
        assert r.json()["product_id"] == w.gel and r.json()["lot_number"] == w.lot_a and r.json()["expiry"] == w.exp.isoformat()
        assert (await c.get("/api/v1/pos/scan", params={"code": f"RM-LABSA-{w.s}"})).status_code == 404   # not a product

        r = await c.get(f"/api/v1/wms/scan/product/{w.gtin13}")
        assert r.status_code == 200 and r.json()["product_id"] == w.gel
        r = await c.get("/api/v1/wms/scan/lot/x", params=None)
        assert r.status_code == 404
        r = await c.get(f"/api/v1/wms/scan/lot/{w.lot_a}")
        assert r.status_code == 200 and r.json()["lot_number"] == w.lot_a
        r = await c.get(f"/api/v1/wms/scan/location/LOC-{w.s}")
        assert r.status_code == 200 and r.json()["location"]["id"] == w.loc

        r = await c.post("/api/v1/integrations/barcode/scan", json={"barcode_value": f"PB{w.s}"})
        assert r.status_code == 200 and r.json()["entity_type"] == "PRODUCT" and r.json()["entity_id"] == w.soap
        r = await c.post("/api/v1/integrations/barcode/scan", json={"barcode_value": f"MAT{w.s}X"})
        assert r.status_code == 200 and r.json()["entity_id"] == w.labsa

        r = await c.post("/api/v1/gs1/scan/decode", json={"gs1_string": raw})
        assert r.status_code == 200 and r.json()["lot_number"] == w.lot_a and r.json()["matched_lot"]["lot_number"] == w.lot_a

        dv = "/api/v1/gs1/scan/dispatch-validate"
        r = (await c.post(dv, json={"barcode": raw, "expected_gtins": [w.gtin13]})).json()
        assert r["status"] == "VALID" and r["product_name"].startswith("POVU AllClean gel") and r["lot_number"] == w.lot_a
        r = (await c.post(dv, json={"barcode": raw, "expected_gtins": ["06164000000010"]})).json()
        assert r["status"] == "NOT_EXPECTED"
        r = (await c.post(dv, json={"barcode": f"00{w.sscc}", "expected_gtins": [w.gtin13]})).json()
        assert r["status"] == "VALID" and r["contents"][0]["lot_number"] == w.lot_a
        r = (await c.post(dv, json={"barcode": "(01)06164000000010"})).json()
        assert r["status"] == "UNKNOWN_PRODUCT"


@pytest.mark.asyncio
async def test_scanned_pick_checks_the_lot_on_a_gs1_case_label(world):
    w = world
    url = f"/api/v1/wms/picking/tasks/{w.task}/scan-confirm"
    async with _client(_as(w.uid, "inventory.dispatch_all", "inventory.receive_all")) as c:
        wrong = await c.post(url, json={"location_code": f"LOC-{w.s}", "item_code": _gs1_raw(w, w.lot_b), "picked_qty": "6"})
        assert wrong.status_code == 422 and "Wrong lot" in wrong.text
        other = await c.post(url, json={"location_code": f"LOC-{w.s}", "item_code": f"PB{w.s}", "picked_qty": "6"})
        assert other.status_code == 422                                      # another product's barcode
        ok = await c.post(url, json={"location_code": f"LOC-{w.s}", "item_code": _gs1_raw(w, w.lot_a), "picked_qty": "6"})
        assert ok.status_code == 200, ok.text
        assert ok.json()["status"] == "PICKED"
