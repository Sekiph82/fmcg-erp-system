"""Customer research reads the newest source first (M52 walk, 2026-12-13), on a disposable PostgreSQL (M52_DB=1).

Research took 50 matching source rows with no order: once a shop appeared in more than 50 rows (one per monthly list), the list
just imported could be skipped and its facts never shown. The rows are now taken newest import first. Synthetic POVU data only.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_research_cites_the_list_just_imported():
    from app.db.session import AsyncSessionLocal
    from app.models.customer_data import DataSource
    from app.models.sales import Customer, CustomerChannel
    from app.services import customer_data_service as svc

    s = uuid.uuid4().hex[:8]
    name = f"Duka Bora {s}"
    mapping = {"company_name": "company_name", "city": "city", "email": "email"}
    async with AsyncSessionLocal() as db:
        shop = Customer(code=f"DUKA-R-{s}", name=name, channel=CustomerChannel.RETAIL, currency="KES")
        db.add(shop)
        old = datetime.now(timezone.utc) - timedelta(days=200)
        for i in range(55):   # 55 older monthly lists that all hold the shop
            r = await svc.import_source(db, name=f"M52 {s} list {i:02d}", license_note="Synthetic POVU list, internal use",
                                        rows=[{"company_name": name, "city": "Nairobi", "email": f"o{i}{s}@povu-demo.example.com"}],
                                        mapping=mapping, retention_days=365, user="m52")
            (await db.get(DataSource, uuid.UUID(r["source_id"]))).imported_at = old + timedelta(days=i)
        await db.flush()
        await svc.import_source(db, name=f"M52 {s} newest list", license_note="Synthetic POVU list, internal use",
                                rows=[{"company_name": name, "city": "Nairobi", "email": f"new{s}@povu-demo.example.com"}],
                                mapping=mapping, retention_days=365, user="m52")
        await db.flush()
        out = await svc.research(db, shop.id)
        email = next(f for f in out["fields"] if f["field"] == "email")
        cites = [c["citation"] for c in email["candidates"]]
        assert f"M52 {s} newest list, row 1, column email" in cites
        assert f"new{s}@povu-demo.example.com" in [c["value"] for c in email["candidates"]]
        assert len(cites) == 50   # still capped at 50 rows per research
        await db.rollback()
