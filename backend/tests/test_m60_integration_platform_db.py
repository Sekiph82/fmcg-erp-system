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
    """INT-153 / INT-039: same connector, two companies, concurrent: neither blocks the other; same company blocks.
    INT-R016: the lock holds across commits and rollbacks of the work session and is free again after the run (also after an error)."""
    import contextlib
    import uuid
    from sqlalchemy import text
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services.integration_console_service import console_run_lock

    ids = [uuid.uuid4(), uuid.uuid4()]
    async with AsyncSessionLocal() as db:
        for i, cid in enumerate(ids):
            await db.execute(text(
                "INSERT INTO companies (id, name, short_code, country, base_currency, is_active, is_default, created_at, updated_at) "
                "VALUES (:i, :n, :c, 'Kenya', 'KES', TRUE, FALSE, now(), now())"),
                {"i": cid, "n": f"M60 lock co {i}", "c": f"L{uuid.uuid4().hex[:6]}"})
        await db.commit()

    async def held(company, key):
        async with AsyncSessionLocal() as s:
            with company_context(company):
                async with console_run_lock(s, key) as got:
                    return got
    try:
        async with AsyncSessionLocal() as a:
            with company_context(ids[0]):
                async with console_run_lock(a, "EMAIL_SYNC") as got:
                    assert got is True
                    assert await held(ids[1], "EMAIL_SYNC") is True              # other company: not blocked
                    assert await held(ids[0], "EMAIL_SYNC") is False             # same company + connector: blocked
                    assert await held(ids[0], "ECOMMERCE_SYNC") is True          # other connector: not blocked
                    await a.commit()                                             # the operation commits ...
                    assert await held(ids[0], "EMAIL_SYNC") is False             # ... and the run is still exclusive
                    await a.rollback()
                    assert await held(ids[0], "EMAIL_SYNC") is False
            assert await held(ids[0], "EMAIL_SYNC") is True                      # released after the run
            with company_context(ids[0]), contextlib.suppress(RuntimeError):
                async with console_run_lock(a, "EMAIL_SYNC") as got:
                    assert got is True
                    raise RuntimeError("provider exploded")
            assert await held(ids[0], "EMAIL_SYNC") is True                      # released after an error too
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
        # the old hand-written seed said QuickBooks = beta and PesaPal = coming_soon; simulate it
        await db.execute(update(ConnectorRegistry).where(ConnectorRegistry.connector_code == "quickbooks").values(status=ConnectorStatus.BETA))
        await db.execute(update(ConnectorRegistry).where(ConnectorRegistry.connector_code == "pesapal").values(status=ConnectorStatus.COMING_SOON))
        await db.commit()
        await _ensure_seed(db)
        rows = {r.connector_code: r for r in (await db.execute(select(ConnectorRegistry))).scalars()}
        assert rows["quickbooks"].status == ConnectorStatus.COMING_SOON and rows["woocommerce"].status == ConnectorStatus.BETA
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


@pytest.mark.connector_gate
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
            await console.run_connection_test(db, "QUICKBOOKS")        # planned: not a connector yet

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


