"""M60 INT-R027: a connection test that contacts no provider is not shown as a provider "OK". An internal connector (webhooks, local
disk storage) answers INTERNAL_OK and eTIMS in simulation mode answers SIMULATED; a real provider answer stays OK. No DB."""
from app.core.config import settings
from app.services import connector_test_service as cts


async def test_internal_and_simulated_tests_are_not_provider_ok(monkeypatch, tmp_path):
    r = await cts.test_connection(None, "WEBHOOKS")
    assert (r["state"], r["probe"]) == (cts.INTERNAL_OK, "internal")
    monkeypatch.setattr(settings, "M51_STORAGE_BACKEND", "local", raising=False)
    monkeypatch.setattr(settings, "MEDIA_STORAGE_PATH", str(tmp_path / "media"))
    r = await cts.test_connection(None, "OBJECT_STORAGE")
    assert r["state"] == cts.INTERNAL_OK and "Local disk" in r["detail"]
    monkeypatch.setattr(settings, "ETIMS_PROVIDER", "simulation")
    r = await cts.test_connection(None, "ETIMS")
    assert r["state"] == cts.SIMULATED and "Simulation" in r["detail"]
    assert {cts.INTERNAL_OK, cts.SIMULATED} <= set(cts.STATES) and cts.OK not in (cts.INTERNAL_OK, cts.SIMULATED)
    assert cts.works(cts.OK) and cts.works(cts.INTERNAL_OK) and cts.works(cts.SIMULATED)
    assert not cts.works(cts.AUTH_FAILED) and not cts.works(cts.NOT_CONFIGURED)
