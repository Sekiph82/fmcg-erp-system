"""Real per-connector connection test (M60 INT-003).

Each live-capable connector has a probe that makes the adapter's own lightweight authenticated call (token request, account
read, shop read ...). The result is one of OK, AUTH_FAILED, PERMISSION_MISSING, UNREACHABLE or NOT_CONFIGURED; a connector
with no probe is reported honestly as NOT_TESTABLE-free: it answers NOT_CONFIGURED only when it needs credentials that are
missing, otherwise OK with probe="internal" (it has no external party). All traffic goes through provider_client (egress
guard), so tests and local runs reach only the local simulator or a mock transport.
"""
from __future__ import annotations

import base64
import time
from datetime import datetime, timezone
from typing import Awaitable, Callable, Optional

import httpx

from app.core.config import settings
from app.core.provider_http import EgressBlocked, provider_client
from app.core.secret_masking import mask_text

OK, AUTH_FAILED, PERMISSION_MISSING, UNREACHABLE, NOT_CONFIGURED = (
    "OK", "AUTH_FAILED", "PERMISSION_MISSING", "UNREACHABLE", "NOT_CONFIGURED")
# M60 INT-R027: a test that contacted no provider is never shown as a provider OK. INTERNAL_OK: the connector works inside the ERP
# (no outside account); SIMULATED: simulation mode, nothing real is reached.
INTERNAL_OK, SIMULATED = "INTERNAL_OK", "SIMULATED"
STATES = (OK, INTERNAL_OK, SIMULATED, AUTH_FAILED, PERMISSION_MISSING, UNREACHABLE, NOT_CONFIGURED)


def works(state: str) -> bool:
    """The test found nothing wrong (provider answered, or internal / simulated as configured)."""
    return state in (OK, INTERNAL_OK, SIMULATED)

Result = tuple[str, str]   # (state, short human detail; never a secret)


def _from_status(code: int, what: str, auth_codes=(401,), perm_codes=(403,)) -> Result:
    if 200 <= code < 300:
        return OK, f"{what} answered."
    if code in auth_codes:
        return AUTH_FAILED, f"{what} refused the credentials (HTTP {code})."
    if code in perm_codes:
        return PERMISSION_MISSING, f"{what} says the credentials lack permission (HTTP {code})."
    return UNREACHABLE, f"{what} answered HTTP {code}."


async def _send(method: str, url: str, what: str, *, headers=None, auth=None, params=None, json=None, data=None):
    """One probe request through the egress guard with the shared retry. Returns the httpx.Response, or a (state, detail)
    Result when nothing usable came back (blocked, busy, unreachable)."""
    from app.services import integration_resilience as res

    async def once() -> httpx.Response:
        async with provider_client(timeout=10.0) as c:
            return res.raise_for_transient(await c.request(method, url, headers=headers, auth=auth, params=params, json=json, data=data))
    try:
        return await res.call_with_retry(once, res.RetryPolicy(attempts=2, base=0.3))   # shared retry: backoff + jitter + Retry-After
    except EgressBlocked as e:
        return UNREACHABLE, f"Blocked by the egress policy: {mask_text(str(e), 120)}"
    except res.TransientError as e:
        return UNREACHABLE, f"{what} is busy or failing (HTTP {e})."
    except httpx.HTTPError as e:
        return UNREACHABLE, f"{what} is not reachable ({type(e).__name__})."


async def _get(url: str, what: str, *, headers=None, auth=None, params=None, auth_codes=(401,), perm_codes=(403,)) -> Result:
    r = await _send("GET", url, what, headers=headers, auth=auth, params=params)
    return r if isinstance(r, tuple) else _from_status(r.status_code, what, auth_codes, perm_codes)


async def _mpesa(db) -> Result:
    if not settings.MPESA_CONFIGURED:
        return NOT_CONFIGURED, "M-Pesa consumer key/secret/shortcode/passkey are not entered."
    cred = base64.b64encode(f"{settings.MPESA_CONSUMER_KEY}:{settings.MPESA_CONSUMER_SECRET}".encode()).decode()
    return await _get(f"{settings.MPESA_BASE_URL}/oauth/v1/generate?grant_type=client_credentials", "Daraja",
                      headers={"Authorization": f"Basic {cred}"}, auth_codes=(400, 401))


