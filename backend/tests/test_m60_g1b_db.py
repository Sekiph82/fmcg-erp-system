"""M60 G1b on a disposable PostgreSQL (M60_DB=1): connection probes that read the ERP's own tables, central credentials,
cost ledger writers, console manual syncs and the audited enable/disable of disabled connectors."""
import os
import uuid
from types import SimpleNamespace

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.core.provider_http import set_test_transport
    set_test_transport(None)
    if os.environ.get("M60_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_probes_read_the_sso_warehouse_and_card_tables(monkeypatch, tmp_path):
    from sqlalchemy import delete
    from app.core.config import settings
    from app.core.provider_http import set_test_transport
    from app.db.session import AsyncSessionLocal
    from app.models.identity import SSOConfig
    from app.models.m48_payments import CardProviderConfig
    from app.models.warehouse_export import ExportTarget
    from app.services import card_payment_service as cps, connector_test_service as cts, sso_service
    from tests.provider_sim.flutterwave_app import SIM_PUBLIC, SIM_SECRET, create_flutterwave_app
    from tests.provider_sim.oidc_app import ISSUER, create_oidc_app

    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    tag = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        for key in ("SSO", "WAREHOUSE_EXPORT", "FLUTTERWAVE"):
            assert (await cts.test_connection(db, key))["state"] == cts.NOT_CONFIGURED, key
        db.add(SSOConfig(name=f"POVU IdP {tag}", issuer=ISSUER, client_id="povu-client", client_secret=sso_service.encrypt("povu-secret"),
                         active=True))
        db.add(ExportTarget(name=f"m60-g1b-{tag}", kind="LOCAL_DIR", config={"dir": str(tmp_path / "dw")}, active=True))
        await cps.save_flutterwave_config(db, SimpleNamespace(id=None, username="t", email="t@povu.example"), "SANDBOX",
                                          SIM_PUBLIC, SIM_SECRET, base_url="http://flutterwave-sim.test/v3")
        await db.commit()
        try:
            set_test_transport(httpx.ASGITransport(app=create_oidc_app("povu-client", "povu-secret")))
            assert (await cts.test_connection(db, "SSO"))["state"] == cts.OK
            set_test_transport(httpx.ASGITransport(app=create_oidc_app("povu-client", "different")))
            assert (await cts.test_connection(db, "SSO"))["state"] == cts.AUTH_FAILED
            assert (await cts.test_connection(db, "WAREHOUSE_EXPORT"))["state"] == cts.OK
            assert (tmp_path / "dw").is_dir()
            set_test_transport(httpx.ASGITransport(app=create_flutterwave_app()))
            assert (await cts.test_connection(db, "FLUTTERWAVE"))["state"] == cts.OK
        finally:
            set_test_transport(None)
            await db.execute(delete(SSOConfig).where(SSOConfig.name.like(f"%{tag}")))
            await db.execute(delete(ExportTarget).where(ExportTarget.name.like(f"%{tag}")))
            await db.execute(delete(CardProviderConfig).where(CardProviderConfig.provider == "FLUTTERWAVE"))
            await db.commit()


async def test_central_store_ai_object_storage_and_bank_api_sections(monkeypatch):
    """AI keys, the S3 store and bank entries entered in the ERP: encrypted at rest, applied to settings, env stays the fallback."""
    import json
    from fastapi import HTTPException
    from sqlalchemy import delete, select
    from app.core.config import COMPANY_OVERLAYS, settings
    from app.db.session import AsyncSessionLocal
    from app.models.utilities import SystemConfig
    from app.services import bank_adapters, m51_storage, provider_credentials as pc

    monkeypatch.setattr(settings, "BANK_API_CONFIGS_JSON", json.dumps({"kcb": {
        "base_url": "https://kcb.example/v1", "token_url": "https://kcb.example/oauth", "client_id_env": "KCB_ID", "client_secret_env": "KCB_SECRET"}}))
    entry = {"equity": {"base_url": "https://api.equity.example/v1", "token_url": "https://api.equity.example/oauth",
                        "client_id": "povu-client", "client_secret": "EQUITY-SECRET-1"}}
    keys = [pc.KEY_PREFIX + n for n in ("ai", "object_storage", "bank_api")]
    async with AsyncSessionLocal() as db:
        await db.execute(delete(SystemConfig).where(SystemConfig.key.in_(keys)))
        await db.commit()
        try:
            st = {p["provider"]: p for p in await pc.status(db)}
            assert not st["ai"]["configured"] and not st["object_storage"]["configured"]
            assert [e["credentials_ref"] for e in st["bank_api"]["entries"]] == ["kcb"]        # env entry visible before anything is typed

            await pc.save(db, "ai", {"anthropic_api_key": "sk-ant-povu-1", "provider": "anthropic"}, None)
            await pc.save(db, "object_storage", {"backend": "s3", "endpoint": "https://minio.povu.example", "bucket": "povu-media",
                                                 "access_key": "povu-ak", "secret_key": "POVU-S3-SECRET"}, None)
            await pc.save(db, "bank_api", {"configs_json": json.dumps(entry)}, None)
            await db.commit()

            assert settings.ANTHROPIC_API_KEY == "sk-ant-povu-1" and settings.AI_CONFIGURED
            assert m51_storage.cfg("M51_S3_BUCKET", "") == "povu-media" and m51_storage.cfg("M51_S3_SECRET_KEY", "") == "POVU-S3-SECRET"
            adapter = bank_adapters.load_adapter("equity", settings)                              # typed in the ERP
            assert adapter.cfg["client_id"] == "povu-client"
            assert isinstance(bank_adapters.load_adapter("kcb", settings), bank_adapters.GenericOAuth2RestAdapter)   # env bank still there

            st = {p["provider"]: p for p in await pc.status(db)}
            assert st["ai"]["configured"] and st["object_storage"]["configured"] and st["bank_api"]["configured"]
            assert {(e["credentials_ref"], e["source"]) for e in st["bank_api"]["entries"]} == {("equity", "erp"), ("kcb", "env")}
            assert next(f for f in st["bank_api"]["fields"] if f["field"] == "configs_json")["multiline"] is True
            shown = json.dumps(st)
            for secret in ("sk-ant-povu-1", "POVU-S3-SECRET", "EQUITY-SECRET-1"):
                assert secret not in shown

            rows = {r.key: r.value for r in (await db.execute(select(SystemConfig).where(SystemConfig.key.in_(keys)))).scalars()}
            assert len(rows) == 3 and all("SECRET" not in v and "sk-ant" not in v for v in rows.values())   # encrypted at rest
            await pc.save(db, "ai", {"anthropic_api_key": ""}, None)                              # blank secret keeps the stored one
            assert settings.ANTHROPIC_API_KEY == "sk-ant-povu-1"

            for provider, bad in (("bank_api", {"configs_json": "{\"x\": {}}"}), ("ai", {"provider": "skynet"}),
                                  ("object_storage", {"backend": "ftp"}), ("object_storage", {"endpoint": "minio"})):
                with pytest.raises(HTTPException) as e:
                    await pc.save(db, provider, bad, None)
                assert e.value.status_code == 422
        finally:
            await db.rollback()
            await db.execute(delete(SystemConfig).where(SystemConfig.key.in_(keys)))
            await db.commit()
            await pc.apply(db)
            COMPANY_OVERLAYS.clear()


async def test_sms_sends_and_live_image_generation_write_to_the_cost_ledger(monkeypatch):
    from sqlalchemy import delete, select, text
    from app.core.config import settings
    from app.core.provider_http import set_test_transport
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationCostEntry
    from app.services import integration_usage_service as usage, m51_image_gen as ig, sms_sender
    from tests.m51_media_common import clean_scan, client_for, ensure_tables, setv, staff, use_image_sim
    from tests.provider_sim import sms_app

    ref = uuid.uuid4().hex[:8]
    # 1. Africa's Talking: the carrier's own price ("KES 0.8000") becomes a ledger entry; Twilio unpriced -> none
    set_test_transport(httpx.ASGITransport(app=sms_app.create_app()))
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    for k, v in sms_app.sim_settings("http://sms.test", "africastalking").items():
        monkeypatch.setattr(settings, k, v)
    sent = await sms_sender.send_text("+254711000001", f"POVU: order {ref} is on the way.")
    for k, v in sms_app.sim_settings("http://sms.test", "twilio").items():
        monkeypatch.setattr(settings, k, v)
    await sms_sender.send_text("+254711000001", f"POVU: order {ref} is on the way.")
    set_test_transport(None)
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(IntegrationCostEntry).where(IntegrationCostEntry.reference == sent["message_id"]))).scalars().all()
        assert len(rows) == 1 and rows[0].connector == "AFRICAS_TALKING_SMS" and rows[0].source == "sms"
        assert rows[0].amount == __import__("decimal").Decimal("0.8") and rows[0].currency == "KES"
        report = await usage.cost_report(db, 1)
        assert any(r["source"] == "sms" and r["currency"] == "KES" for r in report["by_source"])
        assert not (await db.execute(select(IntegrationCostEntry).where(IntegrationCostEntry.connector == "TWILIO_SMS"))).scalars().all()

    # 2. image generation: a SIMULATED provider costs nothing; the same call in LIVE mode is a ledger entry
    await ensure_tables()
    use_image_sim(monkeypatch)
    clean_scan(monkeypatch)
    setv(monkeypatch, "M51_IMAGE_PROVIDER", "simulator")
    setv(monkeypatch, "M51_IMAGE_MONTHLY_BUDGET_USD", 5.0)
    setv(monkeypatch, "M51_IMAGE_BACKOFF", 0)
    perms = ("marketing.view", "marketing.create", "marketing.edit")
    async with AsyncSessionLocal() as db:
        await db.execute(delete(IntegrationCostEntry).where(IntegrationCostEntry.source == "image"))
        await db.execute(text("DELETE FROM m51_image_usage"))
        maker = await staff(db, "maker", perms)
        await db.commit()

    async def image_entries():
        async with AsyncSessionLocal() as db:
            return (await db.execute(select(IntegrationCostEntry).where(IntegrationCostEntry.source == "image"))).scalars().all()
    async with client_for(maker) as c:
        body = {"title": "AllClean hero", "prompt": "POVU AllClean bottle on a bright kitchen counter, soft light", "product_skus": [],
                "idempotency_key": "g1b-sim-" + ref}
        assert (await c.post("/api/v1/media-studio/images", json=body)).json()["status"] == "GENERATED"
        assert await image_entries() == []
        real = ig.call_provider

        async def live(*a, **kw):
            img, meta, prov, _mode = await real(*a, **kw)
            return img, meta, prov, "LIVE"
        monkeypatch.setattr(ig, "call_provider", live)
        body["idempotency_key"] = "g1b-live-" + ref
        j = (await c.post("/api/v1/media-studio/images", json=body)).json()
        assert j["status"] == "GENERATED" and j["mode"] == "LIVE"
    entries = await image_entries()
    assert len(entries) == 1 and entries[0].connector == "AI_PROVIDERS" and entries[0].reference == j["id"] and entries[0].currency == "USD"
    assert entries[0].basis == "estimated"                    # INT-R018: the ERP's price table, not the provider's bill
    async with AsyncSessionLocal() as db:
        await db.execute(delete(IntegrationCostEntry).where(IntegrationCostEntry.source.in_(("image", "sms"))))
        await db.commit()


