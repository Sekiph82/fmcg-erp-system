"""M60 integration platform on a disposable PostgreSQL (M60_DB=1): log masking (request, response, error), retention."""
import os
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M60_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_log_call_masks_request_response_and_error_and_purge_keeps_recent():
    from sqlalchemy import select, update
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationLog, IntegrationLogStatus, IntegrationProvider
    from app.services import integration_service as svc

    async with AsyncSessionLocal() as db:
        log = await svc.log_call(
            db, provider=IntegrationProvider.GENERIC, integration_type="SYNC", reference="m60-mask",
            request_payload={"lines": [{"sku": "POVU-ALC-1L", "auth": {"access_token": "tok-req"}}]},
            response_payload={"data": {"client_secret": "sec-resp", "items": [{"password": "pw-resp"}]}},
            status=IntegrationLogStatus.FAILED,
            error_message="401 for https://u:pw-err@x.example with Authorization: Bearer bear-err")
        old = await svc.log_call(db, provider=IntegrationProvider.GENERIC, integration_type="SYNC", reference="m60-old")
        await db.commit()
        for leak in ("tok-req", "sec-resp", "pw-resp", "pw-err", "bear-err"):
            assert leak not in (log.request_payload or "") + (log.response_payload or "") + (log.error_message or "")
        assert "POVU-ALC-1L" in log.request_payload
        await db.execute(update(IntegrationLog).where(IntegrationLog.id == old.id).values(
            created_at=datetime.now(timezone.utc) - timedelta(days=181)))
        await db.commit()
        deleted = await svc.purge_old_logs(db)            # default 180 days
        await db.commit()
        assert deleted >= 1
        left = {r.reference for r in (await db.execute(select(IntegrationLog))).scalars()}
        assert "m60-old" not in left and "m60-mask" in left
        assert await svc.purge_old_logs(db, days=365) == 0
        with pytest.raises(ValueError):
            await svc.purge_old_logs(db, days=0)


async def test_daily_retention_step_registered():
    from app.services import hub_tick
    assert "integration_log_retention" in hub_tick.DAILY
