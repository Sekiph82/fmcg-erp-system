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


async def test_connector_config_secrets_go_to_the_encrypted_store_not_config_json():
    import json
    from sqlalchemy import select
    from app.api.v1.endpoints.integrations import _ensure_seed
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import PluginInstallation
    from app.models.utilities import SystemConfig
    from app.services import integration_service as svc, provider_credentials as pc

    async with AsyncSessionLocal() as db:
        await _ensure_seed(db)
        row = await svc.install_plugin(db, connector_code="mpesa_daraja", tenant_key="m60-cred", environment="sandbox", config={
            "consumer_key": "ck-SECRET-1", "consumer_secret": "cs-SECRET-2", "passkey": "pk-SECRET-3", "shortcode": "174379",
            "label": "POVU Nairobi"})
        await db.commit()
        cfg = json.loads(row.config_json)
        assert "SECRET" not in row.config_json and cfg["label"] == "POVU Nairobi"
        assert cfg["credentials"] == {"store": "provider_credentials", "provider": "mpesa"}
        stored = (await db.execute(select(SystemConfig).where(SystemConfig.key == pc.KEY_PREFIX + "mpesa"))).scalar_one()
        assert "SECRET" not in stored.value                       # encrypted at rest
        assert (await pc._load(db))["mpesa"]["consumer_secret"] == "cs-SECRET-2"
        assert await svc.credentials_state(db, "mpesa_daraja", row.config_json) == "SET"
        # a later config update with the "***" placeholder keeps the stored secret
        row = await svc.update_plugin_config(db, connector_code="mpesa_daraja", tenant_key="m60-cred",
                                             config={"consumer_secret": "***", "label": "POVU Mombasa"})
        await db.commit()
        assert (await pc._load(db))["mpesa"]["consumer_secret"] == "cs-SECRET-2"
        assert json.loads(row.config_json)["label"] == "POVU Mombasa"
        assert await svc.credentials_state(db, "webhooks") == "NOT_REQUIRED"
        states = await svc.credential_states(db)
        assert states["mpesa_daraja"] == "SET" and states["webhooks"] == "NOT_REQUIRED" and states["meta_ads"] == "NOT_SET"
        # cleanup so other tests see no stored M-Pesa keys
        await db.delete(stored)
        for inst in (await db.execute(select(PluginInstallation).where(PluginInstallation.tenant_key == "m60-cred"))).scalars():
            await db.delete(inst)
        await db.commit()
        await pc.apply(db)


async def test_pesapal_probe_and_marketplace_test_endpoint_are_not_blanket_ok():
    import httpx
    from types import SimpleNamespace
    from sqlalchemy import select
    from app.api.v1.endpoints.integrations import _ensure_seed, test_connector
    from app.core.provider_http import set_test_transport
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import PluginInstallation
    from app.services import card_payment_service as cps, connector_test_service as cts, integration_service as svc

    user = SimpleNamespace(id=None)
    async with AsyncSessionLocal() as db:
        await _ensure_seed(db)
        assert (await cts.test_connection(db, "PESAPAL"))["state"] == cts.NOT_CONFIGURED
        await cps.save_config(db, SimpleNamespace(id=None, username="t", email="t@povu.example"), "SANDBOX",
                              "ck-m60", "cs-m60", base_url="http://pesapal.test/pesapalv3")
        await db.commit()
        try:
            set_test_transport(httpx.MockTransport(lambda r: httpx.Response(200, json={
                "token": "t-1", "expiryDate": "2099-01-01T00:00:00Z", "status": "200"})))
            assert (await cts.test_connection(db, "PESAPAL"))["state"] == cts.OK
            set_test_transport(httpx.MockTransport(lambda r: httpx.Response(200, json={
                "error": {"code": "invalid_consumer_key_or_secret_provided"}, "status": "500"})))
            assert (await cts.test_connection(db, "PESAPAL"))["state"] == cts.AUTH_FAILED
            # the marketplace endpoint reports the probe result, not a blanket OK
            await svc.install_plugin(db, connector_code="pesapal", tenant_key="m60-t", environment="sandbox")
            await db.commit()
            out = await test_connector("pesapal", tenant_key="m60-t", db=db, current_user=user)
            assert out["result"] == cts.AUTH_FAILED and out["probe"] == "adapter"
            none = await test_connector("pesapal", tenant_key="m60-nobody", db=db, current_user=user)
            assert none["result"] == cts.NOT_CONFIGURED
        finally:
            set_test_transport(None)
            for inst in (await db.execute(select(PluginInstallation).where(PluginInstallation.tenant_key == "m60-t"))).scalars():
                await db.delete(inst)
            await db.commit()


