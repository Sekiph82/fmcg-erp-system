"""M60 INT-R015: the connection test follows the connector's effective status, so a default-off connector that one company switched
on is really probed for that company (and only for it). No database: the probe is a stand-in."""
import uuid

import pytest

from app.core import integration_capabilities as caps
from app.core.tenant_context import company_context
from app.services import connector_test_service as cts

pytestmark = pytest.mark.asyncio


async def test_enabled_default_off_connector_is_probed_per_company(monkeypatch):
    a, b = uuid.uuid4(), uuid.uuid4()
    seen = []

    async def fake_ok(db):
        seen.append("probe")
        return cts.OK, "Reached the synthetic mailbox."
    monkeypatch.setitem(cts.PROBES, "GMAIL_SYNC", fake_ok)
    monkeypatch.setattr(caps, "FORCE_ENABLED", set())                      # conftest switches every connector on; not here
    monkeypatch.setattr(caps, "ENABLED_OVERRIDES", {a: {"GMAIL_SYNC"}})
    with company_context(a):
        r = await cts.test_connection(None, "GMAIL_SYNC")
    assert r["state"] == cts.OK and r["probe"] == "adapter" and seen == ["probe"]
    with company_context(b):
        r = await cts.test_connection(None, "GMAIL_SYNC")
    assert r["state"] == cts.NOT_CONFIGURED and "disabled" in r["detail"] and seen == ["probe"]
    monkeypatch.setattr(caps, "ENABLED_OVERRIDES", {})
    with company_context(a):
        r = await cts.test_connection(None, "GMAIL_SYNC")
    assert r["state"] == cts.NOT_CONFIGURED and seen == ["probe"]