def _integrations_client(user):
    from fastapi import FastAPI
    from app.api.v1.endpoints.integrations import router
    from app.core.deps import get_current_user
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/integrations")
    app.dependency_overrides[get_current_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp.test")


async def test_console_manual_sync_for_data_sync_warehouse_export_and_calendar(monkeypatch, tmp_path):
    from sqlalchemy import delete, select
    from app.core.config import settings
    from app.core.provider_http import set_test_transport
    from app.db.session import AsyncSessionLocal
    from app.models.audit_log import AuditLog
    from app.models.data_sync import SyncDefinition
    from app.models.oauth_connection import OAuthConnection
    from app.models.warehouse_export import ExportJob, ExportTarget
    from app.services import calendar_sync_service as cal
    from tests.m51_media_common import staff

    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    monkeypatch.setattr(settings, "MICROSOFT_OAUTH_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "MICROSOFT_OAUTH_CLIENT_SECRET", "secret")
    tag = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        admin = await staff(db, "g1badmin", ("integrations.view", "integrations.edit", "crm.view_all", "crm.edit_all", "reports.admin",
                                             "sales.view", "sales.edit"))
        plain = await staff(db, "g1bplain", ("integrations.view", "integrations.edit"))
        sync = SyncDefinition(name=f"G1b push {tag}", direction="OUT", source_kind="HTTP_JSON", source_url="http://target.test/inbox",
                              target="customers", key_field="code", history=[], mapping=[{"target": "code", "source": "id"}])
        tgt = ExportTarget(name=f"g1b-dir-{tag}", kind="LOCAL_DIR", config={"dir": str(tmp_path / "dw")}, active=True)
        db.add_all([sync, tgt])
        await db.flush()
        job = ExportJob(target_id=tgt.id, dataset="customers", file_format="csv", known_ids=[], schema_cols=[])
        db.add(job)
        db.add(OAuthConnection(user_id=admin.id, provider="microsoft", purpose="calendar", status="CONNECTED", scopes=[]))
        await db.commit()
        sync_id, job_id = str(sync.id), str(job.id)
    set_test_transport(httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True})))
    try:
        async with _integrations_client(admin) as a, _integrations_client(plain) as p:
            # the console offers the items, only to people who may see them
            assert [t["id"] for t in (await a.get("/api/v1/integrations/console/DATA_SYNC/sync-targets")).json()] == [sync_id]
            assert [t["id"] for t in (await a.get("/api/v1/integrations/console/WAREHOUSE_EXPORT/sync-targets")).json()] == [job_id]
            assert (await p.get("/api/v1/integrations/console/DATA_SYNC/sync-targets")).status_code == 403
            assert (await p.get("/api/v1/integrations/console/WAREHOUSE_EXPORT/sync-targets")).status_code == 403
            rows = {r["provider"]: r for r in (await a.get("/api/v1/integrations/console")).json()["connectors"]}
            assert rows["DATA_SYNC"]["needs_target"] and rows["WAREHOUSE_EXPORT"]["needs_target"] and not rows["CALENDAR_SYNC"]["needs_target"]
            # the console does not offer a targeted connector to someone whose item list would be refused (no 403 from the screen)
            assert rows["DATA_SYNC"]["can_sync"] and rows["WAREHOUSE_EXPORT"]["can_sync"]
            prow = {r["provider"]: r for r in (await p.get("/api/v1/integrations/console")).json()["connectors"]}
            assert not prow["DATA_SYNC"]["can_sync"] and not prow["WAREHOUSE_EXPORT"]["can_sync"]
            assert prow["CALENDAR_SYNC"]["can_sync"] == rows["CALENDAR_SYNC"]["can_sync"]

            # data sync: a target is required; a person without the target's right is refused; the run is audited
            assert (await a.post("/api/v1/integrations/console/DATA_SYNC/sync")).status_code == 422
            assert (await p.post(f"/api/v1/integrations/console/DATA_SYNC/sync?target={sync_id}")).status_code == 403
            ok = await a.post(f"/api/v1/integrations/console/DATA_SYNC/sync?target={sync_id}")
            assert ok.status_code == 200 and ok.json()["status"] == "SUCCESS" and ok.json()["result"]["sync"] == f"G1b push {tag}"

            # warehouse export: reports.admin only; the file lands in the target folder
            assert (await p.post(f"/api/v1/integrations/console/WAREHOUSE_EXPORT/sync?target={job_id}")).status_code == 403
            assert (await a.post("/api/v1/integrations/console/WAREHOUSE_EXPORT/sync?target=not-an-id")).status_code == 422
            ok = await a.post(f"/api/v1/integrations/console/WAREHOUSE_EXPORT/sync?target={job_id}")
            assert ok.status_code == 200 and ok.json()["status"] == "SUCCESS", ok.text
            assert any((tmp_path / "dw").rglob("*.csv"))

            # calendar: only the caller's own connected Microsoft calendar; no connection = refused, never faked
            async def fake_sync(db, conn):
                return {"pushed": 2, "pulled": 3}
            monkeypatch.setattr(cal, "sync_connection", fake_sync)
            ok = await a.post("/api/v1/integrations/console/CALENDAR_SYNC/sync")
            assert ok.status_code == 200 and ok.json()["status"] == "SUCCESS" and ok.json()["result"] == {"accounts": 1, "pushed": 2, "rows": 3}
            assert (await p.post("/api/v1/integrations/console/CALENDAR_SYNC/sync")).status_code == 409
        async with AsyncSessionLocal() as db:
            events = {e for e in (await db.execute(select(AuditLog.event_type).where(AuditLog.target_id.in_((sync_id, job_id))))).scalars()}
            assert {"DATA_SYNC_RUN", "DW_JOB_RUN"} <= events
    finally:
        set_test_transport(None)
        async with AsyncSessionLocal() as db:
            await db.execute(delete(ExportJob).where(ExportJob.id == uuid.UUID(job_id)))
            await db.execute(delete(ExportTarget).where(ExportTarget.name == f"g1b-dir-{tag}"))
            await db.execute(delete(SyncDefinition).where(SyncDefinition.id == uuid.UUID(sync_id)))
            await db.execute(delete(OAuthConnection).where(OAuthConnection.user_id == admin.id))
            await db.commit()


