"""M56.S00.T001: internal sidecar client (allow-list, service token, private-IP pinning, live/local/off). No DB, no network."""
from __future__ import annotations

import httpcore
import httpx
import pytest

from app.core import provider_http as ph
from app.core.config import settings


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_HOSTS", "pdf-render:3000, ocr.test:8866, localhost:3999")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", "svc-token-povu-test")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_MODE", "local")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})
    ph.set_test_transport(httpx.MockTransport(handler))
    yield monkeypatch, seen
    ph.set_test_transport(None)
    ph.set_resolver(None)


async def test_allow_listed_local_service_gets_the_token(cfg):
    _, seen = cfg
    async with ph.internal_client("http://ocr.test:8866") as c:
        r = await c.post("/ocr", json={"doc": "POVU Safi 500 ml receipt"})
    assert r.status_code == 200 and seen[0].headers[ph.INTERNAL_TOKEN_HEADER] == "svc-token-povu-test"


@pytest.mark.parametrize("url", ["http://ocr.test:9999", "http://other.test:8866", "http://169.254.169.254:80", "file://ocr.test:8866"])
def test_not_allow_listed_is_refused(cfg, url):
    with pytest.raises(ph.EgressBlocked):
        ph.internal_client(url)


def test_no_token_no_client(cfg):
    monkeypatch, _ = cfg
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", "")
    with pytest.raises(ph.EgressBlocked, match="TOKEN"):
        ph.internal_client("http://ocr.test:8866")


async def test_other_origin_on_the_same_client_is_refused(cfg):
    _, seen = cfg
    async with ph.internal_client("http://localhost:3999") as c:
        with pytest.raises(ph.EgressBlocked):
            await c.get("http://ocr.test:8866/health")
    assert seen == []


def test_modes(cfg):
    monkeypatch, _ = cfg
    with pytest.raises(ph.EgressBlocked):             # local: a docker name is not a local host
        ph.internal_client("http://pdf-render:3000")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_MODE", "off")
    with pytest.raises(ph.EgressBlocked, match="off"):
        ph.internal_client("http://localhost:3999")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_MODE", "")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert ph.internal_mode() == "live"
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    assert ph.internal_mode() == "local"


class _Inner(httpcore.AsyncNetworkBackend):
    def __init__(self):
        self.targets = []

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.targets.append(host)
        return object()

    async def sleep(self, seconds):
        pass


async def test_live_pins_to_private_addresses_after_a_dns_change(cfg):
    monkeypatch, _ = cfg
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_MODE", "live")
    ph.set_test_transport(None)
    answer = ["10.20.0.7"]

    async def resolver(host, port):
        return list(answer)
    ph.set_resolver(resolver)
    async with ph.internal_client("http://pdf-render:3000") as c:
        backend = c._transport._pool._network_backend
        assert isinstance(backend, ph.PinnedBackend)
        inner = backend._inner = _Inner()
        await backend.connect_tcp("pdf-render", 3000)
        assert inner.targets == ["10.20.0.7"]               # socket opened to the validated private IP
        for flip in (["93.184.216.34"], ["10.20.0.7", "8.8.8.8"], ["169.254.169.254"], []):
            answer[:] = flip
            with pytest.raises(ph.EgressBlocked):
                await backend.connect_tcp("pdf-render", 3000)
        answer[:] = ["10.20.0.7"]
        with pytest.raises(ph.EgressBlocked):                # same host, another port: not the allowed service
            await backend.connect_tcp("pdf-render", 3001)
        assert inner.targets == ["10.20.0.7"]
