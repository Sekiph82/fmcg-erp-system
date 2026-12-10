"""Seed a DISPOSABLE database (fmcg_returns_walk_*) for the sales-return scan walk: synthetic POVU data only.

Usage: DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:25432/fmcg_returns_walk_<hex> python walk_seed.py <out.json> <password-file>
Writes the codes to scan to <out.json>; the generated password for the throw-away user goes to <password-file> only.
Order SO-RT-0001 (POVU Duka Nakuru): 10 x POVU AllClean gel 1 L invoiced, shipped as lot GEL-2612-A (6) and GEL-2612-B (4).
Lot GEL-2612-C exists but was never shipped on it; POVU Safi dish soap was not sold on it; pallet SSCC holds 48 of lot A.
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

assert "fmcg_returns_walk_" in os.environ["DATABASE_URL"] and ":25432/" in os.environ["DATABASE_URL"], "disposable DB only"


async def main(out: str, pwfile: str):
    from sqlalchemy import select, text

    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company, CompanyUserRole, UserCompanyAccess
    from app.models.gs1 import BarcodeType, LotBarcodeRecord, ProductGS1Config, SSCCPallet, SSCCPalletLot
    from app.models.inventory import Lot
    from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    from app.models.role import Permission, Role
    from app.models.sales import (Customer, Invoice, InvoiceLine, InvoiceStatus, SalesOrder, Shipment, ShipmentLine,
                                  ShipmentStatus, SOLine, SOStatus)
    from app.models.user import User
    from app.services.barcode_resolver import gs1_check_digit

    pw = secrets.token_urlsafe(18)
    Path(pwfile).write_text(pw)
    today = date.today()
    async with AsyncSessionLocal() as db:
        co = (await db.execute(select(Company).order_by(Company.is_default.desc(), Company.created_at).limit(1))).scalar_one()
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(co.id)})
        perms = []
        for code in ("sales.view", "sales.create", "sales.edit", "inventory.view"):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            if p is None:
                p = Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1], is_active=True)
                db.add(p)
                await db.flush()
            perms.append(p)
        u = User(username="rt_clerk", email="rt-clerk@povu-demo.test", full_name="POVU returns clerk",
                 hashed_password=hash_password(pw), is_active=True, is_superuser=False,
                 roles=[Role(name="POVU returns clerk", is_active=True, permissions=perms)])
        db.add(u)
        await db.flush()
        db.add(UserCompanyAccess(user=u, company_id=co.id, role=CompanyUserRole.USER, is_default=True))

        body = "616400" + "".join(secrets.choice("0123456789") for _ in range(6))
        gtin13 = body + str(gs1_check_digit(body))
        safi_body = "616400" + "".join(secrets.choice("0123456789") for _ in range(6))
        wh = Warehouse(code="POVU-FG-RT", name="POVU finished goods (returns walk)", warehouse_type=WarehouseType.FINISHED_GOODS)
        gel = Product(sku="POVU-GEL-1L", name="POVU AllClean gel 1 L", category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS,
                      selling_price=Decimal("250"))
        safi = Product(sku="POVU-SAFI-500", barcode=safi_body + str(gs1_check_digit(safi_body)), name="POVU Safi dish soap 500 ml",
                       category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS, selling_price=Decimal("120"))
        cust = Customer(code="CUST-RT-1", name="POVU Duka Nakuru", currency="KES")
        db.add_all([wh, gel, safi, cust])
        await db.flush()
        cfg = ProductGS1Config(product_id=gel.id, gtin=gtin13.zfill(14), barcode_type=BarcodeType.GS1_128)
        exp = today + timedelta(days=420)
        lot_a = Lot(lot_number="GEL-2612-A", product_id=gel.id, expiry_date=exp)
        lot_b = Lot(lot_number="GEL-2612-B", product_id=gel.id, expiry_date=exp)
        lot_c = Lot(lot_number="GEL-2612-C", product_id=gel.id, expiry_date=exp)
        so = SalesOrder(order_no="SO-RT-0001", customer_id=cust.id, order_date=today, requested_delivery_date=today,
                        status=SOStatus.INVOICED, currency="KES")
        db.add_all([cfg, lot_a, lot_b, lot_c, so])
        await db.flush()
        sol = SOLine(so_id=so.id, line_no=1, product_id=gel.id, ordered_quantity=Decimal("10"), unit="PCS",
                     unit_price=Decimal("250"), discount_pct=Decimal("0"), tax_rate=Decimal("0"))
        sh = Shipment(shipment_no="SH-RT-0001", so_id=so.id, warehouse_id=wh.id, status=ShipmentStatus.DELIVERED, scheduled_date=today)
        db.add_all([sol, sh])
        await db.flush()
        db.add_all([ShipmentLine(shipment_id=sh.id, so_line_id=sol.id, product_id=gel.id, lot_id=lot_a.id, quantity=Decimal("6"), unit="PCS"),
                    ShipmentLine(shipment_id=sh.id, so_line_id=sol.id, product_id=gel.id, lot_id=lot_b.id, quantity=Decimal("4"), unit="PCS")])
        inv = Invoice(invoice_no="INV-RT-0001", so_id=so.id, shipment_id=sh.id, customer_id=cust.id, invoice_date=today,
                      due_date=today + timedelta(days=30), status=InvoiceStatus.ISSUED, currency="KES",
                      subtotal=Decimal("2500"), tax_amount=Decimal("0"), total_amount=Decimal("2500"), paid_amount=Decimal("0"))
        db.add(inv)
        await db.flush()
        db.add(InvoiceLine(invoice_id=inv.id, product_id=gel.id, quantity=Decimal("10"), unit="PCS", unit_price=Decimal("250"),
                           discount_pct=Decimal("0"), tax_rate=Decimal("0"), line_total=Decimal("2500")))
        rec = LotBarcodeRecord(product_config_id=cfg.id, lot_id=lot_a.id, gtin=gtin13.zfill(14), lot_number=lot_a.lot_number,
                               barcode_type=BarcodeType.GS1_128, gs1_ai_string=f"(01){gtin13.zfill(14)}(10){lot_a.lot_number}")
        sscc17 = "3616400" + "".join(secrets.choice("0123456789") for _ in range(10))
        pallet = SSCCPallet(sscc_code=sscc17 + str(gs1_check_digit(sscc17)), company_prefix="616400",
                            serial_reference=sscc17[7:16], check_digit=gs1_check_digit(sscc17), pallet_id="PAL-RT-0001")
        db.add_all([rec, pallet])
        await db.flush()
        db.add(SSCCPalletLot(sscc_id=pallet.id, lot_barcode_id=rec.id, quantity=Decimal("48")))
        await db.commit()
        codes = {"gtin14": gtin13.zfill(14), "exp": exp.strftime("%y%m%d"), "lot_a": lot_a.lot_number, "lot_b": lot_b.lot_number,
                 "lot_c": lot_c.lot_number, "safi_barcode": safi.barcode, "sscc": pallet.sscc_code, "order_no": so.order_no}
        Path(out).write_text(json.dumps(codes, indent=1))
        print(json.dumps(codes, indent=1))


asyncio.run(main(sys.argv[1], sys.argv[2]))