async def test_circuit_breaker_per_company_opens_probes_closes_and_alerts_admins(monkeypatch):
    import uuid
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from sqlalchemy import text, select
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import integration_console_service as console, integration_resilience as res

    t0 = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    other = uuid.uuid4()
    async with AsyncSessionLocal() as db:
        await db.execute(text("INSERT INTO companies (id, name, short_code, country, base_currency, is_active, is_default, created_at, updated_at) "
                              "VALUES (:i, 'M60 breaker co', :c, 'Kenya', 'KES', TRUE, FALSE, now(), now())"),
                         {"i": other, "c": "B" + uuid.uuid4().hex[:6]})
        await db.commit()
    try:
        async with AsyncSessionLocal() as db:
            assert (await res.before_call(db, "META_ADS", t0))[0] is True
            opened = [await res.record_failure(db, "META_ADS", "HTTP 503 token=abc123", t0) for _ in range(res.FAILURE_THRESHOLD)]
            assert opened == [False] * (res.FAILURE_THRESHOLD - 1) + [True]        # opens exactly once, at the threshold
            await db.commit()
            ok, retry_at = await res.before_call(db, "META_ADS", t0 + timedelta(seconds=30))
            assert ok is False and retry_at == t0 + timedelta(seconds=60)
            circ = (await res.circuit_view(db))["META_ADS"]
            assert circ["state"] == "OPEN" and "abc123" not in circ["last_error"]
            await db.commit()
            # another company's breaker for the same connector is untouched
            with company_context(other):
                async with AsyncSessionLocal() as db2:
                    assert (await res.before_call(db2, "META_ADS", t0))[0] is True
                    assert (await res.circuit_view(db2))["META_ADS"]["state"] == "CLOSED"
                    await db2.commit()
            # cooldown over: one probe goes through; its failure re-opens with a doubled cooldown and does not alert again
            assert (await res.before_call(db, "META_ADS", t0 + timedelta(seconds=61)))[0] is True
            assert await res.record_failure(db, "META_ADS", "again", t0 + timedelta(seconds=62)) is False
            assert (await res.before_call(db, "META_ADS", t0 + timedelta(seconds=63)))[0] is False
            assert (await res.circuit_view(db))["META_ADS"]["next_attempt_at"] == t0 + timedelta(seconds=62 + 120)
            # a probe that succeeds closes it
            assert (await res.before_call(db, "META_ADS", t0 + timedelta(seconds=300)))[0] is True
            await res.record_success(db, "META_ADS", t0 + timedelta(seconds=301))
            assert (await res.circuit_view(db))["META_ADS"]["state"] == "CLOSED"
            await db.commit()

            # a console run that fails as the 5th failure opens the breaker and alerts integrations.edit holders once
            told = []

            async def fake_tell(db_, permission, title, message, **kw):
                told.append((permission, title, message))
                return 1
            from app.services import notifications_service
            monkeypatch.setattr(notifications_service, "notify_permission_holders", fake_tell)

            async def failing(db_, user):
                return False, {}, "HTTP 503 api_key=zzz-secret"
            monkeypatch.setitem(console.SYNC_OPS, "CBK_FOREX", failing)
            for _ in range(res.FAILURE_THRESHOLD - 1):
                await res.record_failure(db, "CBK_FOREX", "down")
            await db.commit()
            out = await console.run_sync(db, "CBK_FOREX", SimpleNamespace(id=None))
            assert out["status"] == "FAILED"
            from app.services.integration_usage_service import usage_report
            used = {r["connector"]: r for r in await usage_report(db, 1)}["CBK_FOREX"]
            assert used["runs"] >= 1 and used["errors"] >= 1                 # INT-R018: a console run is a run, not a provider call
            assert len(told) == 1 and told[0][0] == "integrations.edit" and "zzz-secret" not in told[0][2]
            row = next(r for r in (await console.overview(db))["connectors"] if r["provider"] == "CBK_FOREX")
            assert row["circuit"] == "OPEN" and row["circuit_retry_at"] is not None
            with pytest.raises(console.SyncRefused) as e:                 # next manual sync: refused while open
                await console.run_sync(db, "CBK_FOREX", SimpleNamespace(id=None))
            assert e.value.status in (429, 503) and e.value.retry_at is not None
            await db.rollback()
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(text("DELETE FROM integration_circuit_state"))
            await db.execute(text("DELETE FROM integration_logs WHERE reference LIKE 'console:%'"))
            await db.execute(text("DELETE FROM companies WHERE id = :i"), {"i": other})
            await db.commit()


