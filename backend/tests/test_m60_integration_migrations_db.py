"""M60 migrations of the integration platform on a disposable PostgreSQL (M60_DB=1); the runner seeds a legacy CRM log row first."""
import os

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M60_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_crm_provider_value_removed_and_legacy_rows_relabelled():
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        labels = {r[0] for r in await db.execute(text(
            "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid WHERE t.typname = 'integrationprovider'"))}
        assert "CRM" not in labels and {"MPESA", "SHOPIFY", "GENERIC", "META_ADS"} <= labels
        legacy = (await db.execute(text("SELECT provider::text FROM integration_logs WHERE reference = 'm60-legacy-crm'"))).scalar_one()
        assert legacy == "GENERIC"


async def test_legacy_masked_connector_config_marked_needs_reentry():
    import json
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        raw = (await db.execute(text(
            "SELECT config_json FROM integration_plugin_installations WHERE tenant_key = 'm60-legacy'"))).scalar_one()
    cfg = json.loads(raw)
    assert "consumer_secret" not in cfg and cfg["shortcode"] == "174379" and cfg["note"] == "POVU"
    assert cfg["credentials"]["needs_reentry"] is True
