"""GET /api/v1/analytics/payments/mpesa with a FAILED M-Pesa transaction (disposable DB, ECO_DB=1).

The recent-failures list read `failure_reason`, which MpesaTransaction does not have (the Daraja text is `result_description`),
so the endpoint answered 500 as soon as one transaction had failed. Found by the R23-18 forced persona run. Synthetic POVU data only.
"""
import os
import uuid

import pytest
from sqlalchemy import text

RUN = os.environ.get("ECO_DB") == "1"
pytestmark = pytest.mark.skipif(not RUN, reason="needs a disposable PostgreSQL database (ECO_DB=1)")


@pytest.mark.asyncio
async def test_failed_transaction_shows_its_daraja_reason():
    from app.api.v1.endpoints.analytics import mpesa_analytics
    from app.db.session import AsyncSessionLocal

    tx = uuid.uuid4()
    async with AsyncSessionLocal() as db:
        # the sales order row is not what is tested; skip its foreign key for this disposable database session
        await db.execute(text("SET session_replication_role = replica"))
        await db.execute(text("INSERT INTO mpesa_transactions (id, so_id, phone_number, amount, status, result_code, result_description, "
                              "created_at, updated_at) VALUES (:i, :so, '254700000001', 1250, 'FAILED', 1032, "
                              "'Request cancelled by user (POVU Safi test)', now(), now())"), {"i": tx, "so": uuid.uuid4()})
        await db.commit()

        out = await mpesa_analytics(days=7, db=db)
        rows = [r for r in out.recent_failures if r.id == str(tx)]
        assert len(rows) == 1
        assert rows[0].detail == "Request cancelled by user (POVU Safi test)"
        assert out.today_failed >= 1