@pytest.mark.connector_gate
async def test_disabled_connectors_are_switched_on_and_off_with_a_written_reason_and_production_stays_gated():
    from sqlalchemy import delete, select
    from app.core import integration_capabilities as caps
    from app.db.session import AsyncSessionLocal
    from app.models.audit_log import AuditLog
    from app.models.utilities import SystemConfig
    from app.services import connector_enablement as ce, provider_credentials as pc
    from tests.m51_media_common import staff

    async with AsyncSessionLocal() as db:
        owner = await staff(db, "g1bowner", ("integrations.view", "integrations.edit", "integrations.provider_keys"))
        admin = await staff(db, "g1badmin2", ("integrations.view", "integrations.edit", "integrations.admin"))
        plain = await staff(db, "g1bplain2", ("integrations.view", "integrations.edit"))
        await db.execute(delete(SystemConfig).where(SystemConfig.key.like(ce.KEY_PREFIX + "%")))
        await db.commit()
    gmail = "/api/v1/integrations/marketplace/gmail/enablement"
    try:
        async with _integrations_client(admin) as a, _integrations_client(plain) as p, _integrations_client(owner) as o:
            listing = (await a.get("/api/v1/integrations/marketplace/enablement")).json()
            assert listing["can_administer"] is True and not (await p.get("/api/v1/integrations/marketplace/enablement")).json()["can_administer"]
            by = {c["connector_code"]: c for c in listing["connectors"]}
            assert {"gmail", "google_calendar", "warehouse_cloud"} <= set(by) and not any(c["enabled"] for c in by.values())
            assert by["gmail"]["effective_status"] == "DISABLED"

            body = {"enabled": True, "reason": "Pilot with the Nairobi sales office mailbox"}
            assert (await p.post(gmail, json=body)).status_code == 403                                  # edit right alone is not enough
            assert (await a.post(gmail, json={"enabled": True, "reason": "too short"})).status_code == 422       # 9 characters
            assert (await a.post(gmail, json={"enabled": True, "reason": "   ok   "})).status_code == 422
            assert (await a.post("/api/v1/integrations/marketplace/mpesa_daraja/enablement", json=body)).status_code == 409   # not off by default
            assert (await a.post("/api/v1/integrations/marketplace/nope/enablement", json=body)).status_code == 404

            on = await a.post(gmail, json=body)
            assert on.status_code == 200 and on.json()["enabled"] and on.json()["effective_status"] == "SANDBOX_READY"
            assert on.json()["reason"] == body["reason"] and on.json()["by"].startswith("g1badmin2")
            assert on.json()["can_execute_in_production"] is False and on.json()["production_blocked_reason"]   # production still gated
            cap = caps.get_integration_capability("GMAIL_SYNC")
            assert caps.can_execute_in_environment(cap, environment="development") and not caps.can_execute_in_environment(cap, environment="production")

            market = {m["connector_code"]: m for m in (await a.get("/api/v1/integrations/marketplace")).json()}
            assert market["gmail"]["status"] == "beta" and market["google_calendar"]["status"] == "coming_soon"
            async with AsyncSessionLocal() as db:                                                         # another worker: reload from the database
                caps.ENABLED_OVERRIDES.clear()
                await pc.apply(db)
            assert caps.is_enabled_override("GMAIL_SYNC")

            off = await o.post(gmail, json={"enabled": False, "reason": "Pilot finished, back to Microsoft 365"})   # provider-keys owner may too
            assert off.status_code == 200 and not off.json()["enabled"] and off.json()["effective_status"] == "DISABLED"
            assert not caps.can_execute_in_environment(cap, environment="development")
        async with AsyncSessionLocal() as db:
            ev = (await db.execute(select(AuditLog).where(AuditLog.target_id == "GMAIL_SYNC").order_by(AuditLog.created_at))).scalars().all()
            assert [e.event_type for e in ev][-2:] == ["CONNECTOR_ENABLED", "CONNECTOR_DISABLED"]
            assert ev[-2].details["reason"] == body["reason"] and ev[-2].details["enabled_before"] is False and ev[-1].details["enabled_before"] is True
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(SystemConfig).where(SystemConfig.key.like(ce.KEY_PREFIX + "%")))
            await db.execute(delete(AuditLog).where(AuditLog.target_id == "GMAIL_SYNC", AuditLog.event_type.like("CONNECTOR_%")))
            await db.commit()
            caps.ENABLED_OVERRIDES.clear()
            await pc.apply(db)