async def test_sla_check_alerts_once_per_day_for_connected_connector_past_target(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import text, update
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationLog
    from app.services import integration_resilience as res, notifications_service

    told = []

    async def fake_tell(db_, permission, title, message, **kw):
        told.append((permission, title))
        return 1
    monkeypatch.setattr(notifications_service, "notify_permission_holders", fake_tell)
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        from app.services.integration_service import log_call
        from app.models.integrations import IntegrationLogStatus, IntegrationProvider
        old = await log_call(db, provider=IntegrationProvider.GENERIC, integration_type="SYNC", reference="console:PESAPAL",
                             status=IntegrationLogStatus.SUCCESS)
        await db.flush()
        await db.execute(update(IntegrationLog).where(IntegrationLog.id == old.id).values(created_at=now - timedelta(minutes=500)))
        await db.commit()
        assert await res.check_sla(db, now) == ["PESAPAL"]               # target 60 min, last success 500 min ago
        assert told == [("integrations.edit", "Pesapal card payments: SLA missed")] or told[0][0] == "integrations.edit"
        assert await res.check_sla(db, now + timedelta(hours=1)) == []   # already alerted today
        assert await res.check_sla(db, now + timedelta(hours=25)) == ["PESAPAL"]
        await db.execute(text("DELETE FROM integration_circuit_state"))
        await db.execute(text("DELETE FROM integration_logs WHERE reference = 'console:PESAPAL'"))
        await db.commit()


async def test_usage_metering_cost_ledger_and_volume_reconciliation():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationLogStatus, IntegrationProvider
    from app.services import integration_service as svc, integration_usage_service as usage

    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        await svc.log_call(db, provider=IntegrationProvider.MPESA, integration_type="PAYMENT", request_payload={"a": 1},
                           response_payload={"ok": True}, status=IntegrationLogStatus.SUCCESS)
        await svc.log_call(db, provider=IntegrationProvider.MPESA, integration_type="PAYMENT", status=IntegrationLogStatus.FAILED,
                           error_message="boom")
        await usage.record_usage(db, "EMAIL_SYNC", calls=1, rows=40, bytes_=2048)
        await db.commit()
        rep = {r["connector"]: r for r in await usage.usage_report(db, 7)}
        assert rep["MPESA_DARAJA"]["calls"] == 2 and rep["MPESA_DARAJA"]["errors"] == 1 and rep["MPESA_DARAJA"]["bytes"] > 0
        assert "MPESA" not in rep                                       # INT-R018: metered under the registry's name
        assert rep["EMAIL_SYNC"]["rows"] == 40 and rep["EMAIL_SYNC"]["bytes"] == 2048

        await usage.record_cost(db, "AFRICAS_TALKING_SMS", "sms", "0.8000", "KES", "msg-1")
        await usage.record_cost(db, "AFRICAS_TALKING_SMS", "sms", "1.2000", "KES", "msg-2")
        await usage.record_cost(db, "TWILIO_SMS", "sms", "0.05", "USD", "msg-3")
        with pytest.raises(ValueError):
            await usage.record_cost(db, "X", "api", "-1")
        await db.commit()
        rpt = await usage.cost_report(db, 30)
        sms = {(r["connector"], r["currency"]): r["amount"] for r in rpt["by_source"] if r["source"] == "sms"}
        assert sms == {("AFRICAS_TALKING_SMS", "KES"): "2.0000", ("TWILIO_SMS", "USD"): "0.0500"}
        assert rpt["totals"]["KES"] == "2.0000" and rpt["totals"]["USD"] == "0.0500"          # currencies are never mixed

        r1 = await usage.reconcile(db, "META_ADS", 10, 10, now - timedelta(days=1), now)
        r2 = await usage.reconcile(db, "WEBHOOKS", 10, 7, now - timedelta(days=1), now, {"dead_letter": 3})
        r3 = await usage.reconcile(db, "WEBHOOKS", 5, 6, now - timedelta(days=1), now)
        assert (r1.status, r2.status, r2.difference, r3.status) == ("MATCHED", "MISMATCH", 3, "MISMATCH")
        defaults = await usage.collect_defaults(db, 1)
        assert {d.connector for d in defaults} == {"WEBHOOKS", "ECOMMERCE_SYNC"}
        await db.commit()
        rep2 = await usage.reconciliation_report(db, 7)
        assert any(r["connector"] == "WEBHOOKS" and r["detail"] == {"dead_letter": 3} for r in rep2)
        for t in ("integration_usage", "integration_cost_ledger", "integration_reconciliation"):
            await db.execute(text(f"DELETE FROM {t}"))
        await db.execute(text("DELETE FROM integration_logs WHERE provider = 'MPESA'"))
        await db.commit()


@pytest.mark.connector_gate   # INT-N019: the unmetered list follows what is switched on, so the real defaults apply here
async def test_r018_costs_are_billed_once_marked_actual_or_estimated_scoped_and_unmetered_connectors_listed():
    """INT-R018: a re-delivered bill is one ledger row; every figure says whether it is the provider's or the ERP's estimate; another
    company's AI usage is not in this company's report; console runs are counted apart from provider calls; live connectors that
    record no cost are listed as not metered instead of reading as free."""
    import uuid
    from sqlalchemy import select, text
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationCostEntry
    from app.services import integration_usage_service as usage

    other, tag = uuid.uuid4(), "r018-" + uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        await db.execute(text(
            "INSERT INTO companies (id, name, short_code, country, base_currency, is_active, is_default, created_at, updated_at) "
            "VALUES (:i, 'M60 R018 co', :c, 'Kenya', 'KES', TRUE, FALSE, now(), now())"), {"i": other, "c": f"R{uuid.uuid4().hex[:6]}"})
        await db.commit()
    ai_row = ("INSERT INTO ai_usage_log (id, provider, model, source, prompt_tokens, completion_tokens, cost, latency_ms, outcome, "
              "attempt, agent_id) VALUES (gen_random_uuid(), 'sim', :m, 'PROVIDER', 1, 1, :c, 1, 'OK', 1, :t)")
    try:
        async with AsyncSessionLocal() as db:
            with company_context(other):
                await db.execute(text(ai_row), {"m": "other-co", "c": "7.000000", "t": tag})
                await db.commit()
        async with AsyncSessionLocal() as db:
            await db.execute(text(ai_row), {"m": "this-co", "c": "0.500000", "t": tag})
            assert await usage.record_cost(db, "AFRICAS_TALKING_SMS", "sms", "0.8", "KES", tag + "-msg") is True
            assert await usage.record_cost(db, "AFRICAS_TALKING_SMS", "sms", "0.8", "KES", tag + "-msg") is False   # same bill again
            assert await usage.record_cost(db, "AI_PROVIDERS", "image", "0.04", "USD", tag + "-img", basis="estimated") is True
            with pytest.raises(ValueError):
                await usage.record_cost(db, "AI_PROVIDERS", "image", "0.04", "USD", basis="guess")
            await usage.record_usage(db, "EMAIL_SYNC", calls=0, runs=1, rows=3)
            await usage.record_usage(db, "EMAIL_SYNC", calls=2)
            await db.commit()
            n = (await db.execute(select(IntegrationCostEntry).where(IntegrationCostEntry.reference == tag + "-msg"))).scalars().all()
            assert len(n) == 1 and n[0].basis == "actual"

            rpt = await usage.cost_report(db, 1)
            rows = {(r["source"], r["connector"], r["currency"]): r for r in rpt["by_source"]}
            assert rows[("sms", "AFRICAS_TALKING_SMS", "KES")]["amount"] == "0.8000"
            assert rows[("sms", "AFRICAS_TALKING_SMS", "KES")]["basis"] == "actual"
            assert rows[("image", "AI_PROVIDERS", "USD")]["basis"] == "estimated"
            assert rows[("ai", "AI_PROVIDERS", "USD")] == {"source": "ai", "connector": "AI_PROVIDERS", "currency": "USD",
                                                           "amount": "0.5000", "basis": "estimated"}   # not the other company's 7
            unmetered = {u["connector"] for u in rpt["unmetered"]}
            assert {"MPESA_DARAJA", "WHATSAPP", "STRIPE", "BRAND_VAULT"} <= unmetered
            assert not unmetered & {"AFRICAS_TALKING_SMS", "TWILIO_SMS", "AI_PROVIDERS", "META_ADS",   # metered
                                    "GMAIL_SYNC", "SENDGRID", "FORMULAB"}                           # disabled / planned / internal
            email = {r["connector"]: r for r in await usage.usage_report(db, 1)}["EMAIL_SYNC"]
            assert (email["runs"], email["calls"], email["rows"]) == (1, 2, 3)
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(text("DELETE FROM ai_usage_log WHERE agent_id = :t"), {"t": tag})
            await db.execute(text("DELETE FROM integration_cost_ledger WHERE reference LIKE :t"), {"t": tag + "%"})
            await db.execute(text("DELETE FROM integration_usage"))
            await db.execute(text("DELETE FROM companies WHERE id = :i"), {"i": other})
            await db.commit()


async def test_config_versioning_upgrade_rollback_compatibility_and_dependency_guard(monkeypatch):
    import json
    from types import SimpleNamespace
    from fastapi import HTTPException
    from sqlalchemy import select, text, update
    from app.api.v1.endpoints.integrations import _ensure_seed
    from app.core import integration_capabilities as caps
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import ConnectorRegistry, PluginLifecycleAction as A
    from app.services import integration_service as svc

    async with AsyncSessionLocal() as db:
        await _ensure_seed(db)
        row = await svc.install_plugin(db, connector_code="woocommerce", tenant_key="m60-v", environment="sandbox",
                                       config={"note": "v1"})
        await svc.update_plugin_config(db, connector_code="woocommerce", tenant_key="m60-v", config={"note": "v2"})
        await db.commit()
        versions = await svc.list_config_versions(db, "woocommerce", "m60-v")
        assert [v.version_no for v in versions] == [2, 1] and json.loads(versions[1].config_json)["note"] == "v1"

        # connector upgrade: a new connector version is installed and recorded as version 3
        await db.execute(update(ConnectorRegistry).where(ConnectorRegistry.connector_code == "woocommerce").values(current_version="1.1.0"))
        await db.commit()
        up = await svc.transition_plugin(db, connector_code="woocommerce", action=A.UPDATE, tenant_key="m60-v")
        await db.commit()
        assert up.installed_version == "1.1.0" and (await svc.list_config_versions(db, "woocommerce", "m60-v"))[0].version_no == 3

        # rollback to version 1: config and connector version are restored, history keeps growing
        rb = await svc.rollback_plugin_config(db, connector_code="woocommerce", version_no=1, tenant_key="m60-v")
        await db.commit()
        assert json.loads(rb.config_json)["note"] == "v1" and rb.installed_version == "1.0.0"
        newest = (await svc.list_config_versions(db, "woocommerce", "m60-v"))[0]
        assert newest.version_no == 4 and newest.reason == "rollback to version 1"
        with pytest.raises(HTTPException) as e:
            await svc.rollback_plugin_config(db, connector_code="woocommerce", version_no=99, tenant_key="m60-v")
        assert e.value.status_code == 404

        # compatibility: a connector that needs a newer ERP is refused on install and on upgrade
        from dataclasses import replace
        woo = caps.get_integration_capability("WOOCOMMERCE")
        monkeypatch.setitem(caps._CAPABILITY_BY_PROVIDER, "WOOCOMMERCE", replace(woo, min_erp_version="9.0.0"))
        monkeypatch.setattr(caps, "CAPABILITIES", tuple(replace(woo, min_erp_version="9.0.0") if c.provider == "WOOCOMMERCE" else c for c in caps.CAPABILITIES))
        with pytest.raises(HTTPException) as e:
            await svc.transition_plugin(db, connector_code="woocommerce", action=A.UPDATE, tenant_key="m60-v")
        assert e.value.status_code == 400 and "9.0.0" in str(e.value.detail)
        await db.rollback()
        monkeypatch.undo()
        assert svc.parse_version("1.10.0") > svc.parse_version("1.9.9") and svc.parse_version("0.1.0") < svc.parse_version("1.0")

        # dependency map + guard: audience sync needs the ad platforms; a needed connector cannot be removed
        dm = await svc.dependency_map(db, "m60-v")
        nodes = {n["connector_code"]: n for n in dm["nodes"]}
        assert "meta_ads" in nodes["audience_sync"]["depends_on"] and "audience_sync" in nodes["meta_ads"]["required_by"]
        assert {"from": "audience_sync", "to": "meta_ads"} in dm["edges"]
        await svc.install_plugin(db, connector_code="meta_ads", tenant_key="m60-v", environment="sandbox")
        for dep in ("google_ads", "linkedin_ads", "tiktok_ads"):
            await svc.install_plugin(db, connector_code=dep, tenant_key="m60-v", environment="sandbox")
        await svc.install_plugin(db, connector_code="audience_sync", tenant_key="m60-v", environment="sandbox")
        await db.commit()
        with pytest.raises(HTTPException) as e:
            await svc.transition_plugin(db, connector_code="meta_ads", action=A.DISABLE, tenant_key="m60-v")
        assert e.value.status_code == 400 and "audience_sync" in str(e.value.detail)
        await db.rollback()
        await svc.transition_plugin(db, connector_code="audience_sync", action=A.UNINSTALL, tenant_key="m60-v")
        await svc.transition_plugin(db, connector_code="meta_ads", action=A.DISABLE, tenant_key="m60-v")     # now allowed
        await db.commit()
        for t in ("integration_config_versions", "integration_plugin_installations", "integration_plugin_lifecycle_events"):
            try:
                await db.execute(text(f"DELETE FROM {t} WHERE tenant_key = 'm60-v'"))
            except Exception:
                await db.rollback()
        await db.commit()


async def test_r017_half_open_probe_claim_survives_an_operation_that_rolls_back(monkeypatch):
    """INT-R017: when the cooldown ends, the console run's probe claim (HALF_OPEN) is committed before the operation, so an operation
    that rolls back its session does not hand a second probe to the next caller."""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal
    from app.services import integration_console_service as console, integration_resilience as res

    seen = {}
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("DELETE FROM integration_circuit_state"))
            await db.execute(text("DELETE FROM integration_logs WHERE reference LIKE 'console:%'"))
            for _ in range(res.FAILURE_THRESHOLD):
                await res.record_failure(db, "CBK_FOREX", "down")
            await db.execute(text("UPDATE integration_circuit_state SET next_attempt_at = :p WHERE connector = 'CBK_FOREX'"),
                             {"p": datetime.now(timezone.utc) - timedelta(seconds=1)})       # cooldown is over: one probe may run
            await db.commit()

            async def probe_that_rolls_back(db_, user):
                await db_.rollback()                                  # e.g. a provider call path that resets its session
                async with AsyncSessionLocal() as other:
                    seen["second_caller_allowed"] = (await res.before_call(other, "CBK_FOREX"))[0]
                    await other.rollback()
                return False, {}, "HTTP 503"
            monkeypatch.setitem(console.SYNC_OPS, "CBK_FOREX", probe_that_rolls_back)
            out = await console.run_sync(db, "CBK_FOREX", SimpleNamespace(id=None))
            assert out["status"] == "FAILED"
            assert seen["second_caller_allowed"] is False
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(text("DELETE FROM integration_circuit_state"))
            await db.execute(text("DELETE FROM integration_logs WHERE reference LIKE 'console:%'"))
            await db.commit()


