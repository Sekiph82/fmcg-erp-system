"""M57.S01.T015 (audit E12) one effective-dated FX source through the real app (needs ECO_DB=1, a disposable PostgreSQL).

exchange_rates is the only rate store: purchase orders snapshot the rate effective on their order date (every writer, database
trigger), a rate used by a document cannot be rewritten, and the currency registry reads/writes its rate through exchange_rates.
Synthetic POVU data only.
"""
import os
from datetime import date
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_purchase_orders_snapshot_the_dated_rate_and_used_rates_are_history():
    from sqlalchemy import select, text
    from sqlalchemy.exc import DBAPIError

    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.finance import ExchangeRate, RateSource
    from app.models.master import Supplier
    from app.models.procurement import PurchaseOrder

    s = uuid4().hex[:8]
    cur = "Z" + s[:2].upper()          # a private test currency code, so other rows never interfere
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        sup = Supplier(code=f"POVU-FX-{s}", name=f"POVU fragrance importer {s}")
        nov = ExchangeRate(currency=cur, rate_date=date(2026, 11, 2), rate_to_kes=Decimal("129.500000"), source=RateSource.CBK)
        dec = ExchangeRate(currency=cur, rate_date=date(2026, 12, 1), rate_to_kes=Decimal("130.250000"), source=RateSource.CBK)
        db.add_all([sup, nov, dec])
        await db.commit()

        def po(n, d, rate=None):
            return PurchaseOrder(po_no=f"PO-FX-{n}-{s}", supplier_id=sup.id, company_id=company.id, order_date=d,
                                 expected_delivery_date=d, currency=cur, **({"exchange_rate": rate} if rate is not None else {}))
        a, b, c, typed = po(1, date(2026, 11, 20)), po(2, date(2026, 12, 3)), po(3, date(2026, 10, 1)), po(4, date(2026, 12, 3), Decimal("131"))
        same = po(5, date(2026, 12, 3), Decimal("130.25"))
        db.add_all([a, b, c, typed, same])
        await db.commit()
        for o in (a, b, c, typed, same):
            await db.refresh(o)
        assert (a.exchange_rate, a.exchange_rate_id, a.exchange_rate_date) == (Decimal("129.500000"), nov.id, date(2026, 11, 2))
        assert (b.exchange_rate, b.exchange_rate_id) == (Decimal("130.250000"), dec.id)          # the rate effective that day
        assert c.exchange_rate_id is None and c.exchange_rate == 1                               # no rate yet: stays unvalued
        assert typed.exchange_rate == Decimal("131") and typed.exchange_rate_id is None          # a typed document rate is kept
        assert same.exchange_rate_id == dec.id                                                   # a typed rate equal to the store links

        nov_id, dec_id = nov.id, dec.id
        # a rate used by a document is history: no rewrite, no delete; an unused rate may still be corrected
        with pytest.raises(DBAPIError, match="used by documents"):
            await db.execute(text("UPDATE exchange_rates SET rate_to_kes = 140 WHERE id = :i"), {"i": nov_id})
        await db.rollback()
        with pytest.raises(DBAPIError, match="used by documents"):
            await db.execute(text("DELETE FROM exchange_rates WHERE id = :i"), {"i": dec_id})
        await db.rollback()
        spare = ExchangeRate(currency=cur, rate_date=date(2026, 12, 2), rate_to_kes=Decimal("130.000000"), source=RateSource.MANUAL)
        db.add(spare)
        await db.commit()
        await db.execute(text("UPDATE exchange_rates SET rate_to_kes = 130.1 WHERE id = :i"), {"i": spare.id})
        await db.commit()


@DB
@pytest.mark.asyncio
async def test_currency_registry_reads_and_writes_exchange_rates():
    from sqlalchemy import select

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.finance import ExchangeRate
    from app.models.user import User

    s = uuid4().hex[:8]
    code = "Y" + s[:2].upper()
    async with AsyncSessionLocal() as db:
        u = User(email=f"fx-{s}@povu.example", username=f"fx{s}", full_name="POVU treasury", hashed_password="x", is_superuser=True)
        db.add(u)
        await db.commit()
    app.dependency_overrides[get_current_user] = lambda: u
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post("/api/v1/utilities/currencies", json={"code": code, "name": "POVU test unit", "symbol": "Y",
                                                                   "exchange_rate": "12.5"})
            assert r.status_code == 201, r.text
            cid = r.json()["id"]
            async with AsyncSessionLocal() as db:
                rows = (await db.execute(select(ExchangeRate).where(ExchangeRate.currency == code))).scalars().all()
                assert [float(x.rate_to_kes) for x in rows] == [12.5]                 # written to the one store
                db.add(ExchangeRate(currency=code, rate_date=date(2030, 1, 1), rate_to_kes=Decimal("13.75")))
                await db.commit()
            r = await c.get(f"/api/v1/utilities/currencies/{cid}")
            assert float(r.json()["exchange_rate"]) == 13.75                           # read from the store, latest date
    finally:
        app.dependency_overrides.pop(get_current_user, None)
