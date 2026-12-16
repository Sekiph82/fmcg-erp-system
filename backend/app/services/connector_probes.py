"""Connection-test probes for the connectors added in M60 G1b (INT-003 remainder).

Every probe makes the adapter's own lightweight, read-only authenticated call and answers (state, short detail):
OK, AUTH_FAILED, PERMISSION_MISSING, UNREACHABLE or NOT_CONFIGURED. Nothing here sends a message, posts content, moves money
or writes to a customer system. HTTP traffic goes through provider_client (egress guard); the two raw-socket probes (MQTT,
PostgreSQL warehouse target) apply the same egress mode themselves. Details never contain a secret.
"""
from __future__ import annotations

import asyncio
import os
import ssl
import tempfile
from datetime import datetime, timezone
from typing import Awaitable, Callable, Optional
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.core.provider_http import EgressBlocked, _is_local_host, egress_mode, provider_client
from app.core.secret_masking import mask_text
from app.services.connector_test_service import (
    AUTH_FAILED, INTERNAL_OK, NOT_CONFIGURED, OK, PERMISSION_MISSING, SIMULATED, UNREACHABLE, Result, _from_status, _send)


def _json(r: httpx.Response) -> dict:
    try:
        body = r.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _worst(results: list[tuple[str, str, str]], ok_text: str) -> Result:
    """Several sub-checks: the first failing kind in the order auth, permission, unreachable wins; the detail names the failures."""
    for bad in (AUTH_FAILED, PERMISSION_MISSING, UNREACHABLE, NOT_CONFIGURED):
        failed = [f"{name}: {detail}" for name, state, detail in results if state == bad]
        if failed:
            return bad, mask_text("; ".join(failed), 300)
    return OK, ok_text


# ── Jumia Seller Center ───────────────────────────────────────────────────────────────────────────────────────────

async def _jumia(db) -> Result:
    from app.services.jumia_service import JumiaClient, JumiaError, jumia_configured
    if not jumia_configured():
        return NOT_CONFIGURED, "Jumia API address, UserID and API key are not entered."
    try:
        client = JumiaClient.from_settings()
    except JumiaError as e:
        return NOT_CONFIGURED, mask_text(str(e), 200)
    try:
        await client._call("GetOrders", {"Limit": 1, "Offset": 0})        # read-only; proves the signed login works
    except JumiaError as e:
        msg = str(e)
        low = msg.lower()
        if "login failed" in low or "signature" in low or "e007" in low or "api key" in low:
            return AUTH_FAILED, mask_text(msg, 200)
        if "request failed" in low or "not json" in low or "returned http" in low:
            return UNREACHABLE, mask_text(msg, 200)
        return PERMISSION_MISSING, mask_text(msg, 200)                     # the API answered after login but refused the read
    except EgressBlocked as e:
        return UNREACHABLE, f"Blocked by the egress policy: {mask_text(str(e), 120)}"
    finally:
        await client.aclose()
    return OK, "Jumia accepted the signed request."


# ── Card providers: Stripe, Flutterwave (read-only balance call with the saved secret key) ───────────────────────────

async def _card_key(db, provider: str) -> Optional[tuple[str, str]]:
    from app.services import card_payment_service as cps
    from app.services.webhook_service import _read_webhook_secret
    cfg = await cps.config(db, provider=provider) if db is not None else None
    if cfg is None or not cfg.consumer_key or not cfg.consumer_secret_stored:
        return None
    secret = _read_webhook_secret(cfg.consumer_secret_stored) or ""
    return (cfg.base_url or "", secret) if secret else None


async def _stripe(db) -> Result:
    got = await _card_key(db, "STRIPE")
    if got is None:
        return NOT_CONFIGURED, "Stripe API keys are not saved (Finance > card payments)."
    base, secret = got
    from app.services.stripe_adapter import API_VERSION
    return await _balance_probe("Stripe", (base or "https://api.stripe.com").rstrip("/") + "/v1/balance",
                                {"Authorization": f"Bearer {secret}", "Stripe-Version": API_VERSION})


