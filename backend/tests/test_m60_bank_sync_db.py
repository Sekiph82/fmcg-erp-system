"""M60 INT-078: a DIRECT bank connection syncs through the adapter, stores each bank reference once (disposable DB, ECO_DB=1)."""
import json
import os
import uuid

import httpx
import pytest

RUN = os.environ.get("ECO_DB") == "1"
pytestmark = pytest.mark.skipif(not RUN, reason="needs a disposable PostgreSQL database (ECO_DB=1)")


@pytest.mark.asyncio
async def test_direct_sync_stores_new_transactions_once_and_fails_clearly_when_unconfigured(monkeypatch):
    from sqlalchemy import func, select
    from app.core import provider_http
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.bank_api import BankApiType, BankConnection, BankSyncLog, BankTransaction
    from app.services import bank_api_service as svc
    from tests.provider_sim.bank_oauth_app import CLIENT, create_bank_oauth_app
    from tests.test_m60_bank_adapter import CFG

    s = uuid.uuid4().hex[:6]
    monkeypatch.setenv("M60_BANK_ID", CLIENT[0])
    monkeypatch.setenv("M60_BANK_SECRET", CLIENT[1])
    monkeypatch.setattr(settings, "BANK_API_CONFIGS_JSON", json.dumps({f"REF-{s}": CFG}))
    app = create_bank_oauth_app()
    app.state.txns[0]["bookingDate"] = "2026-12-14T09:00:00"       # inside the 30-day first-sync window
    app.state.txns[1]["bookingDate"] = "2026-12-15T10:30:00"
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    try:
        async with AsyncSessionLocal() as db:
            ok = BankConnection(connection_no=f"BANK-M60-{s}", bank_name="POVU Test Bank", account_name="POVU Synthetic Ltd",
                                account_number="0100123", api_type=BankApiType.DIRECT, credentials_ref=f"REF-{s}")
            bad = BankConnection(connection_no=f"BANK-M60B-{s}", bank_name="POVU Test Bank", account_name="POVU Synthetic Ltd",
                                 account_number="0100124", api_type=BankApiType.DIRECT, credentials_ref="NOT-CONFIGURED")
            db.add_all([ok, bad])
            await db.commit()
            first = await svc.sync_connection(db, ok.id)
            assert first.log.transactions_fetched == 2
            assert sorted(t.reference for t in first.transactions) == ["TX-1", "TX-2"]
            assert sorted(t.direction.value for t in first.transactions) == ["CREDIT", "DEBIT"]
            second = await svc.sync_connection(db, ok.id)                # same bank data again: nothing stored twice
            assert second.log.transactions_fetched == 0
            n = (await db.execute(select(func.count()).select_from(BankTransaction).where(BankTransaction.connection_id == ok.id))).scalar()
            assert n == 2
            with pytest.raises(ValueError, match="no bank API configuration"):
                await svc.sync_connection(db, bad.id)
            failed = (await db.execute(select(BankSyncLog).where(BankSyncLog.connection_id == bad.id))).scalars().all()
            assert [l.status.value for l in failed] == ["FAILED"]
    finally:
        provider_http.set_test_transport(None)