async def test_console_covers_every_registry_connector_with_test_and_manual_sync(monkeypatch):
    import httpx
    from types import SimpleNamespace
    from sqlalchemy import select
    from app.core.config import settings
    from app.core.integration_capabilities import IntegrationCapabilityStatus as St, CAPABILITIES
    from app.core.provider_http import set_test_transport
    from app.db.session import AsyncSessionLocal
    from app.models.crm import AdAccount
    from app.services import ads_service, integration_console_service as console

    sync_caps = {c.provider for c in CAPABILITIES if c.sync_op}
    assert set(console.SYNC_OPS) == sync_caps                       # a sync operation exists exactly where the registry says
    async with AsyncSessionLocal() as db:
        ov = await console.overview(db)
        rows = {r["provider"]: r for r in ov["connectors"]}
        assert set(rows) == {c.provider for c in CAPABILITIES if c.status != St.PLANNED}   # nothing hidden, nothing invented
        assert rows["GMAIL_SYNC"]["health"] == "DISABLED" and rows["META_ADS"]["credentials"] == "NOT_SET"
        assert rows["META_ADS"]["can_test"] and rows["AFRICAS_TALKING_SMS"]["credentials"] == "NOT_SET"
        assert all({"health", "last_success_at", "last_error", "credentials", "can_test", "last_test"} <= set(r) for r in rows.values())

        # connection test: not configured -> NOT_CONFIGURED and nothing logged; configured -> recorded
        r = await console.run_connection_test(db, "META_ADS")
        assert r["state"] == "NOT_CONFIGURED"
        monkeypatch.setattr(settings, "META_ADS_ACCESS_TOKEN", "EAAB-secret-1")
        monkeypatch.setattr(settings, "META_ADS_API_URL", "http://graph.test")
        set_test_transport(httpx.MockTransport(lambda req: httpx.Response(400, json={"error": {"code": 190, "message": "bad token"}})))
        try:
            r = await console.run_connection_test(db, "META_ADS")
            assert r["state"] == "AUTH_FAILED" and "EAAB-secret-1" not in str(r)
        finally:
            set_test_transport(None)
        row = next(x for x in (await console.overview(db))["connectors"] if x["provider"] == "META_ADS")
        assert row["last_test"]["state"] == "AUTH_FAILED"
        with pytest.raises(console.SyncRefused):
            await console.run_connection_test(db, "WOOCOMMERCE")        # planned: not a connector yet

        # manual sync of an ads connector goes to the ads service for each registered account
        acct = AdAccount(provider="meta", external_id="act_m60", name="POVU Meta", currency="KES")
        db.add(acct)
        await db.commit()
        calls = []

        async def fake_sync(db_, a, since, until):
            calls.append(a.external_id)
            a.last_sync_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
            return {"rows": 3}
        monkeypatch.setattr(ads_service, "sync", fake_sync)
        out = await console.run_sync(db, "META_ADS", SimpleNamespace(id=None, is_superuser=True))
        assert out["status"] == "SUCCESS" and out["result"] == {"accounts": 1, "rows": 3} and calls == ["act_m60"]
        with pytest.raises(console.SyncRefused) as e:
            await console.run_sync(db, "WEBHOOKS", SimpleNamespace(id=None))
        assert e.value.status == 409                                  # no sync operation: refused, never faked
        await db.delete(acct)
        await db.commit()