async def _flutterwave(db) -> Result:
    got = await _card_key(db, "FLUTTERWAVE")
    if got is None:
        return NOT_CONFIGURED, "Flutterwave API keys are not saved (Finance > card payments)."
    base, secret = got
    from app.services.flutterwave_adapter import FLW_BASE
    return await _balance_probe("Flutterwave", (base or FLW_BASE).rstrip("/") + "/balances", {"Authorization": f"Bearer {secret}"})


async def _balance_probe(what: str, url: str, headers: dict) -> Result:
    r = await _send("GET", url, what, headers=headers)
    if isinstance(r, tuple):
        return r
    return _from_status(r.status_code, what)      # 401 = key refused, 403 = restricted key without the read right


# ── Social publishing: one read-only identity call per network that has a token ──────────────────────────────────────

def _meta_state(r: httpx.Response, what: str) -> Result:
    if 200 <= r.status_code < 300:
        return OK, f"{what} answered."
    err = _json(r).get("error")
    code = err.get("code") if isinstance(err, dict) else None
    if r.status_code == 401 or code in (190, 102, 463, 467, 460):
        return AUTH_FAILED, f"{what} refused the access token."
    if r.status_code == 403 or code in (3, 10) or (isinstance(code, int) and 200 <= code < 300):
        return PERMISSION_MISSING, f"{what} says the token lacks a permission."
    return UNREACHABLE, f"{what} answered HTTP {r.status_code}."


async def _social_meta() -> Result:
    url = f"{settings.META_ADS_API_URL.rstrip('/')}/{settings.META_ADS_API_VERSION}/me"
    r = await _send("GET", url, "Meta", params={"fields": "id"}, headers={"Authorization": f"Bearer {settings.META_PAGE_ACCESS_TOKEN}"})
    return r if isinstance(r, tuple) else _meta_state(r, "Meta")


async def _social_linkedin() -> Result:
    r = await _send("GET", f"{settings.LINKEDIN_ADS_API_URL.rstrip('/')}/rest/organizationAcls", "LinkedIn",
                    params={"q": "roleAssignee", "count": 1},
                    headers={"Authorization": f"Bearer {settings.LINKEDIN_SOCIAL_ACCESS_TOKEN}",
                             "LinkedIn-Version": settings.LINKEDIN_ADS_VERSION, "X-Restli-Protocol-Version": "2.0.0"})
    return r if isinstance(r, tuple) else _from_status(r.status_code, "LinkedIn")


async def _social_tiktok() -> Result:
    r = await _send("POST", f"{settings.TIKTOK_SOCIAL_API_URL.rstrip('/')}/v2/post/publish/creator_info/query/", "TikTok",
                    headers={"Authorization": f"Bearer {settings.TIKTOK_SOCIAL_ACCESS_TOKEN}",
                             "Content-Type": "application/json; charset=UTF-8"})
    if isinstance(r, tuple):
        return r
    code = str(((_json(r).get("error") or {}).get("code")) or "ok")
    if r.status_code == 401 or code in ("access_token_invalid", "access_token_expired"):
        return AUTH_FAILED, "TikTok refused the access token."
    if r.status_code == 403 or code == "scope_not_authorized":
        return PERMISSION_MISSING, "TikTok says the token lacks the video.publish scope."
    if r.status_code >= 400 or code != "ok":
        return UNREACHABLE, f"TikTok answered HTTP {r.status_code} ({code})."
    return OK, "TikTok answered."


async def _social_youtube() -> Result:
    r = await _send("GET", f"{settings.YOUTUBE_API_URL.rstrip('/')}/youtube/v3/channels", "YouTube",
                    params={"part": "id", "mine": "true"},
                    headers={"Authorization": f"Bearer {getattr(settings, 'YOUTUBE_SOCIAL_ACCESS_TOKEN', '')}"})
    return r if isinstance(r, tuple) else _from_status(r.status_code, "YouTube")


async def _social_x() -> Result:
    r = await _send("GET", f"{settings.X_API_URL.rstrip('/')}/2/users/me", "X",
                    headers={"Authorization": f"Bearer {getattr(settings, 'X_SOCIAL_ACCESS_TOKEN', '')}"})
    return r if isinstance(r, tuple) else _from_status(r.status_code, "X")


