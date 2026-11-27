"""M52.S01.T016 review fixes for COGS / FIFO layers / sales returns (DB part needs M52_DB=1).

M3  concurrent FIFO consumption is serialised (row-locked layers): no lost decrement.
L1  COGS books exactly the consumed value; a shortfall is costed (other warehouse's layers, then standard cost) and flagged;
    partial finished-goods receipts are costed per receipted quantity.
L2  a return credits the invoice of the shipment its lot went out on; per-line rounding never makes a final partial return
    exceed what is outstanding; credit notes touch no cash transaction / payment-channel report.
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _guard_db():
    from app.db.session import engine
    assert engine.url.host in {"127.0.0.1", "localhost", "::1"} and engine.url.password is None
    assert engine.url.port != 5432, "never the dev database"


async def _user(db):
    from app.models.user import User
    tag = uuid.uuid4().hex
    u = User(email=f"m52t16-{tag[:10]}@example.com", username=f"m52t16{tag}", full_name="POVU t16", hashed_password="x")
    db.add(u)
    await db.flush()
    return u.id


async def _open_period(db):
    from app.models.finance import AccountingPeriod, PeriodStatus
    today = date.today()
    if not await db.scalar(select(AccountingPeriod.id).where(AccountingPeriod.period_ym == today.strftime("%Y-%m"))):
        db.add(AccountingPeriod(period_ym=today.strftime("%Y-%m"), period_start=today.replace(day=1),
                                period_end=(today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1),
                                status=PeriodStatus.OPEN, notes="Synthetic M52 period."))


async def _product_wh(db, s, std="5"):
    from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    p = Product(sku=f"POVU-SOAP-250-{s}", name=f"POVU Bar Soap 250 g {s}", category=ProductCategory.HOUSEHOLD,
                uom=UnitOfMeasure.PCS, selling_price=Decimal("100"), standard_cost=Decimal(std))
    w1 = Warehouse(code=f"M52T16-A-{s}", name=f"POVU FG A {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
    w2 = Warehouse(code=f"M52T16-B-{s}", name=f"POVU FG B {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
    db.add_all([p, w1, w2])
    await db.flush()
    return p, w1, w2


async def _layer(db, product, wh, qty, unit, on=None):
    from app.models.inventory import StockType
    from app.services.inventory_service import create_cost_layer
    return await create_cost_layer(db, stock_type=StockType.PRODUCT, product_id=product.id, material_id=None, lot_id=None,
                                   warehouse_id=wh.id, movement_id=None, receipt_date=on or date.today(), qty=Decimal(qty),
                                   unit_cost=Decimal(unit))


async def _order(db, s, product, wh, user_id, tag):
    from app.models.sales import Customer, SalesOrder, SOLine, SOStatus
    cust = Customer(code=f"M52T16-C-{tag}-{s}", name=f"Duka {tag} {s}", email=f"t16-{tag}-{s}@example.com", currency="KES")
    db.add(cust)
    await db.flush()
    so = SalesOrder(order_no=f"M52T16-SO-{tag}-{s}", customer_id=cust.id, order_date=date.today(),
                    requested_delivery_date=date.today(), status=SOStatus.CONFIRMED, currency="KES")
    db.add(so)
    await db.flush()
    line = SOLine(so_id=so.id, line_no=1, product_id=product.id, ordered_quantity=Decimal("100"), unit="PCS",
                  unit_price=Decimal("100"), discount_pct=Decimal("0"), tax_rate=Decimal("0.16"))
    db.add(line)
    await db.flush()
    return cust, so, line


async def _journal_lines(db, source_event, source_id):
    from app.models.finance import JournalEntry, JournalLine
    je = (await db.execute(select(JournalEntry).where(JournalEntry.source_event == source_event,
                                                      JournalEntry.source_id == source_id))).scalars().all()
    assert len(je) == 1
    rows = (await db.execute(select(JournalLine.account_id, JournalLine.debit, JournalLine.credit)
                             .where(JournalLine.entry_id == je[0].id))).all()
    assert sum(r[1] for r in rows) == sum(r[2] for r in rows) > 0              # balanced
    return je[0], {r[0]: (r[1], r[2]) for r in rows}


@DB
@pytest.mark.asyncio
async def test_m3_concurrent_fifo_consumption_loses_no_decrement():
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import CostLayer, StockType
    from app.services.inventory_service import consume_fifo_value

    _guard_db()
    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        p, w1, _ = await _product_wh(db, s)
        await _layer(db, p, w1, 10, "1", date.today() - timedelta(days=2))
        await _layer(db, p, w1, 10, "2", date.today() - timedelta(days=1))
        await db.commit()
        pid, wid = p.id, w1.id
    gate = asyncio.Event()

    async def take(qty):
        async with AsyncSessionLocal() as db:
            await gate.wait()
            out = await consume_fifo_value(db, stock_type=StockType.PRODUCT, product_id=pid, material_id=None,
                                           warehouse_id=wid, qty_to_consume=Decimal(qty))
            await asyncio.sleep(0.3)                  # hold the row locks while the other session tries to read the layers
            await db.commit()
            return out
    tasks = [asyncio.create_task(take(6)), asyncio.create_task(take(6))]
    await asyncio.sleep(0.2)
    gate.set()
    r1, r2 = await asyncio.gather(*tasks)
    assert r1[0] == r2[0] == Decimal("6")
    assert r1[1] + r2[1] == Decimal("14")             # 10 x 1 + 2 x 2 between them, each unit costed once
    async with AsyncSessionLocal() as db:
        rem = (await db.execute(select(func.sum(CostLayer.qty_remaining)).where(CostLayer.product_id == pid))).scalar_one()
        assert rem == Decimal("8")                    # 20 - 12: nothing lost, nothing taken twice


@DB
@pytest.mark.asyncio
async def test_l1_cogs_books_exactly_consumed_value_and_flags_the_shortfall():
    from app.db.session import AsyncSessionLocal
    from app.models.finance import AccountingPostingRule, AccountType, ChartOfAccount, JournalEntry
    from app.models.inventory import CostLayer
    from app.models.sales import Shipment, ShipmentLine, ShipmentStatus, SOLine
    from app.services import sales_service

    _guard_db()
    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        uid = await _user(db)
        await _open_period(db)
        p, wa, wb = await _product_wh(db, s, std="5")
        cogs = ChartOfAccount(code=f"T16CG{s}", name="POVU COGS", account_type=AccountType.EXPENSE, currency="KES")
        fg = ChartOfAccount(code=f"T16FG{s}", name="POVU FG", account_type=AccountType.ASSET, currency="KES")
        db.add_all([cogs, fg])
        await db.flush()
        db.add(AccountingPostingRule(source_module="sales", source_event="SALES_COGS", rule_name=f"t16 cogs {s}",
                                     debit_account_id=cogs.id, credit_account_id=fg.id, priority=-int(time.time()), is_active=True))
        _, so, line = await _order(db, s, p, wa, uid, "cogs")
        await _layer(db, p, wa, 4, "1", date.today() - timedelta(days=2))        # shipping warehouse: 4 pcs at 1
        await _layer(db, p, wb, 3, "2", date.today() - timedelta(days=1))        # moved here by transfer: 3 pcs at 2
        sh = Shipment(shipment_no=f"M52T16-SH-{s}", so_id=so.id, warehouse_id=wa.id, status=ShipmentStatus.DISPATCHED,
                      scheduled_date=date.today())
        db.add(sh)
        await db.flush()
        db.add(ShipmentLine(shipment_id=sh.id, so_line_id=line.id, product_id=p.id, quantity=Decimal("10"), unit="PCS"))
        await db.commit()
        sh_id, line_id, cogs_id, fg_id, pid = sh.id, line.id, cogs.id, fg.id, p.id

        je = await sales_service._post_cogs_to_gl(db, await db.get(Shipment, sh_id), uid)
        await db.commit()
        # 4 x 1 (own layers) + 3 x 2 (other warehouse) + 3 x 5 (standard cost) = 25, exactly what is credited to FG
        _, lines = await _journal_lines(db, "SALES_COGS", sh_id)
        assert lines == {cogs_id: (Decimal("25.0000"), Decimal("0.0000")), fg_id: (Decimal("0.0000"), Decimal("25.0000"))}
        je = (await db.execute(select(JournalEntry).where(JournalEntry.source_event == "SALES_COGS", JournalEntry.source_id == sh_id))).scalar_one()
        assert "[estimated" in je.description and "standard cost" in je.description      # the estimate is flagged on the journal
        assert (await db.get(SOLine, line_id)).cost_price == Decimal("2.5000")
        assert (await db.execute(select(func.sum(CostLayer.qty_remaining)).where(CostLayer.product_id == pid))).scalar_one() == ZERO_
        again = await sales_service._post_cogs_to_gl(db, await db.get(Shipment, sh_id), uid)       # replay: nothing more
        assert again.id == je.id and (await db.execute(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.source_event == "SALES_COGS", JournalEntry.source_id == sh_id))).scalar_one() == 1


ZERO_ = Decimal("0")


@DB
@pytest.mark.asyncio
async def test_l1_partial_finished_goods_receipts_are_costed_per_receipted_quantity():
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import CostLayer, MovementType, StockMovement, StockType
    from app.services.production_ledger_service import _create_fg_cost_layer

    _guard_db()
    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        uid = await _user(db)
        p, wa, _ = await _product_wh(db, s)
        order = SimpleNamespace(order_no=f"M52T16-MO-{s}", product_id=p.id)

        async def receipt(qty):
            mv = StockMovement(reference_number=order.order_no, movement_type=MovementType.RECEIPT, stock_type=StockType.PRODUCT,
                               movement_date=date.today(), product_id=p.id, destination_warehouse_id=wa.id,
                               quantity=Decimal(qty), created_by_id=uid)
            db.add(mv)
            await db.flush()
            return mv
        m1 = await receipt(30)
        await _create_fg_cost_layer(db, order, Decimal("30"))             # 30 pcs received for a value of 30 so far
        m2 = await receipt(20)
        await _create_fg_cost_layer(db, order, Decimal("60"))             # 20 more pcs; cumulative value now 60
        await _create_fg_cost_layer(db, order, Decimal("60"))             # replay: no new layer
        layers = {l.movement_id: l for l in (await db.execute(select(CostLayer).where(CostLayer.product_id == p.id))).scalars()}
        assert len(layers) == 2
        assert (layers[m1.id].qty_received, layers[m1.id].unit_cost) == (Decimal("30"), Decimal("1"))
        assert (layers[m2.id].qty_received, layers[m2.id].unit_cost) == (Decimal("20"), Decimal("1.5"))
        assert sum(l.qty_received * l.unit_cost for l in layers.values()) == Decimal("60")     # layers == issued value


@DB
@pytest.mark.asyncio
async def test_l2_returns_credit_the_right_invoice_within_a_cent_and_touch_no_cash_report():
    from app.api.v1.endpoints import returns_mgmt as returns_api
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Lot
    from app.models.finance import CashTransaction
    from app.models.returns_mgmt import ReturnCondition, ReturnLine, ReturnOrder, ReturnReason, ReturnStatus
    from app.models.sales import (Invoice, InvoiceLine, InvoiceStatus, Payment, Shipment, ShipmentLine, ShipmentStatus)
    from app.services import finance_service
    from app.services.sales_return_service import process_approved_return

    _guard_db()
    s = uuid.uuid4().hex[:8]
    today = date.today()
    async with AsyncSessionLocal() as db:
        uid = await _user(db)
        await _open_period(db)
        p, wa, _ = await _product_wh(db, s)
        cust, so, _ = await _order(db, s, p, wa, uid, "ret")
        lots = [Lot(lot_number=f"POVU-SOAP-L{i}-{s}", product_id=p.id) for i in (1, 2)]
        db.add_all(lots)
        await db.flush()
        invs, ships = [], []
        for i, (lot, qty, price) in enumerate(zip(lots, ("5", "3"), ("10.00", "10.05"))):
            sh = Shipment(shipment_no=f"M52T16-RSH{i}-{s}", so_id=so.id, warehouse_id=wa.id, status=ShipmentStatus.DELIVERED,
                          scheduled_date=today)
            db.add(sh)
            await db.flush()
            db.add(ShipmentLine(shipment_id=sh.id, product_id=p.id, lot_id=lot.id, quantity=Decimal(qty), unit="PCS"))
            q, pr = Decimal(qty), Decimal(price)
            net = (q * pr).quantize(Decimal("0.01"))
            tax = (net * Decimal("0.16")).quantize(Decimal("0.01"))
            inv = Invoice(invoice_no=f"M52T16-INV{i}-{s}", so_id=so.id, shipment_id=sh.id, customer_id=cust.id,
                          invoice_date=today - timedelta(days=5 - i), due_date=today + timedelta(days=20), status=InvoiceStatus.ISSUED,
                          currency="KES", subtotal=net, tax_amount=tax, total_amount=net + tax, paid_amount=Decimal("0"))
            db.add(inv)
            await db.flush()
            db.add(InvoiceLine(invoice_id=inv.id, product_id=p.id, quantity=q, unit="PCS", unit_price=pr,
                               discount_pct=Decimal("0"), tax_rate=Decimal("0.16"), line_total=net + tax))
            invs.append(inv.id)
            ships.append(sh.id)
        await db.commit()
        lot2, tot2 = lots[1].id, Decimal("30.15") + Decimal("4.82")             # invoice 2: 3 x 10.05 + 4.82 VAT = 34.97
        today_s = today

        async def ret(n, qty, lot_id):
            r = ReturnOrder(return_no=f"M52T16-RET{n}-{s}", original_so_id=so.id, customer_id=cust.id, return_date=today_s,
                            reason=ReturnReason.OTHER, status=ReturnStatus.APPROVED, created_by_id=uid)
            db.add(r)
            await db.flush()
            db.add(ReturnLine(return_id=r.id, product_id=p.id, lot_id=lot_id, quantity=Decimal(qty), unit="PCS",
                              unit_price=Decimal("10.05"), return_reason=ReturnReason.OTHER, condition=ReturnCondition.RESALEABLE))
            await db.commit()
            return r.id

        async def go(rid):
            r = (await db.execute(select(ReturnOrder).where(ReturnOrder.id == rid).execution_options(populate_existing=True))).scalar_one()
            await db.refresh(r, ["lines"])
            return await process_approved_return(db, r, uid)

        cash_before = (await db.execute(select(func.count()).select_from(CashTransaction))).scalar_one()
        channels_before = [(r.channel, r.total_amount) for r in await finance_service.payment_channel_breakdown(
            db, today - timedelta(days=30), today + timedelta(days=1))]
        # the lot went out on invoice 2 (the newer one): it is credited although invoice 1 is older and also has a balance
        for n in (1, 2, 3):
            await go(await ret(n, 1, lot2))
            await db.commit()
        i1, i2 = await db.get(Invoice, invs[0]), await db.get(Invoice, invs[1])
        await db.refresh(i1)
        await db.refresh(i2)
        assert i1.paid_amount == Decimal("0") and i1.status == InvoiceStatus.ISSUED
        # 3 x (10.05 + 1.61) = 34.98 would be 0.01 above the invoice (34.97): the last credit is trimmed, invoice is cleared
        assert i2.total_amount == tot2 and i2.paid_amount == tot2 and i2.status == InvoiceStatus.PAID
        pays = (await db.execute(select(Payment.amount).where(Payment.invoice_id == invs[1], Payment.method == "credit_note")
                                 .order_by(Payment.created_at))).scalars().all()
        assert sorted(pays) == [Decimal("11.6500"), Decimal("11.6600"), Decimal("11.6600")]
        # without a lot, the oldest invoice that still has a balance is credited, deterministically (invoice 1)
        await go(await ret(4, 1, None))
        await db.commit()
        i1 = await db.get(Invoice, invs[0])
        await db.refresh(i1)
        assert i1.paid_amount == Decimal("11.60") and i1.status == InvoiceStatus.PARTIALLY_PAID       # 10.00 + 1.60 VAT
        # credit notes are not cash: no cash transaction, payment-channel report unchanged
        assert (await db.execute(select(func.count()).select_from(CashTransaction))).scalar_one() == cash_before
        assert [(r.channel, r.total_amount) for r in await finance_service.payment_channel_breakdown(
            db, today - timedelta(days=30), today + timedelta(days=1))] == channels_before