async def test_r014_brand_vault_formulab_packlab_health_comes_from_their_own_sync_state():
    """INT-R014: the console shows the ecosystem servers from their own sync state (no integration_logs rows exist for them)."""
    import uuid
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import delete, text
    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.m60_brand_vault import VaultSyncState
    from app.services import integration_console_service as console, provider_credentials as pc

    async def rows(db):
        return {r["provider"]: r for r in (await console.overview(db))["connectors"]}
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        try:
            await db.execute(delete(VaultSyncState))
            await db.execute(text("UPDATE service_accounts SET is_active = false WHERE app IN ('formulab', 'packlab')"))
            r = await rows(db)
            assert r["BRAND_VAULT"]["health"] == "NOT_CONNECTED" and r["FORMULAB"]["health"] == "NOT_CONNECTED"
            assert r["PACKLAB"]["credentials"] == "NOT_SET"
            await pc.save(db, "brand_vault", {"base_url": "http://vault.test", "api_key": "m60-r014-key"}, None, commit=False)
            st = VaultSyncState(feed_cursor=0, last_poll_at=now, last_ok_at=now - timedelta(minutes=5), last_error="Vault feed answered 503")
            db.add(st)
            cid = (await db.execute(text("SELECT app_default_company_id()"))).scalar()
            head = (await db.execute(text("SELECT COALESCE(max(sequence), 0) FROM sync_change_events "
                                          "WHERE company_id = app_default_company_id()"))).scalar()
            db.add(ServiceAccount(name="POVU FormuLab", client_id=f"formulab-r014-{uuid.uuid4().hex[:6]}", app="formulab", company_id=cid,
                                  scopes=["feed.read"], is_active=True, last_feed_at=now - timedelta(minutes=2),
                                  acked_sequence=head, acked_at=now - timedelta(minutes=2)))   # INT-N015: health follows the ack
            await db.flush()
            r = await rows(db)
            assert r["BRAND_VAULT"]["health"] == "FAILING" and "503" in r["BRAND_VAULT"]["last_error"]
            assert r["FORMULAB"]["health"] == "HEALTHY" and r["FORMULAB"]["credentials"] == "SET"
            assert r["PACKLAB"]["health"] == "NOT_CONNECTED"
            st.last_ok_at, st.last_error = now, None
            await db.flush()
            assert (await rows(db))["BRAND_VAULT"]["health"] == "HEALTHY"
        finally:
            await db.rollback()


