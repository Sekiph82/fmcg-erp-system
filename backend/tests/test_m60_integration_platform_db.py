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


async def test_connector_run_lock_is_per_company_and_provider():
    """INT-153 / INT-039: same connector, two companies, concurrent: neither blocks the other; same company blocks."""
    import uuid
    from sqlalchemy import text
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services.integration_console_service import acquire_run_lock

    ids = [uuid.uuid4(), uuid.uuid4()]
    async with AsyncSessionLocal() as db:
        for i, cid in enumerate(ids):
            await db.execute(text(
                "INSERT INTO companies (id, name, short_code, country, base_currency, is_active, is_default, created_at, updated_at) "
                "VALUES (:i, :n, :c, 'Kenya', 'KES', TRUE, FALSE, now(), now())"),
                {"i": cid, "n": f"M60 lock co {i}", "c": f"L{uuid.uuid4().hex[:6]}"})
        await db.commit()
    try:
        sessions = [AsyncSessionLocal() for _ in range(3)]
        a, b, a2 = sessions
        try:
            with company_context(ids[0]):
                assert await acquire_run_lock(a, "EMAIL_SYNC") is True
            with company_context(ids[1]):
                assert await acquire_run_lock(b, "EMAIL_SYNC") is True            # other company: not blocked
            with company_context(ids[0]):
                assert await acquire_run_lock(a2, "EMAIL_SYNC") is False          # same company + connector: blocked
                assert await acquire_run_lock(a2, "ECOMMERCE_SYNC") is True       # other connector: not blocked
        finally:
            for s in sessions:
                await s.rollback()
                await s.close()
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(text("DELETE FROM companies WHERE id = ANY(:ids)"), {"ids": ids})
            await db.commit()


async def test_marketplace_catalog_is_derived_from_registry_and_heals_stale_rows():
    from sqlalchemy import select, update
    from app.api.v1.endpoints.integrations import _ensure_seed
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import ConnectorRegistry, ConnectorStatus
    from app.core.integration_capabilities import marketplace_capabilities

    async with AsyncSessionLocal() as db:
        await _ensure_seed(db)
        # the old hand-written seed said WooCommerce = beta and PesaPal = coming_soon; simulate it
        await db.execute(update(ConnectorRegistry).where(ConnectorRegistry.connector_code == "woocommerce").values(status=ConnectorStatus.BETA))
        await db.execute(update(ConnectorRegistry).where(ConnectorRegistry.connector_code == "pesapal").values(status=ConnectorStatus.COMING_SOON))
        await db.commit()
        await _ensure_seed(db)
        rows = {r.connector_code: r for r in (await db.execute(select(ConnectorRegistry))).scalars()}
        assert rows["woocommerce"].status == ConnectorStatus.COMING_SOON
        assert rows["pesapal"].status == ConnectorStatus.BETA
        assert {c.connector_code for c in marketplace_capabilities()} <= set(rows)