def _sms_configured(provider: str) -> Optional[Result]:
    if not (settings.SMS_ACCOUNT_SID and settings.SMS_AUTH_TOKEN):
        return NOT_CONFIGURED, "SMS account and API key are not entered."
    if settings.SMS_PROVIDER != provider:
        return NOT_CONFIGURED, f"The SMS provider selected in Provider keys is {settings.SMS_PROVIDER or 'none'}, not {provider}."
    return None


async def _africas_talking(db) -> Result:
    miss = _sms_configured("africastalking")
    if miss:
        return miss
    sandbox = settings.SMS_ACCOUNT_SID == "sandbox"
    base = settings.SMS_AT_BASE_URL or f"https://api.{'sandbox.' if sandbox else ''}africastalking.com"
    return await _get(f"{base.rstrip('/')}/version1/user", "Africa's Talking", params={"username": settings.SMS_ACCOUNT_SID},
                      headers={"apiKey": settings.SMS_AUTH_TOKEN, "Accept": "application/json"})


async def _twilio(db) -> Result:
    miss = _sms_configured("twilio")
    if miss:
        return miss
    return await _get(f"{settings.SMS_TWILIO_BASE_URL.rstrip('/')}/2010-04-01/Accounts/{settings.SMS_ACCOUNT_SID}.json", "Twilio",
                      auth=(settings.SMS_ACCOUNT_SID, settings.SMS_AUTH_TOKEN))


async def _whatsapp(db) -> Result:
    if not (settings.WHATSAPP_PHONE_NUMBER_ID and settings.WHATSAPP_ACCESS_TOKEN):
        return NOT_CONFIGURED, "WhatsApp phone number ID and access token are not entered."
    return await _get(f"{settings.META_ADS_API_URL.rstrip('/')}/v19.0/{settings.WHATSAPP_PHONE_NUMBER_ID}", "WhatsApp Cloud API",
                      params={"fields": "id"}, headers={"Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}"})


def _ads(adapter_key: str) -> Callable[..., Awaitable[Result]]:
    async def probe(db) -> Result:
        from app.services.ads_adapters import ADAPTERS, AdsError
        adapter = ADAPTERS[adapter_key]
        if not adapter.configured():
            return NOT_CONFIGURED, f"{adapter_key} ads access token is not entered."
        try:
            n = len(await adapter.accounts())
        except AdsError as e:
            if e.kind == "NOT_CONFIGURED":
                return NOT_CONFIGURED, mask_text(str(e), 200)
            if e.kind == "AUTH":
                return AUTH_FAILED, mask_text(str(e), 200)
            if e.kind == "PERMISSION":
                return PERMISSION_MISSING, mask_text(str(e), 200)
            if e.kind == "VALIDATION":                     # reached the platform and authenticated; a setting is missing
                return NOT_CONFIGURED, mask_text(str(e), 200)
            return UNREACHABLE, mask_text(str(e), 200)
        except (httpx.HTTPError, EgressBlocked) as e:
            return UNREACHABLE, f"{adapter_key} is not reachable ({type(e).__name__})."
        return OK, f"{n} ad account(s) visible."
    return probe


async def _shopify(db) -> Result:
    if not (settings.SHOPIFY_SHOP_DOMAIN and settings.SHOPIFY_ACCESS_TOKEN):
        return NOT_CONFIGURED, "Shopify shop domain and access token are not entered."
    shop = settings.SHOPIFY_SHOP_DOMAIN.strip().removeprefix("https://").rstrip("/")
    return await _get(f"https://{shop}/admin/api/{settings.SHOPIFY_API_VERSION}/shop.json", "Shopify",
                      headers={"X-Shopify-Access-Token": settings.SHOPIFY_ACCESS_TOKEN})


async def _woocommerce(db) -> Result:
    if not (settings.WOOCOMMERCE_SITE_URL and settings.WOOCOMMERCE_CONSUMER_KEY and settings.WOOCOMMERCE_CONSUMER_SECRET):
        return NOT_CONFIGURED, "WooCommerce shop address, consumer key and secret are not entered."
    return await _get(f"{settings.WOOCOMMERCE_SITE_URL.rstrip('/')}/wp-json/wc/v3/system_status", "WooCommerce",
                      auth=(settings.WOOCOMMERCE_CONSUMER_KEY, settings.WOOCOMMERCE_CONSUMER_SECRET))