async def test_r023_stored_payloads_mask_personal_data_and_old_sync_inputs_are_dropped():
    """INT-R023: integration log payloads masked credentials only (an M-Pesa callback kept the payer's phone, a request the
    customer's e-mail) and a data-sync run kept its source rows for ever. Now log payloads, endpoint and error are masked for
    personal data too, and a finished run's stored input is dropped after SYNC_INPUT_RETENTION_DAYS (replay is then refused)."""
    import json
    import uuid
    from sqlalchemy import select, update
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    from app.models.integrations import IntegrationLog, IntegrationLogStatus, IntegrationProvider
    from app.services import data_sync_service as dss
    from app.services import hub_tick
    from app.services import integration_service as svc
    from app.services.data_sync_service import SyncError
    ref = f"r023-{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as db:
        await svc.log_call(db, provider=IntegrationProvider.MPESA, integration_type="PAYMENT", endpoint="callback?token=s3cr3tvalue",
                           request_payload={"phone": "254712345678", "email": "duka@povu.example", "amount": 1500},
                           response_payload={"Body": {"CallbackMetadata": {"Item": [{"Name": "PhoneNumber", "Value": 254708374149}]}}},
                           status=IntegrationLogStatus.FAILED, error_message="payer 0712345678 not found", reference=ref)
        await db.commit()
        row = (await db.execute(select(IntegrationLog).where(IntegrationLog.reference == ref))).scalar_one()
        stored = " ".join([row.endpoint, row.request_payload, row.response_payload, row.error_message])
        for leak in ("254712345678", "duka@", "254708374149", "0712345678", "s3cr3tvalue"):
            assert leak not in stored, (leak, stored)
        assert json.loads(row.request_payload)["amount"] == 1500 and "***678" in row.request_payload

        sync = SyncDefinition(name=f"POVU r023 {ref}", source_kind="UPLOAD", target="customers", key_field="code",
                              mapping=[{"target": "code", "source": "code"}])
        db.add(sync)
        await db.flush()
        runs = []
        for status, age in (("SUCCESS", 91), ("SUCCESS", 10), ("RETRY_PENDING", 91)):
            r = SyncRun(sync_id=sync.id, version=1, status=status, counts={})
            dss.store_input(r, [{"code": "C-POVU-1", "phone": "0712345678"}])
            db.add(r)
            await db.flush()
            await db.execute(update(SyncRun).where(SyncRun.id == r.id).values(finished_at=dss._now() - timedelta(days=age)))
            runs.append(r.id)
        await db.commit()
    async with AsyncSessionLocal() as db:
        assert await dss.purge_old_inputs(db) >= 1
        await db.commit()
        got = {r.id: r for r in (await db.execute(select(SyncRun).where(SyncRun.id.in_(runs)))).scalars()}
        assert got[runs[0]].input is None and got[runs[0]].input_rows == 1 and got[runs[0]].input_sha256
        assert got[runs[1]].input and got[runs[2]].input                      # recent, and still waiting to resume: kept
        with pytest.raises(SyncError) as e:
            await dss.load_input(db, got[runs[0]])
        assert e.value.status == 409 and "not stored" in str(e.value)
        with pytest.raises(ValueError):
            await dss.purge_old_inputs(db, days=0)
    assert "sync_input_retention" in hub_tick.DAILY


