"""M52 review finding DI-5: the outbound webhook carries a verifiable HMAC header (no DB, no network).

webhook_service._deliver_attempt is NOT mocked. The real request leaves through provider_client and is captured by an
httpx.MockTransport installed with provider_http.set_test_transport. The receiver-side check is recomputed here from the
captured wire bytes: X-Webhook-Signature == "sha256=" + HMAC-SHA256(secret, "<X-Webhook-Timestamp>." + body). During a secret
rotation window the previous-key signature is sent too; other auth modes carry no signature; a custom header cannot spoof it.
Synthetic POVU data only.
"""
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.core import provider_http
from app.models.webhook import AuthType, DeliveryStatus, HttpMethod
from app.services import webhook_service as ws

SECRET = "povu-hmac-secret-0123456789-abcdefghij-XYZ"
OLD_SECRET = "povu-previous-secret-9876543210-abcdefghij"


class _Db:
    async def flush(self):
        return None


@pytest.fixture
def wire():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="ok")

    provider_http.set_test_transport(httpx.MockTransport(handler))
    yield seen
    provider_http.set_test_transport(None)


def _sub(auth=AuthType.HMAC, secret=SECRET, **over):
    base = dict(id=uuid4(), endpoint_url="http://hooks.povu-demo.test/inbound", http_method=HttpMethod.POST, headers=None,
                auth_type=auth, auth_user=None, secret_key=ws._store_webhook_secret(secret) if secret else None, secret_version=1,
                previous_secret_key=None, previous_secret_expires_at=None, transform_template=None, timeout_seconds=5,
                max_retries=3, retry_backoff_seconds=1)
    base.update(over)
    return SimpleNamespace(**base)


def _event():
    return SimpleNamespace(id=uuid4(), event_code="sales.order.confirmed", module="sales", created_at=datetime.now(timezone.utc),
                           reference_type="sales_order", reference_id="SO-POVU-1001", actor_id=None,
                           payload={"sku": "POVU AllClean 1 L", "qty": 12})


def _attempt():
    return SimpleNamespace(id=uuid4(), attempt_no=1, status=DeliveryStatus.PENDING, request_payload=None, response_status=None,
                           response_body=None, error_message=None, attempted_at=None, next_retry_at=None, duration_ms=None)


def _expected(secret: str, ts: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


@pytest.mark.asyncio
async def test_signature_header_is_the_hmac_of_the_delivered_body(wire):
    attempt = _attempt()
    await ws._deliver_attempt(_Db(), attempt, _event(), _sub())
    assert attempt.status == DeliveryStatus.SENT and attempt.response_status == 200
    assert len(wire) == 1
    req = wire[0]
    body, h = req.content, req.headers
    assert json.loads(body) == attempt.request_payload and json.loads(body)["data"]["sku"] == "POVU AllClean 1 L"
    assert abs(int(h["x-webhook-timestamp"]) - int(time.time())) < 30
    assert h["x-webhook-signature"] == _expected(SECRET, h["x-webhook-timestamp"], body)
    assert h["x-webhook-key-version"] == "1" and "x-webhook-signature-previous" not in h
    assert h["x-webhook-delivery-id"] == str(attempt.id) and h["x-webhook-event"] == "sales.order.confirmed"
    # a receiver with another secret, or a tampered body, or a replayed older timestamp, does not verify
    assert h["x-webhook-signature"] != _expected("another-secret-0123456789-abcdefghijklmnop", h["x-webhook-timestamp"], body)
    assert h["x-webhook-signature"] != _expected(SECRET, h["x-webhook-timestamp"], body + b" ")
    assert h["x-webhook-signature"] != _expected(SECRET, str(int(h["x-webhook-timestamp"]) - 600), body)


@pytest.mark.asyncio
async def test_secret_is_stored_encrypted_and_never_appears_on_the_wire(wire):
    sub = _sub()
    assert SECRET not in sub.secret_key
    await ws._deliver_attempt(_Db(), _attempt(), _event(), sub)
    assert SECRET.encode() not in wire[0].content and all(SECRET not in v for v in wire[0].headers.values())


@pytest.mark.asyncio
async def test_rotation_window_sends_both_signatures(wire):
    sub = _sub(secret_version=2, previous_secret_key=ws._store_webhook_secret(OLD_SECRET),
               previous_secret_expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
    await ws._deliver_attempt(_Db(), _attempt(), _event(), sub)
    h, body = wire[0].headers, wire[0].content
    ts = h["x-webhook-timestamp"]
    assert h["x-webhook-signature"] == _expected(SECRET, ts, body) and h["x-webhook-key-version"] == "2"
    assert h["x-webhook-signature-previous"] == _expected(OLD_SECRET, ts, body) and h["x-webhook-previous-key-version"] == "1"


@pytest.mark.asyncio
async def test_expired_previous_secret_is_not_signed(wire):
    sub = _sub(secret_version=2, previous_secret_key=ws._store_webhook_secret(OLD_SECRET),
               previous_secret_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
    await ws._deliver_attempt(_Db(), _attempt(), _event(), sub)
    assert "x-webhook-signature-previous" not in wire[0].headers


@pytest.mark.asyncio
async def test_custom_header_cannot_spoof_the_signature_and_other_auth_modes_have_none(wire):
    sub = _sub(headers={"X-Webhook-Signature": "sha256=forged", "X-Trace": "povu"})
    await ws._deliver_attempt(_Db(), _attempt(), _event(), sub)
    h, body = wire[0].headers, wire[0].content
    assert h["x-trace"] == "povu" and h["x-webhook-signature"] == _expected(SECRET, h["x-webhook-timestamp"], body)
    wire.clear()
    await ws._deliver_attempt(_Db(), _attempt(), _event(), _sub(auth=AuthType.BEARER))
    assert "x-webhook-signature" not in wire[0].headers and wire[0].headers["authorization"] == f"Bearer {SECRET}"
