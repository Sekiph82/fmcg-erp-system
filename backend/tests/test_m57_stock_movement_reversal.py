"""M57.S01.T009 (audit E11): the stock movement ledger is immutable; a mistaken movement is undone by a linked reversal.

Through the real app on a disposable PostgreSQL (ECO_DB=1). Before: DELETE /inventory/movements/{id} removed the ledger row, and a
decreasing ADJUSTMENT was "reversed" by taking the stock off a second time. Synthetic POVU home-care items only.
"""
import os
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

from tests.test_m48_s01_t014_scan_flows import _barcode, _client, _guard_db, _person, _qty

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine(monkeypatch):
    from app.core import token_blocklist
    monkeypatch.setattr(token_blocklist, "_get_redis", lambda: None)
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def _setup():
    from app.db.session import AsyncSessionLocal
    from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    from app.models.role import AccessScope
    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        boss, _ = await _person(db, "inventory.view", "inventory.receive_all", "inventory.dispatch_all", "inventory.adjust_all",
                                "stock_movement.delete", "stock_movement.edit")
        op_cookie, op_id = await _person(db, "inventory.view", "stock_movement.delete")
        a = Warehouse(code=f"M57-RV-{s}", name=f"POVU FG Nairobi {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
        p = Product(sku=f"POVU-ALC-1L-{s}", barcode=_barcode(s), name=f"POVU AllClean 1 L {s}",
                    category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
        db.add_all([a, p])
        await db.flush()
        # the operator may view and edit this warehouse but not delete there: its scope always refuses a reversal
        db.add(AccessScope(user_id=op_id, scope_type="warehouse", scope_id=str(a.id), is_active=True,
                           can_view=True, can_edit=True, can_delete=False))
        await db.commit()
        return s, boss, op_cookie, a.id, p.id


@DB
@pytest.mark.asyncio
async def test_reversal_replaces_delete_and_the_ledger_is_immutable():
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Stock, StockMovement
    _guard_db()
    s, boss, op, wh, prod = await _setup()

    async with _client(boss) as c:
        rec = await c.post("/api/v1/inventory/stock/entry", json={"product_id": str(prod), "warehouse_id": str(wh),
                                                                 "quantity": "100", "reference": f"GRN-{s}"})
        assert rec.status_code == 201, rec.text
        iss = await c.post("/api/v1/inventory/stock/issue", json={"product_id": str(prod), "warehouse_id": str(wh),
                                                                 "quantity": "30", "reference": f"ISS-{s}"})
        assert iss.status_code == 201, iss.text
        rec_id, iss_id = rec.json()["id"], iss.json()["id"]

        r = await c.post(f"/api/v1/inventory/movements/{rec_id}/reverse")   # 70 on hand, the receipt brought 100
        assert r.status_code == 409 and r.json()["detail"]["code"] == "MOVEMENT_REVERSAL_WOULD_CAUSE_NEGATIVE_STOCK", r.text

        r = await c.post(f"/api/v1/inventory/movements/{iss_id}/reverse")
        assert r.status_code == 201, r.text
        rev = r.json()
        assert rev["reversal_of_id"] == iss_id and Decimal(rev["quantity"]) == Decimal("-30") and rev["movement_type"] == "ISSUE"
        assert rev["reference_number"] == f"REV-ISS-{s}"

        r = await c.post(f"/api/v1/inventory/movements/{iss_id}/reverse")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "MOVEMENT_ALREADY_REVERSED", r.text
        r = await c.post(f"/api/v1/inventory/movements/{rev['id']}/reverse")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "MOVEMENT_IS_A_REVERSAL", r.text

        assert (await c.delete(f"/api/v1/inventory/movements/{rec_id}")).status_code == 204   # old clients: also a reversal

        detail = {m["id"]: m for m in (await c.get("/api/v1/inventory/movements/detail",
                                                   params={"product_id": str(prod)})).json()}
        assert len(detail) == 4                                   # nothing was deleted: 2 originals + 2 reversals
        assert detail[iss_id]["reversed_by_id"] == rev["id"] and detail[iss_id]["can_reverse"] is False
        assert detail[rev["id"]]["reversal_of_id"] == iss_id and detail[rev["id"]]["can_reverse"] is False

        r = await c.patch(f"/api/v1/inventory/movements/{rec_id}", json={"notes": "POVU receipt keyed twice"})
        assert r.status_code == 200, r.text                       # notes and reference stay editable

    async with AsyncSessionLocal() as db:
        assert await _qty(db, warehouse_id=wh, product_id=prod) == Decimal("0")
        net = (await db.execute(select(func.sum(StockMovement.quantity)).where(StockMovement.product_id == prod,
                                                                                StockMovement.movement_type == "RECEIPT"))).scalar()
        assert net == 0                                           # ledger sums net out per type
        stock = (await db.execute(select(Stock).where(Stock.product_id == prod))).scalar_one()
        assert stock.quantity_available == 0

    for sql in (f"DELETE FROM stock_movements WHERE id = '{iss_id}'",
                f"UPDATE stock_movements SET quantity = 1 WHERE id = '{iss_id}'"):
        async with AsyncSessionLocal() as db:
            with pytest.raises(Exception, match="immutable ledger"):
                await db.execute(text(sql))


@DB
@pytest.mark.asyncio
async def test_decreasing_adjustment_is_reversed_upwards_and_scope_hides_reverse():
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Stock
    _guard_db()
    s, boss, op, wh, prod = await _setup()
    async with _client(boss) as c:
        assert (await c.post("/api/v1/inventory/stock/entry", json={"product_id": str(prod), "warehouse_id": str(wh),
                                                                   "quantity": "50", "reference": f"GRN-{s}"})).status_code == 201
        async with AsyncSessionLocal() as db:
            stock_id = (await db.execute(select(Stock.id).where(Stock.product_id == prod))).scalar_one()
        adj = await c.post(f"/api/v1/inventory/stock/{stock_id}/adjust", json={"new_quantity": "42", "reason": "POVU count"})
        assert adj.status_code == 201, adj.text
        r = await c.post(f"/api/v1/inventory/movements/{adj.json()['id']}/reverse")
        assert r.status_code == 201, r.text
    async with AsyncSessionLocal() as db:
        assert await _qty(db, warehouse_id=wh, product_id=prod) == Decimal("50")   # was 34 before the fix (taken off twice)

    async with _client(op) as c:
        rows = (await c.get("/api/v1/inventory/movements/detail", params={"product_id": str(prod)})).json()
        assert rows and not any(m["can_reverse"] for m in rows)   # the Delete/Reverse button is not shown
        grn = next(m for m in rows if m["movement_type"] == "RECEIPT")
        assert (await c.post(f"/api/v1/inventory/movements/{grn['id']}/reverse")).status_code == 403
    async with _client(boss) as c:
        rows = (await c.get("/api/v1/inventory/movements/detail", params={"product_id": str(prod)})).json()
        assert next(m for m in rows if m["movement_type"] == "RECEIPT")["can_reverse"] is True