async def _social(db) -> Result:
    nets: list[tuple[str, str, Callable[[], Awaitable[Result]]]] = [
        ("Facebook/Instagram", settings.META_PAGE_ACCESS_TOKEN, _social_meta),
        ("LinkedIn", settings.LINKEDIN_SOCIAL_ACCESS_TOKEN, _social_linkedin),
        ("TikTok", settings.TIKTOK_SOCIAL_ACCESS_TOKEN, _social_tiktok),
        ("YouTube", getattr(settings, "YOUTUBE_SOCIAL_ACCESS_TOKEN", ""), _social_youtube),
        ("X", getattr(settings, "X_SOCIAL_ACCESS_TOKEN", ""), _social_x),
    ]
    todo = [(n, fn) for n, tok, fn in nets if tok]
    if not todo:
        return NOT_CONFIGURED, "No social publishing access token is entered."
    out = []
    for name, fn in todo:
        state, detail = await fn()
        out.append((name, state, detail))
    return _worst(out, f"{len(out)} network(s) answered: " + ", ".join(n for n, _, _ in out) + ".")


# ── DocuSign e-signature (JWT grant: token + userinfo, no envelope is created) ────────────────────────────────────────

async def _esign(db) -> Result:
    from app.services import esign_provider_service as esp
    row = await db.get(esp.ESignProviderConfig, "DOCUSIGN") if db is not None else None
    if row is None:
        return NOT_CONFIGURED, "DocuSign is not configured (integration key, user id, account, private key)."
    rd = esp._readiness("DOCUSIGN", row)
    if not rd["ready"]:
        return NOT_CONFIGURED, mask_text(" ".join(rd["reasons"]), 250)
    ds = esp.DocuSign(dict(row.settings), esp._unseal(row.secrets_sealed), rd["mode"])
    esp._TOKENS.pop(ds.name, None)                                         # a fresh token: the test must not reuse a cached one
    try:
        await ds._auth()
    except esp.ProviderError as e:
        text = str(e).lower()
        if "consent_required" in text or e.status == 403:
            return PERMISSION_MISSING, "DocuSign says the user has not granted consent to the integration key."
        if e.definite and (e.status in (400, 401) or "invalid_grant" in text or "no matching account" in text):
            return AUTH_FAILED, mask_text(str(e), 200)
        return UNREACHABLE, mask_text(str(e), 200)
    except Exception as e:                                                 # a bad private key etc. cannot sign the assertion
        return AUTH_FAILED, f"The DocuSign login could not be built ({type(e).__name__})."
    return OK, "DocuSign issued a token and returned the account."


# ── S3-compatible object storage (list one key: proves endpoint, bucket and key pair) ────────────────────────────────

def _s3_state(e) -> Result:
    code, status_ = e.code, e.status
    if code in ("InvalidAccessKeyId", "SignatureDoesNotMatch", "InvalidToken", "ExpiredToken", "AuthorizationHeaderMalformed"):
        return AUTH_FAILED, f"The object store refused the access key ({code})."
    if code in ("AccessDenied", "AllAccessDisabled") or status_ == 403:
        return PERMISSION_MISSING, "The access key may not list this bucket."
    if code == "NoSuchBucket" or status_ == 404:
        return NOT_CONFIGURED, "The bucket does not exist on this endpoint."
    return UNREACHABLE, f"The object store answered HTTP {status_} ({code})."


async def s3_check(client) -> Result:
    from app.services.m51_s3 import S3Error
    try:
        await client._req("GET", "", query="list-type=2&max-keys=1")
    except S3Error as e:
        return _s3_state(e)
    except EgressBlocked as e:
        return UNREACHABLE, f"Blocked by the egress policy: {mask_text(str(e), 120)}"
    except httpx.HTTPError as e:
        return UNREACHABLE, f"The object store is not reachable ({type(e).__name__})."
    return OK, "The bucket answered a list request."