async def test_n015_formulab_health_follows_what_each_client_applied_not_what_it_read():
    """INT-N015: the console called FormuLab/PackLab healthy when a service account had read the feed recently, although a client
    that reads but never applies (acknowledges) the changes falls further behind. Health now follows each client's acknowledgement:
    a client with changes not applied for longer than the SLA makes the connector fail by name, even while another client is fine."""
    import uuid
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_identity import ServiceAccount
    from app.services import integration_console_service as console

    async def row(db):
        return {r["provider"]: r for r in (await console.overview(db))["connectors"]}["FORMULAB"]
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        try:
            await db.execute(text("UPDATE service_accounts SET is_active = false WHERE app IN ('formulab', 'packlab')"))
            cid = (await db.execute(text("SELECT app_default_company_id()"))).scalar()
            head = int((await db.execute(text("SELECT COALESCE(max(sequence), 0) FROM sync_change_events"))).scalar()) + 1
            await db.execute(text("INSERT INTO sync_change_events (entity, record_id, op, sequence, company_id) "
                                  "VALUES ('product', :r, 'upsert', :q, :c)"), {"r": uuid.uuid4(), "q": head, "c": cid})
            fine = ServiceAccount(name="POVU FormuLab Nairobi", client_id=f"formulab-n015a-{uuid.uuid4().hex[:6]}", app="formulab",
                                  company_id=cid, scopes=["feed.read"], is_active=True, last_feed_at=now, last_feed_sequence=head,
                                  acked_sequence=head, acked_at=now - timedelta(minutes=1))
            stuck = ServiceAccount(name="POVU FormuLab Mombasa", client_id=f"formulab-n015b-{uuid.uuid4().hex[:6]}", app="formulab",
                                   company_id=cid, scopes=["feed.read"], is_active=True, last_feed_at=now, last_feed_sequence=head,
                                   acked_sequence=head - 1, acked_at=now - timedelta(hours=3))
            db.add_all([fine, stuck])
            await db.flush()
            r = await row(db)
            assert r["health"] == "FAILING" and "POVU FormuLab Mombasa" in (r["last_error"] or ""), r
            stuck.acked_sequence, stuck.acked_at = head, now
            await db.flush()
            r = await row(db)
            assert r["health"] == "HEALTHY" and r["last_error"] is None, r
        finally:
            await db.rollback()


