"""M57.S01.T016: physical / reserved / quarantine / available have one definition, applied to every writer.

available = max(physical - reserved - quarantine, 0); quarantine = all of the row when it is blocked or its lot is in quarantine
(contract v1 stock_balance). Before, ~35 writers set quantity_available themselves (on_hand - reserved, ignoring blocks), so
blocked stock could be issued. On a disposable PostgreSQL (ECO_DB=1); synthetic POVU items only.
"""
import os
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from tests.test_m48_s01_t014_scan_flows import _barcode, _client, _guard_db, _person

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


def test_the_rule():
    from app.models.inventory import stock_quantities
    assert stock_quantities(10, 3, False, False)["available"] == 7
    assert stock_quantities(10, 3, True, False) == {"physical": 10, "reserved": 3, "quarantine": 10, "available": 0}
    assert stock_quantities(10, 3, False, True)["quarantine"] == 10
    assert stock_quantities(2, 5, False, False)["available"] == 0          # over-reserved never shows negative


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine(monkeypatch):
    from app.core import token_blocklist
    monkeypatch.setattr(token_blocklist, "_get_redis", lambda: None)
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_every_writer_gets_the_same_available_and_blocked_stock_cannot_be_issued():
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Lot, Stock, StockType
    from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    _guard_db()
    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        clerk, _ = await _person(db, "inventory.view", "inventory.receive_all", "inventory.dispatch_all")
        wh = Warehouse(code=f"M57-SS-{s}", name=f"POVU FG Kisumu {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
        p = Product(sku=f"POVU-FC-2L-{s}", barcode=_barcode(s), name=f"POVU floor cleaner 2 L {s}",
                    category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
        db.add_all([wh, p])
        await db.flush()
        lot = Lot(lot_number=f"LOT-{s}", product_id=p.id)
        db.add(lot)
        await db.flush()
        # a writer that sets available wrongly (as bulk import and seeds did): the rule wins
        row = Stock(stock_type=StockType.PRODUCT, warehouse_id=wh.id, product_id=p.id, quantity_on_hand=Decimal("40"),
                    quantity_reserved=Decimal("5"), quantity_available=Decimal("40"), is_blocked=True)
        db.add(row)
        await db.commit()
        assert row.quantity_available == 0                                    # ORM mirror
        assert (await db.execute(text(f"SELECT quantity_available FROM stocks WHERE id = '{row.id}'"))).scalar() == 0
        ids = dict(wh=wh.id, p=p.id, lot=lot.id, row=row.id)

    async with _client(clerk) as c:
        r = await c.post("/api/v1/inventory/stock/issue", json={"product_id": str(ids["p"]), "warehouse_id": str(ids["wh"]),
                                                               "quantity": "1", "reference": f"ISS-{s}"})
        assert r.status_code == 422, r.text                                   # blocked stock is not available
        rows = (await c.get("/api/v1/inventory/stock/summary", params={"product_id": str(ids["p"])})).json()
        mine = next(x for x in rows if x["id"] == str(ids["row"]))
        assert mine["is_blocked"] is True and float(mine["quantity_quarantine"]) == 40 and float(mine["quantity_available"]) == 0

    async with AsyncSessionLocal() as db:
        await db.execute(text(f"UPDATE stocks SET is_blocked = false WHERE id = '{ids['row']}'"))     # raw SQL writer
        assert (await db.execute(text(f"SELECT quantity_available FROM stocks WHERE id = '{ids['row']}'"))).scalar() == 35
        await db.execute(text(f"UPDATE stocks SET lot_id = '{ids['lot']}' WHERE id = '{ids['row']}'"))
        await db.execute(text(f"UPDATE lots SET is_quarantine = true WHERE id = '{ids['lot']}'"))     # lot put on QC hold
        assert (await db.execute(text(f"SELECT quantity_available FROM stocks WHERE id = '{ids['row']}'"))).scalar() == 0
        await db.execute(text(f"UPDATE lots SET is_quarantine = false WHERE id = '{ids['lot']}'"))    # released
        assert (await db.execute(text(f"SELECT quantity_available FROM stocks WHERE id = '{ids['row']}'"))).scalar() == 35
        await db.commit()
