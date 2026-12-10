"""Seed a DISPOSABLE database (fmcg_barcode_walk_*) for the barcode browser check: synthetic POVU data only.

Usage: DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:25432/fmcg_barcode_walk_<hex> python walk_seed.py <out.json> <password-file>
Writes the codes to scan to <out.json>; the generated password for the throw-away users goes to <password-file> only.
"""
import asyncio
import json
import os
import secrets
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[7] / "backend"))

assert "fmcg_barcode_walk_" in os.environ["DATABASE_URL"] and ":25432/" in os.environ["DATABASE_URL"], "disposable DB only"


async def main(out: str, pwfile: str):
    from sqlalchemy import select, text

    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company, CompanyUserRole, UserCompanyAccess
    from app.models.gs1 import BarcodeType, ProductGS1Config
    from app.models.inventory import Lot, Stock, StockType
    from app.models.master import (Material, MaterialType, Product, ProductCategory, Supplier, UnitOfMeasure, Warehouse,
                                   WarehouseType)
    from app.models.procurement import POLine, POStatus, PurchaseOrder
    from app.models.role import Permission, Role
    from app.models.sales import Customer, SalesOrder, Shipment, ShipmentLine, ShipmentStatus, SOStatus
    from app.models.user import User
    from app.models.wms import PickingTask, StorageLocation, WarehouseZone, ZoneType
    from app.services.barcode_resolver import gs1_check_digit

    pw = secrets.token_urlsafe(18)
    Path(pwfile).write_text(pw)
    today = date.today()
    async with AsyncSessionLocal() as db:
        co = (await db.execute(select(Company).order_by(Company.is_default.desc(), Company.created_at).limit(1))).scalar_one()
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(co.id)})

        async def person(name, *codes):
            perms = []
            for code in codes:
                p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
                if p is None:
                    p = Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1], is_active=True)
                    db.add(p)
                    await db.flush()
                perms.append(p)
            u = User(username=f"bc_{name}", email=f"bc-{name}@povu-demo.test", full_name=f"POVU {name.replace('_', ' ')}",
                     hashed_password=hash_password(pw), is_active=True, is_superuser=False,
                     roles=[Role(name=f"POVU barcode {name}", is_active=True, permissions=perms)])
            db.add(u)
            await db.flush()
            db.add(UserCompanyAccess(user=u, company_id=co.id, role=CompanyUserRole.USER, is_default=True))
            return u

        picker = await person("picker", "inventory.dispatch_all", "inventory.receive_all")
        await person("storekeeper", "procurement.view", "procurement.receive", "inventory.view", "inventory.transfer", "inventory.edit", "wms.view")
        await person("qa", "quality.view", "quality.create", "inventory.view", "traceability.view")
        await person("dispatcher", "sales.view", "sales.edit", "inventory.view")

        body = "616400" + "".join(secrets.choice("0123456789") for _ in range(6))
        gtin13 = body + str(gs1_check_digit(body))
        wh = Warehouse(code="POVU-FG-BC", name="POVU finished goods (barcode walk)", warehouse_type=WarehouseType.FINISHED_GOODS)
        gel = Product(sku="POVU-GEL-1L", barcode="6164009990012"[:12] + str(gs1_check_digit("616400999001")), name="POVU AllClean gel 1 L",
                      category=ProductCategory.HOUSEHOLD, selling_price=Decimal("250"))
        safi = Product(sku="POVU-SAFI-500", name="POVU Safi dish soap 500 ml", category=ProductCategory.HOUSEHOLD, selling_price=Decimal("120"))
        sup = Supplier(code="SUP-LABSA-BC", name="POVU surfactant supplier")
        labsa = Material(code="RM-LABSA-96", name="LABSA 96%", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        cust = Customer(code="CUST-BC-1", name="POVU Duka Mombasa")
        db.add_all([wh, gel, safi, sup, labsa, cust])
        await db.flush()
        db.add(ProductGS1Config(product_id=gel.id, gtin=gtin13.zfill(14), barcode_type=BarcodeType.GS1_128))
        exp = today + timedelta(days=420)
        lot_a = Lot(lot_number="FG-2612-A", product_id=gel.id, expiry_date=exp)
        lot_b = Lot(lot_number="FG-2612-B", product_id=gel.id, expiry_date=exp + timedelta(days=30))
        zone = WarehouseZone(warehouse_id=wh.id, code="PICK", name="Pick face", zone_type=list(ZoneType)[0])
        db.add_all([lot_a, lot_b, zone])
        await db.flush()
        loc = StorageLocation(zone_id=zone.id, code="A-01", name="A-01", barcode="LOC-POVU-A01")
        db.add(loc)
        await db.flush()
        db.add_all([Stock(stock_type=StockType.PRODUCT, warehouse_id=wh.id, product_id=gel.id, lot_id=lot_a.id, location_id=loc.id,
                          quantity_on_hand=Decimal("40")),
                    PickingTask(task_no="PK-BC-0001", warehouse_id=wh.id, product_id=gel.id, lot_id=lot_a.id,
                                from_location_id=loc.id, requested_qty=Decimal("6"))])
        po = PurchaseOrder(po_no="PO-BC-0001", supplier_id=sup.id, company_id=co.id, currency="KES", exchange_rate=Decimal("1"),
                           order_date=today, expected_delivery_date=today, status=POStatus.ORDERED, created_by_id=picker.id)
        db.add(po)
        await db.flush()
        db.add(POLine(po_id=po.id, line_no=1, material_id=labsa.id, ordered_quantity=Decimal("100"), unit="KG", unit_price=Decimal("180")))
        so = SalesOrder(order_no="SO-BC-0001", customer_id=cust.id, order_date=today, requested_delivery_date=today,
                        status=SOStatus.PICKING, currency="KES")
        db.add(so)
        await db.flush()
        sh = Shipment(shipment_no="SH-BC-0001", so_id=so.id, warehouse_id=wh.id, status=ShipmentStatus.PICKING, scheduled_date=today)
        db.add(sh)
        await db.flush()
        db.add_all([ShipmentLine(shipment_id=sh.id, product_id=gel.id, lot_id=lot_a.id, quantity=Decimal("6"), unit="PCS"),
                    ShipmentLine(shipment_id=sh.id, product_id=safi.id, quantity=Decimal("12"), unit="PCS")])
        await db.commit()
        codes = {
            "gtin14": gtin13.zfill(14), "gel_barcode": gel.barcode, "lot_a": lot_a.lot_number, "lot_b": lot_b.lot_number,
            "exp": exp.strftime("%y%m%d"), "location": loc.barcode, "po_id": str(po.id), "shipment_id": str(sh.id),
            "supplier_label": "(10)LABSA-2612-77(17)" + (today + timedelta(days=365)).strftime("%y%m%d") + "(3103)025000",
            "labsa_code": labsa.code,
        }
        Path(out).write_text(json.dumps(codes, indent=1))
        print(json.dumps(codes, indent=1))


asyncio.run(main(sys.argv[1], sys.argv[2]))