@pytest.mark.connector_gate
async def test_off_by_default_adapters_refuse_at_runtime_until_enabled_and_again_after_disabling(monkeypatch):
    from fastapi import FastAPI
    from sqlalchemy import delete
    from app.api.v1.endpoints.warehouse_exports import router as dw_router
    from app.core import integration_capabilities as caps
    from app.core.config import settings
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.models.audit_log import AuditLog
    from app.models.oauth_connection import OAuthConnection
    from app.models.utilities import SystemConfig
    from app.models.warehouse_export import ExportTarget
    from app.services import connector_enablement as ce, oauth_service as oauth, warehouse_export_service as wes
    from tests.m51_media_common import staff
    from tests.provider_sim.app import sim_settings

    assert not caps.FORCE_ENABLED                                         # this test runs with the real default
    for k, v in sim_settings("http://sim.test").items():
        monkeypatch.setattr(settings, k, v)
    tag = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        admin = await staff(db, "g1bgate", ("integrations.view", "integrations.edit", "integrations.admin", "reports.admin"))
        await db.execute(delete(SystemConfig).where(SystemConfig.key.like(ce.KEY_PREFIX + "%")))
        tgt = ExportTarget(name=f"g1b-sf-{tag}", kind="SNOWFLAKE", config={}, secret=None, active=True)
        db.add(tgt)
        await db.commit()
        tid = str(tgt.id)
    dw = FastAPI()
    dw.include_router(dw_router, prefix="/api/v1/warehouse-exports")
    dw.dependency_overrides[get_current_user] = lambda: admin
    dwc = httpx.AsyncClient(transport=httpx.ASGITransport(app=dw), base_url="http://erp.test")

    async def switch(c, code, on, reason):
        r = await c.post(f"/api/v1/integrations/marketplace/{code}/enablement", json={"enabled": on, "reason": reason})
        assert r.status_code == 200, r.text

    async def google_start(purpose):
        async with AsyncSessionLocal() as db:
            try:
                return await oauth.start(db, admin.id, "google", purpose), None
            except oauth.OAuthError as e:
                return None, (e.status_code, e.code)
    try:
        async with _integrations_client(admin) as a, dwc:
            # disabled (the shipped default): refused with connector_disabled, nothing is contacted
            assert (await google_start("mail"))[1] == (409, "connector_disabled")
            assert (await google_start("calendar"))[1] == (409, "connector_disabled")
            r = await dwc.post(f"/api/v1/warehouse-exports/targets/{tid}/test")
            assert r.status_code == 409 and r.json()["detail"]["code"] == "connector_disabled"
            async with AsyncSessionLocal() as db:
                with pytest.raises(wes.ConnectorDisabled):
                    wes.writer(await db.get(ExportTarget, tgt.id))
            assert (await google_start("search_console"))[1] != (409, "connector_disabled")   # other Google uses are not affected

            # enabled with a reason: the adapters work (consent URL on the simulator; the cloud target gets as far as its own setup check)
            await switch(a, "gmail", True, "Pilot with the Nairobi sales office mailbox")
            await switch(a, "google_calendar", True, "Pilot with the Nairobi sales office calendar")
            await switch(a, "warehouse_cloud", True, "Finance wants a Snowflake trial next month")
            url, err = await google_start("mail")
            assert err is None and url.startswith("http://sim.test/google/o/oauth2/v2/auth?")
            assert (await google_start("calendar"))[1] is None
            r = await dwc.post(f"/api/v1/warehouse-exports/targets/{tid}/test")
            assert r.status_code == 200 and r.json()["ok"] is False and "NOT_CONFIGURED" in r.json()["error"]

            # a stored connection stops working the moment the connector is switched off again
            async with AsyncSessionLocal() as db:
                conn = OAuthConnection(user_id=admin.id, provider="google", purpose="mail", status="CONNECTED", scopes=[],
                                       access_token_enc=oauth._enc("tok"), expires_at=None)
                db.add(conn)
                await db.commit()
                cid = conn.id
            await switch(a, "gmail", False, "Pilot finished, back to Microsoft 365")
            await switch(a, "warehouse_cloud", False, "Trial postponed, switch it off again")
            assert (await google_start("mail"))[1] == (409, "connector_disabled")
            assert (await google_start("calendar"))[1] is None            # calendar was left on
            async with AsyncSessionLocal() as db:
                with pytest.raises(oauth.OAuthError) as e:
                    await oauth.access_token(db, await db.get(OAuthConnection, cid))
                assert e.value.code == "connector_disabled"
            r = await dwc.post(f"/api/v1/warehouse-exports/targets/{tid}/test")
            assert r.status_code == 409
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(OAuthConnection).where(OAuthConnection.user_id == admin.id))
            await db.execute(delete(ExportTarget).where(ExportTarget.name == f"g1b-sf-{tag}"))
            await db.execute(delete(SystemConfig).where(SystemConfig.key.like(ce.KEY_PREFIX + "%")))
            await db.execute(delete(AuditLog).where(AuditLog.event_type.like("CONNECTOR_%")))
            await db.commit()
            caps.ENABLED_OVERRIDES.clear()
