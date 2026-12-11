"""Orders racing for limited stock (disposable PostgreSQL, ECO_DB=1). Synthetic POVU data only.

Scenario A: stock 100, three distributors confirm 1000 each at the same moment, 2000 planned for next week.
Scenario B: stock 5, ten customers confirm at the same moment, no supply planned.
Plus: a shipment cannot take stock reserved for another order, a shipment cannot exceed the order, a partial
reservation is released on cancel, two confirms of one customer cannot both use the same credit, and two van sales
cannot sell more than the van holds.
"""
from __future__ import annotations

import asyncio
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import selectinload

RUN = os.environ.get("ECO_DB") == "1"
pytestmark = pytest.mark.skipif(not RUN, reason="needs a disposable PostgreSQL database (ECO_DB=1)")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    yield
    from app.db.session import engine
    await engine.dispose()


async def _ctx(db, s):
    from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType

    product = Product(sku=f"POVU-SH06-{s}", name=f"POVU Shampoo 0.6 L {s}", category=ProductCategory.OTHER,
                      uom=UnitOfMeasure.PCS)
    wh = Warehouse(code=f"POVU-WH-{s}", name=f"POVU FG warehouse {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
    db.add_all([product, wh])
    await db.flush()
    return product, wh


async def _customer(db, s, n, credit_limit=None):
    from app.models.sales import Customer

    c = Customer(code=f"POVU-D{n}-{s}", name=f"POVU distributor {n} {s}", credit_limit=credit_limit)
    db.add(c)
    await db.flush()
    return c


async def _stock(db, product, wh, qty):
    from app.models.inventory import Stock, StockType

    row = Stock(stock_type=StockType.PRODUCT, warehouse_id=wh.id, product_id=product.id, quantity_on_hand=qty,
                quantity_reserved=Decimal("0"), quantity_available=qty, is_blocked=False)
    db.add(row)
    await db.flush()
    return row


async def _order(db, s, n, product, customer, qty, wh=None, status="DRAFT", price=Decimal("1.00")):
    from app.models.sales import SalesOrder, SOLine, SOStatus

    so = SalesOrder(order_no=f"POVU-SO-{s}-{n}", customer_id=customer.id, order_date=date.today(),
                    requested_delivery_date=date.today() + timedelta(days=2), status=SOStatus(status),
                    warehouse_id=wh.id if wh else None)
    db.add(so)
    await db.flush()
    db.add(SOLine(so_id=so.id, line_no=1, product_id=product.id, ordered_quantity=qty, unit="PCS", unit_price=price))
    await db.flush()
    return so


async def _recipe_with_base(db, s, product, base_kg_on_hand, per_unit=Decimal("0.5")):
    """Approved recipe: `per_unit` KG POVU shampoo base per bottle; `base_kg_on_hand` KG of it in a raw warehouse."""
    from app.models.inventory import Stock, StockType
    from app.models.master import Material, MaterialType, UnitOfMeasure, Warehouse, WarehouseType
    from app.models.recipe import Recipe, RecipeItem, RecipeStatus

    base = Material(code=f"POVU-BASE-{s}", name=f"POVU shampoo base {s}", material_type=MaterialType.RAW,
                    uom=UnitOfMeasure.KG)
    raw_wh = Warehouse(code=f"POVU-RAW-{s}", name=f"POVU raw warehouse {s}", warehouse_type=WarehouseType.RAW_MATERIAL)
    recipe = Recipe(product_id=product.id, version="1", name=f"POVU shampoo recipe {s}", status=RecipeStatus.APPROVED,
                    is_active=True)
    db.add_all([base, raw_wh, recipe])
    await db.flush()
    db.add(RecipeItem(recipe_id=recipe.id, material_id=base.id, line_no=1, quantity=per_unit, unit="KG"))
    db.add(Stock(stock_type=StockType.MATERIAL, warehouse_id=raw_wh.id, material_id=base.id,
                 quantity_on_hand=base_kg_on_hand, quantity_reserved=Decimal("0"), quantity_available=base_kg_on_hand,
                 is_blocked=False))
    await db.flush()
    return recipe


async def _confirm_in_own_session(so_id):
    """One request: its own session, loads the order like the endpoint does, confirms, commits."""
    from app.db.session import AsyncSessionLocal
    from app.models.sales import SalesOrder
    from app.services import sales_service

    async with AsyncSessionLocal() as db:
        so = (await db.execute(select(SalesOrder).options(selectinload(SalesOrder.lines), selectinload(SalesOrder.customer))
                               .where(SalesOrder.id == so_id))).scalar_one()
        try:
            await sales_service.confirm_so(db, so, None)
            await db.commit()
            return "ok"
        except HTTPException as exc:
            await db.rollback()
            return exc


async def _lines(db, so_ids):
    from app.models.sales import SalesOrder, SOLine

    rows = (await db.execute(select(SalesOrder, SOLine).join(SOLine, SOLine.so_id == SalesOrder.id)
                             .where(SalesOrder.id.in_(so_ids)).execution_options(populate_existing=True))).all()
    return rows


@pytest.mark.asyncio
async def test_scenario_a_three_distributors_race_for_100_with_2000_planned_next_week():
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Stock
    from app.models.production import ProductionOrder, ProductionOrderStatus
    from app.models.sales import SOStatus
    from app.services import atp_service

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, wh = await _ctx(db, s)
        stock = await _stock(db, product, wh, Decimal("100"))
        orders = [await _order(db, s, n, product, await _customer(db, s, n), Decimal("1000"), wh) for n in range(3)]
        # 0.5 KG POVU base per bottle, 3000 KG usable: enough for 4900 bottles
        recipe = await _recipe_with_base(db, s, product, Decimal("3000"))
        next_week = datetime.now(timezone.utc) + timedelta(days=7)
        plan = ProductionOrder(order_no=f"POVU-PO-{s}", product_id=product.id, recipe_id=recipe.id,
                               planned_quantity=Decimal("2000"), uom="PCS", status=ProductionOrderStatus.PLANNED,
                               target_warehouse_id=wh.id, scheduled_start=next_week - timedelta(days=1),
                               scheduled_end=next_week)
        db.add(plan)
        await db.commit()
        ids, stock_id, wh_id, pid, plan_id = [o.id for o in orders], stock.id, wh.id, product.id, plan.id

    results = await asyncio.gather(*[_confirm_in_own_session(i) for i in ids])
    assert results == ["ok", "ok", "ok"]          # all three are accepted as orders ...

    async with AsyncSessionLocal() as db:
        st = await db.get(Stock, stock_id)
        rows = await _lines(db, ids)
        reserved = sorted(float(line.allocated_quantity) for _, line in rows)
        assert reserved == [0.0, 0.0, 100.0]       # ... but the 100 in stock is reserved once, first come first served
        assert (st.quantity_on_hand, st.quantity_reserved, st.quantity_available) == (Decimal("100.000"), Decimal("100.000"),
                                                                                       Decimal("0.000"))
        assert all(so.status == SOStatus.CONFIRMED for so, _ in rows)    # none is fully reserved: 2900 stays on backorder

        # the 2900 backorder went to production: next week's 2000 grew to 4900 (materials are enough, no capacity model)
        plan = await db.get(ProductionOrder, plan_id, populate_existing=True)
        assert plan.planned_quantity == Decimal("4900.000"), plan.planned_quantity
        assert plan.status == ProductionOrderStatus.PLANNED
        assert sorted(float(line.production_planned_qty) for _, line in rows) == [900.0, 1000.0, 1000.0]
        assert all(line.production_order_id == plan_id for _, line in rows)
        assert all("added to production order" in line.production_plan_note for _, line in rows)
        # so every order can be promised next week, earlier confirmations first
        for so, line in sorted(rows, key=lambda r: r[0].confirmed_at):
            open_qty = line.ordered_quantity - line.allocated_quantity
            p = await atp_service.promise(db, pid, open_qty, wh_id, exclude_so_id=so.id, confirmed_before=so.confirmed_at)
            assert p["promise_date"] == next_week.date().isoformat(), p
            assert p["free_now"] == 0.0

    # confirming again hands nothing twice
    async with AsyncSessionLocal() as db:
        from app.models.sales import SalesOrder
        from app.services import backorder_production_service
        so = await db.get(SalesOrder, ids[0])
        assert await backorder_production_service.plan_backorders(db, so, None) == []
        await db.rollback()


@pytest.mark.asyncio
async def test_scenario_b_ten_customers_race_for_5_with_no_supply():
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Stock
    from app.services import atp_service

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, wh = await _ctx(db, s)
        stock = await _stock(db, product, wh, Decimal("5"))
        orders = [await _order(db, s, n, product, await _customer(db, s, n), Decimal("1"), wh) for n in range(10)]
        await db.commit()
        ids, stock_id, pid, wh_id = [o.id for o in orders], stock.id, product.id, wh.id

    results = await asyncio.gather(*[_confirm_in_own_session(i) for i in ids])
    assert results == ["ok"] * 10

    async with AsyncSessionLocal() as db:   # nothing planned and no recipe: production cannot take the backorder, says why
        notes = {line.production_plan_note for _, line in await _lines(db, ids) if line.allocated_quantity == 0}
        assert notes == {"No approved active recipe for this product: production cannot be planned."}, notes

    async with AsyncSessionLocal() as db:
        st = await db.get(Stock, stock_id)
        rows = await _lines(db, ids)
        assert sum(line.allocated_quantity for _, line in rows) == Decimal("5")    # exactly the 5 in stock, never more
        assert sorted(so.status.value for so, _ in rows) == ["ALLOCATED"] * 5 + ["CONFIRMED"] * 5
        assert (st.quantity_reserved, st.quantity_available) == (Decimal("5.000"), Decimal("0.000"))
        waiting = [so for so, line in rows if line.allocated_quantity == 0]
        p = await atp_service.promise(db, pid, Decimal("1"), wh_id, exclude_so_id=waiting[0].id,
                                      confirmed_before=waiting[0].confirmed_at)
        assert p["promise_date"] is None and p["supply"] == []
        assert "Not coverable" in p["note"]


@pytest.mark.asyncio
async def test_shipment_cannot_take_stock_reserved_for_another_order():
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Stock
    from app.models.sales import Shipment, ShipmentLine, ShipmentStatus, SOLine
    from app.services import sales_service

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, wh = await _ctx(db, s)
        stock = await _stock(db, product, wh, Decimal("10"))
        reserved_so = await _order(db, s, 1, product, await _customer(db, s, 1), Decimal("8"), status="CONFIRMED")
        other_so = await _order(db, s, 2, product, await _customer(db, s, 2), Decimal("5"), status="CONFIRMED")
        await db.commit()
        await sales_service.allocate_so(db, reserved_so, wh.id, uuid4())
        await db.commit()
        other_line = (await db.execute(select(SOLine).where(SOLine.so_id == other_so.id))).scalar_one()
        ship = Shipment(shipment_no=f"POVU-SH-{s}", so_id=other_so.id, warehouse_id=wh.id, status=ShipmentStatus.PENDING,
                        scheduled_date=date.today())
        db.add(ship)
        await db.flush()
        db.add(ShipmentLine(shipment_id=ship.id, so_line_id=other_line.id, product_id=product.id, quantity=Decimal("5"),
                            unit="PCS"))
        await db.commit()
        ship_id, stock_id = ship.id, stock.id

    async with AsyncSessionLocal() as db:
        sh = await db.get(Shipment, ship_id)
        with pytest.raises(HTTPException) as refused:
            await sales_service.dispatch_shipment(db, sh, date.today(), None)
        assert refused.value.status_code == 422
        assert refused.value.detail["error"] == "STOCK_RESERVED_FOR_OTHER_ORDERS"
        await db.rollback()
        st = await db.get(Stock, stock_id)
        assert (st.quantity_on_hand, st.quantity_reserved) == (Decimal("10.000"), Decimal("8.000"))   # untouched

        # 2 free units can ship from the unreserved order; the other order's 8 stay reserved
        sh_line = (await db.execute(select(ShipmentLine).where(ShipmentLine.shipment_id == ship_id))).scalar_one()
        sh_line.quantity = Decimal("2")
        await db.commit()
        sh = await db.get(Shipment, ship_id)
        await sales_service.dispatch_shipment(db, sh, date.today(), None)
        await db.commit()
        st = await db.get(Stock, stock_id, populate_existing=True)
        assert (st.quantity_on_hand, st.quantity_reserved, st.quantity_available) == (Decimal("8.000"), Decimal("8.000"),
                                                                                       Decimal("0.000"))


@pytest.mark.asyncio
async def test_shipment_cannot_exceed_what_the_order_still_has_to_ship():
    from app.db.session import AsyncSessionLocal
    from app.models.sales import SalesOrder, Shipment, ShipmentLine, ShipmentStatus, SOLine
    from app.services import sales_service

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, wh = await _ctx(db, s)
        so = await _order(db, s, 1, product, await _customer(db, s, 1), Decimal("10"), status="CONFIRMED")
        line = (await db.execute(select(SOLine).where(SOLine.so_id == so.id))).scalar_one()
        open_ship = Shipment(shipment_no=f"POVU-SH1-{s}", so_id=so.id, warehouse_id=wh.id, status=ShipmentStatus.PENDING,
                             scheduled_date=date.today())
        db.add(open_ship)
        await db.flush()
        db.add(ShipmentLine(shipment_id=open_ship.id, so_line_id=line.id, product_id=product.id, quantity=Decimal("6"),
                            unit="PCS"))
        await db.commit()
        so_id, line_id, pid = so.id, line.id, product.id

        with pytest.raises(HTTPException) as over:
            await sales_service.check_shipment_lines(db, await db.get(SalesOrder, so_id), [{"so_line_id": None, "product_id": product.id,
                                                               "quantity": Decimal("5")}])
        assert over.value.detail["error"] == "OVER_SHIPMENT"           # 10 ordered, 6 already on an open shipment
        await db.rollback()
        ok = [{"so_line_id": None, "product_id": pid, "quantity": Decimal("4")}]
        await sales_service.check_shipment_lines(db, await db.get(SalesOrder, so_id), ok)
        assert ok[0]["so_line_id"] == line_id                          # matched to the order line
        await db.rollback()
        with pytest.raises(HTTPException):
            await sales_service.check_shipment_lines(db, await db.get(SalesOrder, so_id), [{"so_line_id": None, "product_id": uuid4(),
                                                                                            "quantity": Decimal("1")}])
        await db.rollback()


@pytest.mark.asyncio
async def test_partial_allocation_keeps_backorder_and_cancel_releases_it():
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Stock
    from app.models.sales import SalesOrder, SOLine, SOStatus
    from app.services import sales_service

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, wh = await _ctx(db, s)
        stock = await _stock(db, product, wh, Decimal("30"))
        so = await _order(db, s, 1, product, await _customer(db, s, 1), Decimal("50"), status="CONFIRMED")
        await db.commit()
        so_id, wh_id, stock_id = so.id, wh.id, stock.id
        with pytest.raises(HTTPException):                                     # default stays all-or-nothing
            await sales_service.allocate_so(db, so, wh_id, uuid4())
        await db.rollback()
        so = await db.get(SalesOrder, so_id)
        await sales_service.allocate_so(db, so, wh_id, uuid4(), allow_partial=True)
        await db.commit()
        line = (await db.execute(select(SOLine).where(SOLine.so_id == so_id))).scalar_one()
        line_id = line.id
        st = await db.get(Stock, stock_id)
        assert line.allocated_quantity == Decimal("30.000") and so.status == SOStatus.CONFIRMED   # 20 on backorder
        assert (st.quantity_reserved, st.quantity_available) == (Decimal("30.000"), Decimal("0.000"))

        st.quantity_on_hand += Decimal("25")                                   # goods received
        await db.commit()
        so = await db.get(SalesOrder, so_id)
        await sales_service.allocate_so(db, so, wh_id, uuid4(), allow_partial=True)   # tops up the backorder
        await db.commit()
        line = await db.get(SOLine, line_id, populate_existing=True)
        assert line.allocated_quantity == Decimal("50.000") and so.status == SOStatus.ALLOCATED

        so = await db.get(SalesOrder, so_id)
        await sales_service.cancel_so(db, so)
        await db.commit()
        st = await db.get(Stock, stock_id, populate_existing=True)
        assert (st.quantity_reserved, st.quantity_available) == (Decimal("0.000"), Decimal("55.000"))


@pytest.mark.asyncio
async def test_two_confirms_of_one_customer_cannot_both_use_the_same_credit():
    from app.db.session import AsyncSessionLocal
    from app.models.sales import SalesOrder, SOStatus

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, wh = await _ctx(db, s)
        cust = await _customer(db, s, 1, credit_limit=Decimal("100"))
        a = await _order(db, s, 1, product, cust, Decimal("1"), price=Decimal("60"))
        b = await _order(db, s, 2, product, cust, Decimal("1"), price=Decimal("60"))
        await db.commit()
        ids = [a.id, b.id]

    results = await asyncio.gather(*[_confirm_in_own_session(i) for i in ids])
    assert sorted(type(r).__name__ for r in results) == ["HTTPException", "str"]
    refused = next(r for r in results if isinstance(r, HTTPException))
    assert "Credit limit exceeded" in str(refused.detail)
    async with AsyncSessionLocal() as db:
        statuses = sorted([(await db.get(SalesOrder, i)).status.value for i in ids])
        assert statuses == [SOStatus.CONFIRMED.value, SOStatus.DRAFT.value]


@pytest.mark.asyncio
async def test_two_van_sales_cannot_sell_more_than_the_van_holds():
    from app.db.session import AsyncSessionLocal
    from app.models.van_sales import Van, VanStock
    from app.schemas.van_sales import TxnCreate, TxnLineCreate
    from app.services import van_sales_service as vs

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, _wh = await _ctx(db, s)
        cust = await _customer(db, s, 1)
        van = Van(van_code=f"POVU-VAN-{s}", status="ACTIVE")
        db.add(van)
        await db.flush()
        db.add(VanStock(van_id=van.id, item_id=product.id, quantity=Decimal("5"), uom="PCS"))
        await db.commit()
        van_id, pid, cid = van.id, product.id, cust.id

    async def sell(n):
        async with AsyncSessionLocal() as db:
            v = await db.get(Van, van_id)
            payload = TxnCreate(customer_id=cid, txn_datetime=datetime.now(timezone.utc), offline_id=f"povu-{s}-{n}",
                                lines=[TxnLineCreate(item_id=pid, quantity=Decimal("3"), unit_price=Decimal("2"))])
            try:
                await vs.create_transaction(db, v, payload, None)
                return "ok"
            except vs.VanStockShortage as exc:
                await db.rollback()
                return exc

    results = await asyncio.gather(sell(1), sell(2))
    assert sorted(type(r).__name__ for r in results) == ["VanStockShortage", "str"]
    async with AsyncSessionLocal() as db:
        left = (await db.execute(select(VanStock.quantity).where(VanStock.van_id == van_id))).scalar_one()
        assert left == Decimal("2.000")             # 5 - 3; the second sale of 3 was refused, not clamped to zero


async def _planned(db, s, product, wh, recipe, qty, days=7, status="PLANNED"):
    from app.models.production import ProductionOrder, ProductionOrderStatus

    end = datetime.now(timezone.utc) + timedelta(days=days)
    po = ProductionOrder(order_no=f"POVU-PO-{s}-{uuid4().hex[:4]}", product_id=product.id, recipe_id=recipe.id,
                         planned_quantity=qty, uom="PCS", status=ProductionOrderStatus(status), target_warehouse_id=wh.id,
                         scheduled_start=end - timedelta(days=1), scheduled_end=end)
    db.add(po)
    await db.flush()
    return po


@pytest.mark.asyncio
async def test_backorder_is_not_added_to_production_when_materials_are_short():
    from app.db.session import AsyncSessionLocal
    from app.models.production import ProductionOrder

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, wh = await _ctx(db, s)
        await _stock(db, product, wh, Decimal("100"))
        recipe = await _recipe_with_base(db, s, product, Decimal("1200"))      # 2000 + 900 bottles need 1450 KG
        plan = await _planned(db, s, product, wh, recipe, Decimal("2000"))
        so = await _order(db, s, 1, product, await _customer(db, s, 1), Decimal("1000"), wh)
        await db.commit()
        so_id, plan_id = so.id, plan.id

    assert await _confirm_in_own_session(so_id) == "ok"     # the order is still accepted
    async with AsyncSessionLocal() as db:
        plan = await db.get(ProductionOrder, plan_id)
        (_, line), = await _lines(db, [so_id])
        assert plan.planned_quantity == Decimal("2000.000")                    # plan unchanged
        assert line.allocated_quantity == Decimal("100.000") and line.production_planned_qty == 0
        assert line.production_plan_note.startswith("Material POVU shampoo base") and "is short: 1450.000 KG" in \
            line.production_plan_note, line.production_plan_note


@pytest.mark.asyncio
async def test_backorder_makes_a_new_production_order_unless_the_work_center_is_full():
    from app.db.session import AsyncSessionLocal
    from app.models.master import Product, ProductCategory, UnitOfMeasure
    from app.models.production import ProductionOrder, ProductionOrderStatus
    from app.models.production_advanced import Routing, RoutingStep, WorkCenter

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, wh = await _ctx(db, s)
        recipe = await _recipe_with_base(db, s, product, Decimal("5000"))
        line_wc = WorkCenter(work_center_id=f"POVU-FILL-{s}", name=f"POVU filler {s}", capacity=Decimal("100"))
        other = Product(sku=f"POVU-SH04-{s}", name=f"POVU Shampoo 0.4 L {s}", category=ProductCategory.OTHER,
                        uom=UnitOfMeasure.PCS)
        db.add_all([line_wc, other])
        await db.flush()
        for p in (product, other):
            r = Routing(routing_id=f"POVU-RT-{p.sku}", product_id=p.id, is_active=True)
            db.add(r)
            await db.flush()
            db.add(RoutingStep(routing_id=r.id, step_number=1, operation="Filling", work_center_id=line_wc.id))
        await db.flush()
        free_so = await _order(db, s, 1, product, await _customer(db, s, 1), Decimal("300"), wh)
        await db.commit()
        free_id, other_id, recipe_id = free_so.id, other.id, recipe.id

    # filler free: a new PLANNED order of 300 is made (3 h at 100/h fits the first shift)
    assert await _confirm_in_own_session(free_id) == "ok"
    async with AsyncSessionLocal() as db:
        (_, line), = await _lines(db, [free_id])
        po = await db.get(ProductionOrder, line.production_order_id)
        assert (po.planned_quantity, po.status, po.recipe_id) == (Decimal("300.000"), ProductionOrderStatus.PLANNED, recipe_id)
        assert line.production_planned_qty == Decimal("300.000")
        # now fill the filler: a released 0.4 L run of 3000 (30 h) over the same window
        db.add(ProductionOrder(order_no=f"POVU-PO-OTHER-{s}", product_id=other_id, recipe_id=recipe_id,
                               planned_quantity=Decimal("3000"), uom="PCS", status=ProductionOrderStatus.RELEASED,
                               target_warehouse_id=po.target_warehouse_id, scheduled_start=po.scheduled_start - timedelta(hours=2),
                               scheduled_end=po.scheduled_end + timedelta(hours=2)))
        product = await db.get(Product, po.product_id)
        from app.models.master import Warehouse
        wh = await db.get(Warehouse, po.target_warehouse_id)
        full_so = await _order(db, s, 2, product, await _customer(db, s, 2), Decimal("200"), wh)
        await db.commit()
        full_id, first_po_id = full_so.id, po.id

    assert await _confirm_in_own_session(full_id) == "ok"
    async with AsyncSessionLocal() as db:
        (_, line), = await _lines(db, [full_id])
        po = await db.get(ProductionOrder, first_po_id, populate_existing=True)
        assert po.planned_quantity == Decimal("300.000")                       # not grown
        assert line.production_planned_qty == 0
        assert line.production_plan_note.startswith("Capacity is short: Work center POVU filler"), line.production_plan_note


@pytest.mark.asyncio
async def test_cancelled_order_takes_its_backorder_back_out_of_production():
    from app.db.session import AsyncSessionLocal
    from app.models.production import ProductionOrder
    from app.models.sales import SalesOrder
    from app.services import sales_service

    s = uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        product, wh = await _ctx(db, s)
        recipe = await _recipe_with_base(db, s, product, Decimal("5000"))
        plan = await _planned(db, s, product, wh, recipe, Decimal("2000"))
        so = await _order(db, s, 1, product, await _customer(db, s, 1), Decimal("1000"), wh)
        await db.commit()
        so_id, plan_id = so.id, plan.id

    assert await _confirm_in_own_session(so_id) == "ok"
    async with AsyncSessionLocal() as db:
        assert (await db.get(ProductionOrder, plan_id)).planned_quantity == Decimal("3000.000")
        so = await db.get(SalesOrder, so_id)
        await sales_service.cancel_so(db, so)
        await db.commit()
    async with AsyncSessionLocal() as db:
        plan = await db.get(ProductionOrder, plan_id)
        (_, line), = await _lines(db, [so_id])
        assert plan.planned_quantity == Decimal("2000.000")
        assert line.production_planned_qty == 0 and "taken back out" in line.production_plan_note
