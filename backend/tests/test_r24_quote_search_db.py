"""GET /api/v1/quotations/?search= finds an older quote that the newest-first page no longer shows (disposable DB, ECO_DB=1).

The quotes list returns the newest 50 rows and had no search, so once 50 newer quotes existed an older one could not be
opened from the list at all. Found by the R23-18 forced persona run. Synthetic POVU data only.
"""
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

RUN = os.environ.get("ECO_DB") == "1"
pytestmark = pytest.mark.skipif(not RUN, reason="needs a disposable PostgreSQL database (ECO_DB=1)")


@pytest.mark.asyncio
async def test_search_finds_an_old_quote_by_number_and_by_customer():
    from app.api.v1.endpoints.quotation import list_quotes
    from app.db.session import AsyncSessionLocal
    from app.models.quotation import Quotation, QuoteStatus
    from app.models.sales import Customer

    s = uuid.uuid4().hex[:6]
    old_at = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
    async with AsyncSessionLocal() as db:
        old_cust = Customer(code=f"POVU-OLD-{s}", name=f"POVU Safi Duka {s}")
        new_cust = Customer(code=f"POVU-NEW-{s}", name=f"POVU Kijani Shop {s}")
        db.add_all([old_cust, new_cust])
        await db.flush()
        old = Quotation(quote_no=f"POVU-Q-OLD-{s}", customer_id=old_cust.id, status=QuoteStatus.SENT,
                        quote_date=date(2026, 1, 5), valid_until=date(2026, 2, 5), created_at=old_at)
        db.add(old)
        # 55 newer quotes push the old one off the 50-row page
        db.add_all([Quotation(quote_no=f"POVU-Q-NEW-{s}-{n:02d}", customer_id=new_cust.id, status=QuoteStatus.SENT,
                              quote_date=date(2026, 3, 1), valid_until=date(2026, 4, 1),
                              created_at=old_at + timedelta(days=30, minutes=n)) for n in range(55)])
        await db.commit()

        admin = SimpleNamespace(is_superuser=True, id=uuid.uuid4())
        page = await list_quotes(customer_id=None, status=None, search=None, skip=0, limit=50, db=db, current_user=admin)
        assert old.quote_no not in [r.quote_no for r in page]          # the problem: not reachable from the page

        by_no = await list_quotes(customer_id=None, status=None, search=f"q-old-{s}", skip=0, limit=50, db=db, current_user=admin)
        assert [r.quote_no for r in by_no] == [old.quote_no]           # case-insensitive part of the number

        by_customer = await list_quotes(customer_id=None, status=None, search=f"safi duka {s}", skip=0, limit=50, db=db, current_user=admin)
        assert [r.quote_no for r in by_customer] == [old.quote_no]

        none = await list_quotes(customer_id=None, status=None, search=f"%{s}", skip=0, limit=50, db=db, current_user=admin)
        assert none == []                                              # % is matched literally, not as a wildcard
