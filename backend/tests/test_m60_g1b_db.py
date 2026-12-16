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
