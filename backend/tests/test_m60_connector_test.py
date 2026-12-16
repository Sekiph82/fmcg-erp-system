"""M60 INT-003: real per-connector connection tests against mock transports (no database, no network)."""
import httpx
import pytest

from app.core.config import settings
from app.core.provider_http import set_test_transport
from app.services import connector_test_service as cts


@pytest.fixture(autouse=True)
def _reset_transport():
    yield
    set_test_transport(None)


def _wire(handler):
    set_test_transport(httpx.MockTransport(handler))


def _set(monkeypatch, **kw):
    for k, v in kw.items():
        monkeypatch.setattr(settings, k, v)


async def test_africas_talking_user_call_states(monkeypatch):
    _set(monkeypatch, SMS_PROVIDER="africastalking", SMS_ACCOUNT_SID="povu-sim", SMS_AUTH_TOKEN="k", SMS_AT_BASE_URL="http://at.test")
    seen = []

    def handler(req):
        seen.append(req)
        key = req.headers.get("apiKey")
        if key == "k":
            return httpx.Response(200, json={"UserData": {"balance": "KES 10"}})
        return httpx.Response(401 if key == "bad" else 403)
    _wire(handler)
    r = await cts.test_connection(None, "AFRICAS_TALKING_SMS")
    assert r["state"] == cts.OK and seen[0].url.path == "/version1/user" and seen[0].url.params["username"] == "povu-sim"
    monkeypatch.setattr(settings, "SMS_AUTH_TOKEN", "bad")
    assert (await cts.test_connection(None, "AFRICAS_TALKING_SMS"))["state"] == cts.AUTH_FAILED
    monkeypatch.setattr(settings, "SMS_AUTH_TOKEN", "nope")
    assert (await cts.test_connection(None, "AFRICAS_TALKING_SMS"))["state"] == cts.PERMISSION_MISSING


async def test_unreachable_and_not_configured(monkeypatch):
    _set(monkeypatch, SMS_PROVIDER="africastalking", SMS_ACCOUNT_SID="povu-sim", SMS_AUTH_TOKEN="k", SMS_AT_BASE_URL="http://at.test")

    def boom(req):
        raise httpx.ConnectError("down")
    _wire(boom)
    assert (await cts.test_connection(None, "AFRICAS_TALKING_SMS"))["state"] == cts.UNREACHABLE
    _set(monkeypatch, SMS_AUTH_TOKEN="")
    assert (await cts.test_connection(None, "AFRICAS_TALKING_SMS"))["state"] == cts.NOT_CONFIGURED
    _set(monkeypatch, SMS_AUTH_TOKEN="k", SMS_PROVIDER="twilio")
    assert (await cts.test_connection(None, "AFRICAS_TALKING_SMS"))["state"] == cts.NOT_CONFIGURED   # other provider selected


async def test_mpesa_twilio_whatsapp_shopify(monkeypatch):
    _set(monkeypatch, MPESA_CONSUMER_KEY="ck", MPESA_CONSUMER_SECRET="cs", MPESA_SHORTCODE="174379", MPESA_PASSKEY="pk",
         MPESA_BASE_URL_OVERRIDE="http://daraja.test")
    _wire(lambda req: httpx.Response(200, json={"access_token": "t"}) if "oauth/v1/generate" in str(req.url) else httpx.Response(404))
    assert (await cts.test_connection(None, "MPESA_DARAJA"))["state"] == cts.OK
    _wire(lambda req: httpx.Response(400, json={"errorMessage": "Bad Request"}))
    assert (await cts.test_connection(None, "MPESA_DARAJA"))["state"] == cts.AUTH_FAILED

    _set(monkeypatch, SMS_PROVIDER="twilio", SMS_ACCOUNT_SID="ACsim", SMS_AUTH_TOKEN="t", SMS_TWILIO_BASE_URL="http://tw.test")
    _wire(lambda req: httpx.Response(200, json={"sid": "ACsim"}))
    assert (await cts.test_connection(None, "TWILIO_SMS"))["state"] == cts.OK

    _set(monkeypatch, WHATSAPP_PHONE_NUMBER_ID="1000000001", WHATSAPP_ACCESS_TOKEN="tok", META_ADS_API_URL="http://graph.test")
    _wire(lambda req: httpx.Response(403 if "1000000001" in str(req.url) else 404))
    assert (await cts.test_connection(None, "WHATSAPP"))["state"] == cts.PERMISSION_MISSING

    _set(monkeypatch, SHOPIFY_SHOP_DOMAIN="povu-sim.myshopify.test", SHOPIFY_ACCESS_TOKEN="shp")
    _wire(lambda req: httpx.Response(200, json={"shop": {}}) if req.headers.get("X-Shopify-Access-Token") == "shp" else httpx.Response(401))
    assert (await cts.test_connection(None, "ECOMMERCE_SYNC"))["state"] == cts.OK


