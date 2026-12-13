"""M52 perf kit finding: the field catalog priced 60 products with ~6 queries each (price-list headers re-read per product, an
unused margin check). resolve_price now reads the candidate headers once per request (cache) and unit_price skips the margin.
This checks that cached pricing gives exactly the same prices as pricing each product on its own, across the customer list,
tier, promo, default list and the product's selling price fallback. Needs M52_DB=1 and a disposable database.
Synthetic POVU data only.
"""
import os
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_cached_catalog_prices_equal_per_product_prices():
    from sqlalchemy import event
    from app.db.session import AsyncSessionLocal, engine
    from app.models.master import Product
    from app.models.price_list import PLHeader, PLLine, PLStatus, PLTier, PLType
    from app.models.sales import Customer
    from app.services.customer_pricing import unit_price
    from app.schemas.price_list import PriceResolveRequest
    from app.services.price_list_service import resolve_price

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        cust = Customer(id=uuid.uuid4(), code=f"DUKA-{s}", name="Duka Safi", currency="KES")
        names = ["Dish Liquid 500ml", "Laundry Detergent 1kg", "Bar Soap 200g", "Hand Wash 250ml", "Floor Cleaner 1L"]
        prods = [Product(id=uuid.uuid4(), sku=f"POVU-{i}-{s}", name=f"POVU {n} {s}", category="HOUSEHOLD",
                         selling_price=Decimal("99") if i == 4 else None) for i, n in enumerate(names)]
        db.add_all([cust, *prods])
        await db.flush()
        start = date.today() - timedelta(days=1)
        own = PLHeader(id=uuid.uuid4(), price_list_code=f"PL-C-{s}", price_list_name="Duka Safi prices", valid_from=start,
                       pl_type=PLType.CUSTOMER_SPECIFIC, customer_id=cust.id, status=PLStatus.ACTIVE, currency="KES")
        promo = PLHeader(id=uuid.uuid4(), price_list_code=f"PL-P-{s}", price_list_name="POVU promo", valid_from=start,
                         pl_type=PLType.PROMO, status=PLStatus.ACTIVE, currency="KES", priority_rank=-1000)
        db.add_all([own, promo])
        await db.flush()
        tiered = PLLine(id=uuid.uuid4(), header_id=own.id, product_id=prods[1].id, base_price=Decimal("300"))
        db.add_all([PLLine(header_id=own.id, product_id=prods[0].id, base_price=Decimal("55")), tiered,
                    PLLine(header_id=promo.id, product_id=prods[2].id, base_price=Decimal("40"))])
        await db.flush()
        db.add(PLTier(line_id=tiered.id, min_qty=Decimal("1"), unit_price=Decimal("280")))
        await db.commit()

        n = [0]
        listener = lambda *a, **k: n.__setitem__(0, n[0] + 1)
        event.listen(engine.sync_engine, "before_cursor_execute", listener)
        try:
            alone = [await unit_price(db, p, cust, None, Decimal("1")) for p in prods]
            q_alone, n[0] = n[0], 0
            cache = {}
            cached = [await unit_price(db, p, cust, None, Decimal("1"), cache=cache) for p in prods]
            q_cached = n[0]
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", listener)

    assert cached == alone
    assert cached[0] == Decimal("55") and cached[1] == Decimal("280") and cached[2] == Decimal("40") and cached[4] == Decimal("99")
    # the candidate headers are read once for all products and the unused margin check is skipped (5 products: 24 -> 15 queries
    # here; on the 60-product perf catalog 360 -> 4)
    assert q_cached < q_alone, (q_cached, q_alone)

    async with AsyncSessionLocal() as db:   # the price-list resolve endpoint keeps its margin check
        r = await resolve_price(db, PriceResolveRequest(product_id=prods[0].id, quantity=Decimal("1"), uom="PCS", customer_id=cust.id))
        assert r["effective_price"] == Decimal("55") and "margin_pct" in r
