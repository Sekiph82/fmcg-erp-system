"""Rider performance counts the fraud alerts of the Nairobi calendar day, like its sales (van day end, 60639749): an alert raised
at 01:30 Nairobi (22:30 UTC the evening before) belongs to that morning's route day, one at 23:00 Nairobi the evening before
does not."""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timezone

import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_rider_fraud_count_uses_the_nairobi_day():
    from app.db.session import AsyncSessionLocal
    from app.models.user import User
    from app.models.van_sales import VanFraudAlert
    from app.services import moto_sales_service as moto

    s = uuid.uuid4().hex[:6]
    utc = timezone.utc
    async with AsyncSessionLocal() as db:
        rider = User(email=f"rider-{s}@example.com", username=f"rider{s}", full_name="POVU moto rider", hashed_password="x")
        db.add(rider)
        await db.flush()
        for when in (datetime(2026, 12, 21, 20, 0, tzinfo=utc),    # 23:00 Nairobi on the 21st: the day before
                     datetime(2026, 12, 21, 22, 30, tzinfo=utc),   # 01:30 Nairobi on the 22nd
                     datetime(2026, 12, 22, 10, 0, tzinfo=utc),    # 13:00 Nairobi on the 22nd
                     datetime(2026, 12, 22, 21, 0, tzinfo=utc)):   # 00:00 Nairobi on the 23rd: the day after
            db.add(VanFraudAlert(driver_id=rider.id, fraud_type="CASH_SHORTAGE", risk_score=50, created_at=when))
        await db.commit()
        rider_id = rider.id

    async with AsyncSessionLocal() as db:
        perf = await moto.compute_rider_performance(db, rider_id, date(2026, 12, 22))
        assert perf.fraud_flag_count == 2
        perf = await moto.compute_rider_performance(db, rider_id, date(2026, 12, 21))
        assert perf.fraud_flag_count == 1
