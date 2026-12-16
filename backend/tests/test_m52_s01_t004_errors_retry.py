"""M52.S01.T004 central errors, correlation, redaction, retry, egress fixes (no database needed). Synthetic data only."""
import asyncio
import ipaddress
import pathlib
import re

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core import correlation, provider_http
from app.core.config import settings
from app.core.exception_handlers import register_handlers
from app.core.retry import backoff_delay, retry_async
from app.core.safe_log import redact, redact_text

APP = pathlib.Path(__file__).resolve().parents[1] / "app"


@pytest.fixture(autouse=True)
def _reset():
    yield
    provider_http.set_test_transport(None)
    provider_http.set_resolver(None)


# ── redaction ────────────────────────────────────────────────────────────────

def test_redaction_masks_keys_shapes_and_nested_values():
    out = redact({"Authorization": "Bearer abc.def.ghi-123456", "note": "call +254700111222 or amina@example.com",
                  "nested": [{"api_key": "sk_live_abcdefabcdef1234", "url": "https://hooks.example.com/x?token=s3cr3t&ok=1"}],
                  "card": "4111 1111 1111 1111", "n": 5})
    flat = str(out)
    for leak in ("abc.def", "+254700111222", "amina@", "sk_live", "s3cr3t", "4111"):
        assert leak not in flat
    assert out["n"] == 5 and "a***@example.com" in out["note"] and "ok=1" in flat


def test_redact_text_hides_url_credentials_jwt_and_long_hex():
    t = redact_text("GET https://user:pa55word@host.example.com/x eyJhbGciOi1234.eyJzdWIiOiIx1234.sig and " + "a" * 40)
    assert "pa55word" not in t and "eyJhbGciOi1234" not in t and "a" * 40 not in t


# ── retry / backoff ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_retry_backs_off_honours_retry_after_and_stops_on_non_retryable():
    slept, calls = [], []

    async def sleep(s):
        slept.append(s)

    def flaky(status, headers=None):
        async def fn():
            calls.append(status)
            r = httpx.Response(status, headers=headers or {}, request=httpx.Request("GET", "https://x.example.com"))
            r.raise_for_status()
            return "ok"
        return fn
    seq = iter([503, 429, 200])

    async def fn():
        s = next(seq)
        return await flaky(s, {"Retry-After": "7"} if s == 429 else None)()
    assert await retry_async(fn, attempts=4, base=1, cap=30, jitter=False, sleep=sleep) == "ok"
    assert slept == [1, 7]                           # exponential, then the provider's Retry-After
    calls.clear()
    with pytest.raises(httpx.HTTPStatusError):
        await retry_async(flaky(400), attempts=5, sleep=sleep)
    assert calls == [400]                            # 4xx is not retried
    assert 0 <= backoff_delay(10, base=1, cap=5) <= 5


@pytest.mark.asyncio
async def test_retry_if_can_forbid_retrying_an_ambiguous_write():
    n = []

    async def fn():
        n.append(1)
        raise httpx.ReadTimeout("slow")
    with pytest.raises(httpx.ReadTimeout):
        await retry_async(fn, attempts=4, retry_if=lambda e: False)
    assert len(n) == 1


# ── correlation id and error envelope ────────────────────────────────────────

def test_correlation_id_accepts_tokens_and_replaces_garbage():
    assert correlation.clean("req-12345678") == "req-12345678"
    bad = correlation.clean("x\r\nSet-Cookie: a=b")
    assert re.fullmatch(r"[0-9a-f-]{36}", bad)
    assert correlation.clean("short") != "short"