async def _object_storage(db) -> Result:
    from app.services.m51_storage import LocalBackend, cfg
    name = str(cfg("M51_STORAGE_BACKEND", "local")).lower()
    if name != "s3":
        try:
            root = LocalBackend().root
            with tempfile.NamedTemporaryFile(dir=root, prefix=".probe-", delete=True):
                pass
        except OSError as e:
            return UNREACHABLE, f"The media directory is not writable ({type(e).__name__})."
        return INTERNAL_OK, "Local disk storage is writable (no external account involved)."
    from app.services.m51_s3 import S3Client, S3Error
    try:
        client = S3Client(cfg("M51_S3_ENDPOINT", ""), cfg("M51_S3_BUCKET", ""), cfg("M51_S3_ACCESS_KEY", ""), cfg("M51_S3_SECRET_KEY", ""),
                          cfg("M51_S3_REGION", "us-east-1"), retries=1, backoff=0.2, allow_private=bool(cfg("M51_S3_ALLOW_PRIVATE", False)))
    except S3Error:
        return NOT_CONFIGURED, "S3 endpoint, bucket and access key are not entered."
    return await s3_check(client)


# ── KRA eTIMS (provider aware) ─────────────────────────────────────────────────────────────────────────────────────────

async def _etims(db) -> Result:
    provider = str(getattr(settings, "ETIMS_PROVIDER", "simulation")).lower()
    if provider not in ("oscu", "http"):
        return SIMULATED, "Simulation mode: invoices are signed inside the ERP and no KRA account is involved."
    if not settings.ETIMS_CONFIGURED:
        return NOT_CONFIGURED, "eTIMS API address, PIN and branch id are not entered."
    if provider == "http":
        r = await _send("GET", settings.ETIMS_API_URL, "The eTIMS middleware")
        if isinstance(r, tuple):
            return r
        if r.status_code in (401, 403):
            return _from_status(r.status_code, "The eTIMS middleware")
        if r.status_code >= 500:
            return UNREACHABLE, f"The eTIMS middleware answered HTTP {r.status_code}."
        return OK, "The eTIMS middleware is reachable (it has no credential check; the first submission proves the login)."
    from app.services.etims_oscu import OscuETIMSConnector, _kra_dt
    if not settings.ETIMS_DEVICE_SERIAL_NO:
        return NOT_CONFIGURED, "The OSCU device serial number is not entered."
    c = OscuETIMSConnector(settings)
    try:
        if c.cmc_key:
            res = await c.sync_codes(_kra_dt(None))                        # read-only code list with the device key
            ok, code, msg = res["ok"], res["result_code"], ""
        else:
            res = await c.initialize()                                     # device initialisation answers without a key
            ok, code, msg = res["ok"], res["result_code"], res.get("message") or ""
    except (ConnectionError, httpx.HTTPError, EgressBlocked) as e:
        return UNREACHABLE, f"KRA eTIMS is not reachable ({type(e).__name__})."
    if ok:
        return OK, "KRA eTIMS accepted the device identity."
    return AUTH_FAILED, mask_text(f"KRA eTIMS refused the device (resultCd {code}) {msg}".strip(), 200)


# ── MQTT broker (CONNECT, then SUBSCRIBE to the first topic filter) ───────────────────────────────────────────────────

def _mqtt_str(s: str) -> bytes:
    b = s.encode()
    return len(b).to_bytes(2, "big") + b


def _mqtt_len(n: int) -> bytes:
    out = bytearray()
    while True:
        n, digit = divmod(n, 128)
        out.append(digit | (0x80 if n else 0))
        if not n:
            return bytes(out)


def mqtt_connect_packet(client_id: str, user: str, password: str) -> bytes:
    flags = 0x02 | (0x80 if user else 0) | (0x40 if user and password else 0)
    body = _mqtt_str("MQTT") + bytes([4, flags]) + (30).to_bytes(2, "big") + _mqtt_str(client_id)
    if user:
        body += _mqtt_str(user) + (_mqtt_str(password) if password else b"")
    return b"\x10" + _mqtt_len(len(body)) + body


def mqtt_subscribe_packet(topic: str) -> bytes:
    body = (1).to_bytes(2, "big") + _mqtt_str(topic) + b"\x01"
    return b"\x82" + _mqtt_len(len(body)) + body


