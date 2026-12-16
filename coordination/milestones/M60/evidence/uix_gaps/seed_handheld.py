"""Synthetic POVU seed for the handheld browser check (disposable DB only): two bins and one lot of a raw material with stock, in the demo company.
usage: DATABASE_URL=postgresql+asyncpg://.../<disposable db> python seed_handheld.py   (run from backend/)"""
import asyncio, uuid
from decimal import Decimal
from sqlalchemy import select, text
from app.db.session import AsyncSessionLocal
from app.models.inventory import Lot, Stock, StockType
from app.models.master import Material, Warehouse
from app.models.wms import StorageLocation, WarehouseZone, ZoneType

COMPANY = "POVU Demo Kenya Ltd"

async def main():
    async with AsyncSessionLocal() as db:
        cid = (await db.execute(text("select id from companies where name=:n"), {"n": COMPANY})).scalar_one()
        await db.execute(text("select set_config('app.company_id', :c, false)"), {"c": str(cid)})   # new rows belong to the demo company
        mat = (await db.execute(select(Material).where(Material.code == "M52-MAT-LABSA"))).scalar_one()
        wh = (await db.execute(select(Warehouse).where(Warehouse.code == "M52-WH-1"))).scalar_one()
        if (await db.execute(select(Lot).where(Lot.lot_number == "LOT-UX-0001"))).scalar_one_or_none():
            print("already seeded"); return
        z = WarehouseZone(warehouse_id=wh.id, code="ZUX", name="POVU raw material zone", zone_type=ZoneType.RAW_MATERIAL)
        db.add(z); await db.flush()
        a, b = StorageLocation(zone_id=z.id, code="BIN-UX-A1", barcode="BIN-UX-A1", name="Bin A1"), StorageLocation(zone_id=z.id, code="BIN-UX-B1", barcode="BIN-UX-B1", name="Bin B1")
        lot = Lot(lot_number="LOT-UX-0001", material_id=mat.id)
        db.add_all([a, b, lot]); await db.flush()
        st = Stock(stock_type=StockType.MATERIAL, warehouse_id=wh.id, material_id=mat.id, lot_id=lot.id, location_id=a.id,
                   quantity_on_hand=Decimal("100"), quantity_reserved=Decimal("0"), quantity_available=Decimal("100"))
        db.add(st); await db.flush()
        await db.commit()
        print("seeded", mat.code, wh.code)

asyncio.run(main())