async def _pesapal(db) -> Result:
    from app.services import card_payment_service as cps
    cfg = await cps.config(db, provider="PESAPAL")
    if cfg is None or not cfg.consumer_key:
        return NOT_CONFIGURED, "Pesapal consumer key/secret are not entered."
    try:
        async with provider_client(timeout=10.0) as c:
            await cps.provider(cfg)._token(c, fresh=True)
    except cps.ProviderUnknown as e:
        return UNREACHABLE, mask_text(str(e), 200)
    except cps.CardError as e:
        return (AUTH_FAILED if "refused the credentials" in str(e) else UNREACHABLE), mask_text(str(e), 200)
    except (httpx.HTTPError, EgressBlocked) as e:
        return UNREACHABLE, f"Pesapal is not reachable ({type(e).__name__})."
    return OK, "Pesapal issued a token."


async def _smtp(db) -> Result:
    import asyncio
    import smtplib
    if not (settings.SMTP_HOST and settings.SMTP_FROM_EMAIL):
        return NOT_CONFIGURED, "SMTP server and from address are not entered."

    def run() -> Result:
        try:
            with smtplib.SMTP(settings.SMTP_HOST, int(settings.SMTP_PORT), timeout=10) as s:
                s.ehlo()
                if s.has_extn("starttls"):
                    s.starttls()
                    s.ehlo()
                if settings.SMTP_USERNAME:
                    s.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        except smtplib.SMTPAuthenticationError:
            return AUTH_FAILED, "The SMTP server refused the username/password."
        except (smtplib.SMTPException, OSError) as e:
            return UNREACHABLE, f"SMTP server is not reachable ({type(e).__name__})."
        return OK, "SMTP login succeeded."
    return await asyncio.to_thread(run)


# capability provider -> probe
PROBES: dict[str, Callable[..., Awaitable[Result]]] = {
    "MPESA_DARAJA": _mpesa, "AFRICAS_TALKING_SMS": _africas_talking, "TWILIO_SMS": _twilio, "WHATSAPP": _whatsapp,
    "META_ADS": _ads("meta"), "GOOGLE_ADS": _ads("google"), "LINKEDIN_ADS": _ads("linkedin"), "TIKTOK_ADS": _ads("tiktok"),
    "ECOMMERCE_SYNC": _shopify, "WOOCOMMERCE": _woocommerce, "PESAPAL": _pesapal, "SMTP_EMAIL": _smtp,
}


async def test_connection(db, provider: str) -> dict:
    """Run the connector's probe. `provider` is the registry key (e.g. MPESA_DARAJA)."""
    from app.core.integration_capabilities import (IntegrationCapabilityStatus as St, effective_capability_status,
                                                   get_integration_capability)
    cap = get_integration_capability(provider)
    if cap is None:
        return {"provider": provider, "state": NOT_CONFIGURED, "detail": "Unknown connector.", "probe": None}
    t0 = time.monotonic()
    status = effective_capability_status(cap)      # INT-R015: a default-off connector this company switched on is tested
    if status in (St.DISABLED, St.PLANNED, St.STUB_ONLY):
        state, detail, probe = NOT_CONFIGURED, f"{cap.label} is {status.value.lower().replace('_', ' ')}; nothing to test.", None
    elif cap.provider in PROBES:
        state, detail = await PROBES[cap.provider](db)
        probe = "adapter"
    elif cap.credential_store == "none" or not cap.live_capable:
        state, detail, probe = INTERNAL_OK, "No external account is involved.", "internal"
    else:
        state, detail, probe = NOT_CONFIGURED, "This connector has no automatic connection test yet; check its own screen.", None
    return {"provider": cap.provider, "state": state, "detail": detail, "probe": probe,
            "latency_ms": int((time.monotonic() - t0) * 1000), "checked_at": datetime.now(timezone.utc)}


from app.services import connector_probes as _probes   # noqa: E402  (registers the remaining probes; keep last)

PROBES.update(_probes.PROBES)