async def _mqtt(db) -> Result:
    from app.services.mqtt_bridge import BridgeConfigError, broker_endpoint
    if not settings.MQTT_BROKER_URL:
        return NOT_CONFIGURED, "The MQTT broker address is not entered."
    try:
        host, port, tls = broker_endpoint(settings.MQTT_BROKER_URL, settings.ENVIRONMENT)
    except BridgeConfigError as e:
        return NOT_CONFIGURED, mask_text(str(e), 200)
    mode = egress_mode()
    if mode == "off" or (mode == "local" and not _is_local_host(host)):
        return UNREACHABLE, f"Blocked by the egress policy: only local brokers are allowed here; refused {host}."
    ctx = ssl.create_default_context(cafile=settings.MQTT_CA_FILE or None) if tls else None
    topics = [t.strip() for t in settings.MQTT_TOPICS.split(",") if t.strip()]
    group = settings.MQTT_SHARED_GROUP.strip()
    flt = (f"$share/{group}/{topics[0]}" if group else topics[0]) if topics else None
    writer = None
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port, ssl=ctx), 8)
        writer.write(mqtt_connect_packet("povu-probe-" + os.urandom(3).hex(), settings.MQTT_USERNAME, settings.MQTT_PASSWORD))
        await writer.drain()
        head = await asyncio.wait_for(reader.readexactly(4), 8)
        if head[0] != 0x20:
            return UNREACHABLE, "The server on that port did not answer like an MQTT broker."
        rc = head[3]
        if rc in (4, 134):
            return AUTH_FAILED, "The broker refused the username or password."
        if rc in (5, 135):
            return PERMISSION_MISSING, "The broker says this user is not authorised to connect."
        if rc != 0:
            return UNREACHABLE, f"The broker refused the connection (code {rc})."
        if flt:
            writer.write(mqtt_subscribe_packet(flt))
            await writer.drain()
            ack = await asyncio.wait_for(reader.readexactly(5), 8)
            if ack[0] == 0x90 and ack[4] == 0x80:
                return PERMISSION_MISSING, "The broker accepted the login but refused the topic subscription."
        writer.write(b"\xe0\x00")
        await writer.drain()
    except ssl.SSLError as e:
        return UNREACHABLE, f"The TLS handshake with the broker failed ({type(e).__name__})."
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
        return UNREACHABLE, f"The MQTT broker is not reachable ({type(e).__name__})."
    finally:
        if writer is not None:
            writer.close()
    return OK, "The broker accepted the login" + (" and the topic subscription." if flt else ".")


# ── Microsoft 365 (Entra app): calendar and mail ──────────────────────────────────────────────────────────────────────

_MULTI_TENANT = ("", "common", "organizations", "consumers")


async def _microsoft(db) -> Result:
    if not (settings.MICROSOFT_OAUTH_CLIENT_ID and settings.MICROSOFT_OAUTH_CLIENT_SECRET):
        return NOT_CONFIGURED, "The Microsoft Entra app (client id and secret) is not entered."
    tenant = (settings.MICROSOFT_OAUTH_TENANT or "").strip()
    if tenant.lower() in _MULTI_TENANT:
        return await _microsoft_connected_account(db)
    g = urlsplit(settings.MICROSOFT_GRAPH_BASE_URL)
    r = await _send("POST", f"{settings.MICROSOFT_LOGIN_BASE_URL.rstrip('/')}/{tenant}/oauth2/v2.0/token", "Microsoft identity platform",
                    data={"grant_type": "client_credentials", "client_id": settings.MICROSOFT_OAUTH_CLIENT_ID,
                          "client_secret": settings.MICROSOFT_OAUTH_CLIENT_SECRET, "scope": f"{g.scheme}://{g.netloc}/.default"})
    if isinstance(r, tuple):
        return r
    if 200 <= r.status_code < 300 and _json(r).get("access_token"):
        return OK, "Microsoft issued an app token for Graph."
    err = str(_json(r).get("error") or "")
    if err in ("unauthorized_client", "invalid_scope", "consent_required", "interaction_required") or r.status_code == 403:
        return PERMISSION_MISSING, f"Microsoft says the app has no consent for Graph ({err or r.status_code})."
    if err in ("invalid_client", "invalid_request", "unauthorized") or r.status_code in (400, 401):
        return AUTH_FAILED, f"Microsoft refused the app credentials ({err or r.status_code})."
    return UNREACHABLE, f"Microsoft answered HTTP {r.status_code}."