def test_error_envelope_carries_the_correlation_id_and_provider_calls_forward_it(monkeypatch):
    app = FastAPI()
    register_handlers(app)

    @app.middleware("http")
    async def mw(request, call_next):
        correlation.set_id(request.headers.get("X-Request-ID"))
        return await call_next(request)

    @app.get("/boom")
    async def boom():
        raise HTTPException(409, "Conflict here")
    r = TestClient(app).get("/boom", headers={"X-Request-ID": "corr-abcdef12"})
    assert r.status_code == 409 and r.json()["correlation_id"] == "corr-abcdef12" and r.json()["code"]

    seen = {}

    def handler(req):
        seen["h"] = req.headers.get("X-Request-ID")
        return httpx.Response(200, json={})
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    provider_http.set_test_transport(httpx.MockTransport(handler))

    async def go():
        correlation.set_id("corr-fedcba98")
        async with provider_http.provider_client() as c:
            await c.get("http://127.0.0.1:9/x")
    asyncio.run(go())
    assert seen["h"] == "corr-fedcba98"


# ── carried egress fixes ─────────────────────────────────────────────────────

def test_local_mode_check_egress_has_one_clear_refusal(monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    with pytest.raises(provider_http.EgressBlocked, match="Only local provider simulators"):
        provider_http.check_egress("http://api.example.com/x")
    provider_http.check_egress("http://127.0.0.1:8000/x")
    src = (APP / "core" / "provider_http.py").read_text(encoding="utf-8")
    assert "does not resolve to a loopback/private address" not in src            # the unreachable raise is gone


@pytest.mark.asyncio
async def test_pinned_backend_matches_allow_host_by_host_and_port():
    class Inner:
        async def connect_tcp(self, host, port, **k):
            return (host, port)
    provider_http.set_resolver(None)

    async def res(host, port):
        return ["10.0.0.5"]
    provider_http.set_resolver(res)
    b = provider_http.PinnedBackend(Inner(), allow_host="store.lan.example.com", private_only=True, allow_port=9000)
    assert await b.connect_tcp("store.lan.example.com", 9000) == ("10.0.0.5", 9000)
    with pytest.raises(provider_http.EgressBlocked):
        await b.connect_tcp("store.lan.example.com", 22)          # same host, other port: not the allowed endpoint


@pytest.mark.asyncio
async def test_private_only_refuses_link_local_addresses():
    class Inner:
        async def connect_tcp(self, host, port, **k):
            return (host, port)
    for bad in ("169.254.169.254", "fe80::1"):
        async def res(host, port, bad=bad):
            return [bad]
        provider_http.set_resolver(res)
        b = provider_http.PinnedBackend(Inner(), allow_host="meta.example.com", private_only=True, allow_port=80)
        with pytest.raises(provider_http.EgressBlocked, match="link-local"):
            await b.connect_tcp("meta.example.com", 80)
    assert ipaddress.ip_address("169.254.1.1").is_link_local


def test_no_plain_httpx_client_is_left_outside_provider_http():
    offenders = [str(p.relative_to(APP)) for p in APP.rglob("*.py")
                 if p.name != "provider_http.py" and p.relative_to(APP).parts[0] != "edge"   # app/edge runs on the plant LAN, outside the ERP egress guard
                 and "httpx.AsyncClient(" in p.read_text(encoding="utf-8", errors="ignore")]
    assert offenders == []


@pytest.mark.asyncio
async def test_a_legacy_client_now_respects_egress_off(monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "off")
    from app.services import cbk_rates
    src = (APP / "services" / "cbk_rates.py").read_text(encoding="utf-8")
    assert "provider_client(" in src
    with pytest.raises(provider_http.EgressBlocked):
        async with cbk_rates.provider_client(timeout=5) as c:
            await c.get("https://www.centralbank.go.ke/")


@pytest.mark.asyncio
async def test_revoking_cms_media_deletes_the_poster_file(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.services import cms_media_service as media, m51_storage as st
    monkeypatch.setattr(settings, "MEDIA_STORAGE_PATH", str(tmp_path))
    key = "a" * 32
    (tmp_path / key).write_bytes(b"poster")
    st._delete_posters({key, "not-a-key", None})
    assert not (tmp_path / key).exists() and media.root() == tmp_path.resolve()