@pytest.mark.connector_gate
async def test_n019_actual_replaces_estimate_totals_split_by_basis_and_switched_on_connectors_count_as_unmetered():
    """INT-N019: an estimate recorded first kept the provider's actual bill for the same send out (on conflict do nothing); the total
    added provider bills and the ERP's own estimates without saying so; a connector an administrator switched on (default disabled)
    was missing from the not-metered list; and the detached ledger entry reported success for a bill already recorded."""
    import uuid
    from decimal import Decimal
    from sqlalchemy import select, text
    from app.core import integration_capabilities as caps
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationCostEntry
    from app.services import integration_usage_service as usage
    tag = "n019-" + uuid.uuid4().hex[:8]
    try:
        async with AsyncSessionLocal() as db:
            assert await usage.record_cost(db, "AI_PROVIDERS", "image", "0.04", "USD", tag, basis="estimated") is True
            assert await usage.record_cost(db, "AI_PROVIDERS", "image", "0.05", "USD", tag, basis="actual") is True    # the real bill
            assert await usage.record_cost(db, "AI_PROVIDERS", "image", "0.04", "USD", tag, basis="estimated") is False
            assert await usage.record_cost(db, "AI_PROVIDERS", "image", "0.09", "USD", tag, basis="actual") is False   # billed once
            await usage.record_cost(db, "TWILIO_SMS", "sms", "0.10", "USD", tag + "-sms")
            await db.commit()
            rows = (await db.execute(select(IntegrationCostEntry).where(IntegrationCostEntry.reference == tag))).scalars().all()
            assert [(Decimal(r.amount), r.basis) for r in rows] == [(Decimal("0.05"), "actual")]
            rpt = await usage.cost_report(db, 1)
            assert rpt["totals_basis"] == "actual + estimated"
            by = rpt["totals_by_basis"]
            assert Decimal(by["actual"]["USD"]) + Decimal(by["estimated"].get("USD", "0")) == Decimal(rpt["totals"]["USD"])
            assert Decimal(by["actual"]["USD"]) >= Decimal("0.15")
            assert "GMAIL_SYNC" not in {u["connector"] for u in rpt["unmetered"]}
            caps.FORCE_ENABLED.add("GMAIL_SYNC")                     # an administrator switched it on
            try:
                assert "GMAIL_SYNC" in {u["connector"] for u in usage.unmetered_connectors()}
            finally:
                caps.FORCE_ENABLED.discard("GMAIL_SYNC")
        assert await usage.record_cost_detached("TWILIO_SMS", "sms", "0.10", "USD", tag + "-sms") is False      # already recorded
        assert await usage.record_cost_detached("TWILIO_SMS", "sms", "0.10", "USD", tag + "-sms2") is True
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(text("DELETE FROM integration_cost_ledger WHERE reference LIKE :t"), {"t": tag + "%"})
            await db.commit()