async def _microsoft_connected_account(db) -> Result:
    """With the multi-tenant authority an app-only token is impossible; test through a user who already connected."""
    from sqlalchemy import select
    from app.models.oauth_connection import OAuthConnection
    from app.services import calendar_sync_service as cal, oauth_service as oauth
    conn = None
    if db is not None:
        conn = (await db.execute(select(OAuthConnection).where(OAuthConnection.provider == "microsoft",
                                                               OAuthConnection.status == "CONNECTED").limit(1))).scalars().first()
    if conn is None:
        return NOT_CONFIGURED, ("The Entra app uses the multi-tenant authority, so only a connected account can prove it: "
                                "connect a Microsoft account, or enter the tenant id in Provider keys.")
    try:
        r = await cal._call(db, conn, "GET", settings.MICROSOFT_GRAPH_BASE_URL.rstrip("/") + "/me", params={"$select": "id"})
    except oauth.OAuthReauthRequired:
        return AUTH_FAILED, "Microsoft rejected the stored token; the user must reconnect."
    except (oauth.OAuthTemporaryError, cal.CalendarApiError) as e:
        return UNREACHABLE, mask_text(str(e), 200)
    return _from_status(r.status_code, "Microsoft Graph")


# ── SSO (OIDC discovery + client check, or SAML IdP certificate and endpoint) ─────────────────────────────────────────

async def _sso(db) -> Result:
    if db is None:
        return NOT_CONFIGURED, "Single sign-on is not configured."
    from app.services import saml_service, sso_service
    oidc = await sso_service.active_config(db)
    saml = await saml_service.active_config(db)
    if oidc is None and saml is None:
        return NOT_CONFIGURED, "No active single sign-on provider is set up."
    results = []
    if oidc is not None:
        results.append(("OIDC", *await _oidc_probe(oidc)))
    if saml is not None:
        results.append(("SAML", *await _saml_probe(saml)))
    return _worst(results, "Single sign-on provider answered: " + ", ".join(n for n, _, _ in results) + ".")


async def _oidc_probe(cfg) -> Result:
    from app.services import sso_service
    issuer = cfg.issuer.rstrip("/")
    r = await _send("GET", issuer + "/.well-known/openid-configuration", "The identity provider")
    if isinstance(r, tuple):
        return r
    if r.status_code != 200:
        return UNREACHABLE, f"The discovery document answered HTTP {r.status_code}."
    meta = _json(r)
    if str(meta.get("issuer", "")).rstrip("/") != issuer:
        return AUTH_FAILED, "The discovery issuer does not match the configured issuer."
    jr = await _send("GET", str(meta.get("jwks_uri") or ""), "The identity provider (signing keys)") if meta.get("jwks_uri") else None
    if jr is None or isinstance(jr, tuple) or not _json(jr).get("keys"):
        return UNREACHABLE, "The identity provider publishes no signing keys."
    secret = sso_service.decrypt(cfg.client_secret) if cfg.client_secret else None
    token_url = meta.get("token_endpoint")
    if token_url and secret:                     # a deliberately invalid code: only the client login is judged
        tr = await _send("POST", token_url, "The identity provider (token endpoint)",
                         data={"grant_type": "authorization_code", "code": "povu-connection-test", "redirect_uri": sso_service.redirect_uri(),
                               "client_id": cfg.client_id, "client_secret": secret, "code_verifier": "x" * 43})
        if not isinstance(tr, tuple):
            err = str(_json(tr).get("error") or "")
            if err in ("invalid_client", "unauthorized_client") or tr.status_code == 401:
                return AUTH_FAILED, "The identity provider refused the client id or secret."
    return OK, "Discovery, signing keys and client login are fine."