async def test_woocommerce_probe(monkeypatch):
    _set(monkeypatch, WOOCOMMERCE_SITE_URL="http://shop.test", WOOCOMMERCE_CONSUMER_KEY="ck_1", WOOCOMMERCE_CONSUMER_SECRET="cs_1")
    _wire(lambda req: httpx.Response(200, json={}) if req.url.path == "/wp-json/wc/v3/system_status" and req.headers.get("authorization") else httpx.Response(404))
    assert (await cts.test_connection(None, "WOOCOMMERCE"))["state"] == cts.OK
    _wire(lambda req: httpx.Response(401, json={"code": "woocommerce_rest_cannot_view"}))
    assert (await cts.test_connection(None, "WOOCOMMERCE"))["state"] == cts.AUTH_FAILED
    _set(monkeypatch, WOOCOMMERCE_CONSUMER_SECRET="")
    assert (await cts.test_connection(None, "WOOCOMMERCE"))["state"] == cts.NOT_CONFIGURED


async def test_ads_adapters_probe_maps_platform_errors(monkeypatch):
    _set(monkeypatch, META_ADS_ACCESS_TOKEN="tok", META_ADS_API_URL="http://graph.test")
    _wire(lambda req: httpx.Response(200, json={"data": [{"account_id": "1", "name": "POVU"}]}))
    r = await cts.test_connection(None, "META_ADS")
    assert r["state"] == cts.OK and "1 ad account" in r["detail"]
    _wire(lambda req: httpx.Response(400, json={"error": {"code": 190, "message": "Invalid OAuth access token."}}))
    assert (await cts.test_connection(None, "META_ADS"))["state"] == cts.AUTH_FAILED
    _wire(lambda req: httpx.Response(403, json={"error": {"code": 200, "message": "Permissions error"}}))
    assert (await cts.test_connection(None, "META_ADS"))["state"] == cts.PERMISSION_MISSING
    _set(monkeypatch, META_ADS_ACCESS_TOKEN="")
    assert (await cts.test_connection(None, "META_ADS"))["state"] == cts.NOT_CONFIGURED


async def test_no_blanket_ok_for_unprobed_or_disabled_connectors():
    assert (await cts.test_connection(None, "WEBHOOKS"))["state"] == cts.INTERNAL_OK        # internal: no external party (INT-R027)
    assert (await cts.test_connection(None, "GMAIL_SYNC"))["state"] == cts.NOT_CONFIGURED     # disabled by default
    assert (await cts.test_connection(None, "WOOCOMMERCE"))["state"] == cts.NOT_CONFIGURED    # planned
    assert (await cts.test_connection(None, "NOPE"))["state"] == cts.NOT_CONFIGURED
    assert (await cts.test_connection(None, "VOICE"))["probe"] is None                       # honest: no probe yet


async def _smtp_stub(accept_password: str):
    import asyncio

    async def serve(reader, writer):
        writer.write(b"220 stub ESMTP\r\n")
        await writer.drain()
        while True:
            line = (await reader.readline()).decode().strip()
            if not line:
                break
            up = line.upper()
            if up.startswith("EHLO"):
                writer.write(b"250-stub\r\n250 AUTH PLAIN\r\n")
            elif up.startswith("AUTH PLAIN"):
                token = line.split()[-1]
                ok = base64_decode(token).endswith(accept_password.encode())
                writer.write(b"235 ok\r\n" if ok else b"535 bad credentials\r\n")
            elif up.startswith("QUIT"):
                writer.write(b"221 bye\r\n")
                await writer.drain()
                break
            else:
                writer.write(b"250 ok\r\n")
            await writer.drain()
        writer.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


def base64_decode(s: str) -> bytes:
    import base64
    return base64.b64decode(s)


async def test_smtp_probe_ok_auth_failed_unreachable(monkeypatch):
    server, port = await _smtp_stub("right-pw")
    try:
        _set(monkeypatch, SMTP_HOST="127.0.0.1", SMTP_PORT=port, SMTP_USERNAME="mailer", SMTP_PASSWORD="right-pw",
             SMTP_FROM_EMAIL="erp@povu.example")
        assert (await cts.test_connection(None, "SMTP_EMAIL"))["state"] == cts.OK
        monkeypatch.setattr(settings, "SMTP_PASSWORD", "wrong")
        assert (await cts.test_connection(None, "SMTP_EMAIL"))["state"] == cts.AUTH_FAILED
    finally:
        server.close()
        await server.wait_closed()
    assert (await cts.test_connection(None, "SMTP_EMAIL"))["state"] == cts.UNREACHABLE        # server gone
    _set(monkeypatch, SMTP_HOST="")
    assert (await cts.test_connection(None, "SMTP_EMAIL"))["state"] == cts.NOT_CONFIGURED
