"""Van day end on a disposable PostgreSQL (owner design 2026-12-07): loading takes stock out of the van's warehouse; street
buyers are one cash customer; M-Pesa push names the van; at day end the driver counts stock and cash, sold = loaded -
remaining, cash due = sales - returns - M-Pesa - credit; approval puts the counted stock back in the warehouse and books
one journal: cash, M-Pesa, receivables / revenue, VAT; cost of goods sold; missing stock; the driver's cash shortage."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_van_day_end_stock_cash_and_ledger(monkeypatch):
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.finance import AccountingPostingRule, AccountType, ChartOfAccount, JournalEntry, JournalLine
    from app.models.inventory import Stock, StockType
    from app.models.master import Product, ProductCategory, Warehouse, WarehouseType
    from app.models.sales import Customer
    from app.models.user import User
    from app.models.van_sales import Van, VanStock
    from app.services import moto_sales_service as moto

    s = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        mgr = User(email=f"vm-{s}@example.com", username=f"vm{s}", full_name="POVU van manager", hashed_password="x")
        wh = Warehouse(code=f"WH-VAN-{s}", name="POVU depot", warehouse_type=WarehouseType.FINISHED_GOODS, is_active=True)
        soap = Product(sku=f"POVU-DISH-500-{s}", name="POVU Safi dish soap 500 ml", category=ProductCategory.HOUSEHOLD,
                       selling_price=Decimal("100"), standard_cost=Decimal("40"))
        duka = Customer(code=f"DUKA-{s}", name=f"Duka Moja {s}", currency="KES")
        acc = {k: ChartOfAccount(code=f"V{k[:3].upper()}{s}", name=k, account_type=t, currency="KES") for k, t in (
            ("cash", AccountType.ASSET), ("mpesa", AccountType.ASSET), ("ar", AccountType.ASSET), ("stock", AccountType.ASSET),
            ("rev", AccountType.REVENUE), ("vat", AccountType.LIABILITY), ("cogs", AccountType.EXPENSE), ("shrink", AccountType.EXPENSE),
            ("driver", AccountType.LIABILITY))}
        db.add_all([mgr, wh, soap, duka, *acc.values()])
        await db.flush()
        van = Van(van_code=f"V{s}", driver_id=mgr.id)
        db.add_all([van, Stock(stock_type=StockType.PRODUCT, warehouse_id=wh.id, product_id=soap.id, quantity_on_hand=Decimal("50"),
                               quantity_available=Decimal("50"), quantity_reserved=Decimal("0"))])
        await db.execute(text("UPDATE accounting_posting_rules SET is_active = false WHERE source_module = 'van_sales'"))
        for ev, d, c, t, cl in (("VAN_DAY_END", "cash", "rev", "vat", "mpesa"), ("VAN_CREDIT_SALES", "ar", None, None, None),
                                ("VAN_COGS", "cogs", "stock", None, None), ("VAN_STOCK_SHORTAGE", "shrink", "stock", None, None),
                                ("VAN_CASH_DIFFERENCE", "driver", None, None, None)):
            db.add(AccountingPostingRule(source_module="van_sales", source_event=ev, rule_name=f"{ev} {s}", priority=1, is_active=True,
                                         debit_account_id=acc[d].id, credit_account_id=acc[c].id if c else None,
                                         tax_account_id=acc[t].id if t else None, clearing_account_id=acc[cl].id if cl else None))
        await db.commit()
        ids = SimpleNamespace(mgr=mgr.id, wh=wh.id, soap=soap.id, duka=duka.id, van=van.id, acc={k: a.id for k, a in acc.items()})

    staff = SimpleNamespace(id=ids.mgr, is_superuser=True, is_active=True, access_scopes=[], roles=[], username=f"vm{s}",
                            email=f"vm-{s}@example.com", full_name="POVU van manager")
    app.dependency_overrides[get_current_user] = lambda: staff
    V, now = "/api/v1/van-sales", datetime.now(timezone.utc).isoformat()

    async def on_hand(db):
        return (await db.execute(select(Stock.quantity_on_hand).where(Stock.warehouse_id == ids.wh, Stock.product_id == ids.soap))).scalar_one()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            load = {"lines": [{"item_id": str(ids.soap), "quantity": 20}]}
            assert (await c.post(f"{V}/vans/{ids.van}/stock/load", json=load)).status_code == 409        # no home warehouse
            async with AsyncSessionLocal() as db:
                (await db.get(Van, ids.van)).warehouse_id = ids.wh
                await db.commit()
            assert (await c.post(f"{V}/vans/{ids.van}/stock/load", json=load)).status_code == 201
            assert (await c.post(f"{V}/vans/{ids.van}/stock/load", json={"lines": [{"item_id": str(ids.soap), "quantity": 31}]})).status_code == 422
            async with AsyncSessionLocal() as db:
                assert await on_hand(db) == 30                                                      # day start: 20 left the depot

            pick = (await c.get(f"{V}/vans/{ids.van}/pick/customer")).json()
            assert pick[0]["sub"] == "CASH-STREET"                                                   # street buyers: one cash customer, first
            cash_id = pick[0]["id"]
            line = lambda q, tax=0: {"item_id": str(ids.soap), "quantity": q, "unit_price": 100, "tax_pct": tax}   # noqa: E731
            street = (await c.post(f"{V}/vans/{ids.van}/transactions", json={"customer_id": cash_id, "txn_datetime": now, "lines": [line(5, 16)]})).json()
            assert Decimal(street["total_amount"]) == 580
            assert (await c.post(f"{V}/transactions/{street['id']}/payments", json={"method": "MPESA", "amount": 200, "collected_at": now})).status_code == 201
            shop = (await c.post(f"{V}/vans/{ids.van}/transactions", json={"customer_id": str(ids.duka), "txn_datetime": now, "lines": [line(2)]})).json()
            assert Decimal(shop["total_amount"]) == 200                                              # on account: credit, not cash

            seen = {}

            async def stk(phone, amount, reference, description="Payment"):
                seen.update(reference=reference, description=description)
                return "ws_CO_1", "mr_1", {}
            monkeypatch.setattr(moto._daraja, "_stk_push_request", stk)
            async with AsyncSessionLocal() as db:
                await moto.initiate_stk_push(db, uuid.UUID(street["id"]), "254700000001", Decimal("10"))
            assert seen["reference"] == f"V{s}" and seen["description"] == street["txn_no"][-13:]   # M-Pesa names the van

            # day end: 13 on the books, 12 counted (1 missing); cash due 580 - 200 M-Pesa = 380, 350 handed in (30 short)
            bad = {"route_date": str(datetime.now(ZoneInfo("Africa/Nairobi")).date()), "closing_stock": {str(uuid.uuid4()): 1}}
            assert (await c.post(f"{V}/vans/{ids.van}/reconciliations", json=bad)).status_code == 422
            r = (await c.post(f"{V}/vans/{ids.van}/reconciliations", json={"route_date": str(datetime.now(ZoneInfo("Africa/Nairobi")).date()),
                 "closing_stock": {str(ids.soap): 12}, "cash_counted": 350})).json()
            assert (Decimal(r["cash_due"]), Decimal(r["cash_variance"]), Decimal(r["total_credit"])) == (380, -30, 200), r
            assert r["opening_stock"][str(ids.soap)] == 20 and r["sales_qty"][str(ids.soap)] == 7 and r["discrepancy"][str(ids.soap)] == 1

            a = await c.post(f"{V}/reconciliations/{r['id']}/approve")
            assert a.status_code == 200 and a.json()["journal_entry_id"], a.text
            assert (await c.post(f"{V}/reconciliations/{r['id']}/approve")).status_code == 409   # approved once only
            async with AsyncSessionLocal() as db:
                assert await on_hand(db) == 42                                                      # 12 counted back to the depot
                assert sum(v.quantity for v in (await db.execute(select(VanStock).where(VanStock.van_id == ids.van))).scalars()) == 0
                je = await db.get(JournalEntry, uuid.UUID(a.json()["journal_entry_id"]))
                lines = (await db.execute(select(JournalLine).where(JournalLine.entry_id == je.id))).scalars().all()
                by = {}
                for ln in lines:
                    k = next(k for k, v in ids.acc.items() if v == ln.account_id)
                    by[k] = by.get(k, 0) + Decimal(ln.debit) - Decimal(ln.credit)
                assert by == {"cash": 350, "mpesa": 200, "ar": 200, "driver": 30, "rev": -700, "vat": -80,
                              "cogs": 280, "stock": -320, "shrink": 40}, by                      # 7 sold and 1 missing at standard cost 40
                assert sum(by.values()) == 0
    finally:
        app.dependency_overrides.pop(get_current_user, None)