async def _saml_probe(cfg) -> Result:
    from app.services import saml_service
    try:
        info = saml_service.check_certificate(cfg.idp_x509_cert)
    except Exception as e:                                                # noqa: BLE001 - any bad certificate is reported, not raised
        return AUTH_FAILED, f"The identity provider certificate cannot be read ({type(e).__name__})."
    expires = info.get("not_after") or info.get("expires")
    if isinstance(expires, str):
        try:
            expires = datetime.fromisoformat(expires.replace("Z", "+00:00"))
        except ValueError:
            expires = None
    if isinstance(expires, datetime):
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < datetime.now(timezone.utc):
            return AUTH_FAILED, "The identity provider certificate has expired."
    r = await _send("GET", cfg.idp_sso_url, "The SAML sign-on endpoint")
    if isinstance(r, tuple):
        return r
    if r.status_code >= 500:
        return UNREACHABLE, f"The SAML sign-on endpoint answered HTTP {r.status_code}."
    return OK, "The sign-on endpoint is reachable and the certificate is valid."


# ── Warehouse export targets (own MinIO / S3, PostgreSQL, local folder) ───────────────────────────────────────────────

async def _warehouse(db) -> Result:
    if db is None:
        return NOT_CONFIGURED, "No export target is set up."
    from sqlalchemy import select
    from app.models.warehouse_export import ExportTarget
    from app.services import warehouse_export_service as wes
    targets = [t for t in (await db.execute(select(ExportTarget).where(ExportTarget.active.is_(True)))).scalars()
               if t.kind not in wes.CLOUD_KINDS]
    if not targets:
        return NOT_CONFIGURED, "No active export target (S3-compatible, PostgreSQL or local folder) is set up."
    results = []
    for t in targets:
        results.append((t.name, *await _warehouse_target(wes, t)))
    return _worst(results, f"{len(results)} export target(s) answered: " + ", ".join(n for n, _, _ in results) + ".")


async def _warehouse_target(wes, t) -> Result:
    if t.kind == "LOCAL_DIR":
        root = (t.config or {}).get("dir")
        if not root:
            return NOT_CONFIGURED, "No folder is entered."
        try:
            os.makedirs(root, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=root, prefix=".probe-", delete=True):
                pass
        except OSError as e:
            return PERMISSION_MISSING, f"The folder is not writable ({type(e).__name__})."
        return OK, "The folder is writable."
    if t.kind == "S3":
        cfg = t.config or {}
        if not (cfg.get("endpoint_url") and cfg.get("bucket") and cfg.get("access_key") and t.secret):
            return NOT_CONFIGURED, "Endpoint, bucket and keys are not all entered."
        try:
            client = wes.S3Writer(t)._client()
        except wes.ExportError as e:
            return NOT_CONFIGURED, mask_text(str(e), 200)
        except EgressBlocked as e:
            return UNREACHABLE, f"Blocked by the egress policy: {mask_text(str(e), 120)}"
        return await s3_check(client)
    if t.kind == "POSTGRES":
        try:
            conn = await asyncio.wait_for(wes.PostgresWriter(t)._conn(), 10)
        except wes.ExportError as e:
            return NOT_CONFIGURED, mask_text(str(e), 200)
        except EgressBlocked as e:
            return UNREACHABLE, f"Blocked by the egress policy: {mask_text(str(e), 120)}"
        except Exception as e:                                            # asyncpg raises its own classes
            name = type(e).__name__
            if name in ("InvalidPasswordError", "InvalidAuthorizationSpecificationError"):
                return AUTH_FAILED, "PostgreSQL refused the user or password."
            if name in ("InsufficientPrivilegeError", "InvalidCatalogNameError"):
                return PERMISSION_MISSING, f"PostgreSQL refused access to the database ({name})."
            return UNREACHABLE, f"PostgreSQL is not reachable ({name})."
        try:
            await conn.fetchval("SELECT 1")
        finally:
            await conn.close()
        return OK, "PostgreSQL accepted the login."
    return NOT_CONFIGURED, f"Target kind {t.kind} has no connection test."


PROBES: dict[str, Callable[..., Awaitable[Result]]] = {
    "JUMIA_SELLER": _jumia, "STRIPE": _stripe, "FLUTTERWAVE": _flutterwave, "SOCIAL_PUBLISHING": _social, "ESIGN": _esign,
    "OBJECT_STORAGE": _object_storage, "ETIMS": _etims, "IOT": _mqtt, "CALENDAR_SYNC": _microsoft, "EMAIL_SYNC": _microsoft,
    "SSO": _sso, "WAREHOUSE_EXPORT": _warehouse,
}
