"""Provider credentials entered from the app (owner 2026-11-20): M-Pesa, SMS, WhatsApp and outgoing e-mail.

The owner types the keys once in Integrations → Provider keys; they are stored encrypted (Fernet, key derived from
SECRET_KEY) in system_configs and applied onto the running settings, so every service that reads settings.MPESA_*,
settings.SMS_*, settings.WHATSAPP_* or settings.SMTP_* uses them at once. Other workers pick them up within a minute
(refresh loop in main.py). Values from .env stay the fallback; a blank secret in the form keeps the stored one.
Secrets never leave the server: the API reports only whether each one is set.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import settings

log = logging.getLogger(__name__)
KEY_PREFIX = "provider_credentials."

# provider -> [(form field, settings attribute, label, secret?)]
PROVIDERS: dict[str, dict[str, Any]] = {
    "mpesa": {"label": "M-Pesa (Safaricom Daraja)", "fields": [
        ("environment", "MPESA_ENV", "Environment (sandbox or production)", False),
        ("shortcode", "MPESA_SHORTCODE", "Paybill / till number (shortcode)", False),
        ("transaction_type", "MPESA_TRANSACTION_TYPE", "CustomerPayBillOnline or CustomerBuyGoodsOnline", False),
        ("consumer_key", "MPESA_CONSUMER_KEY", "Consumer key", True),
        ("consumer_secret", "MPESA_CONSUMER_SECRET", "Consumer secret", True),
        ("passkey", "MPESA_PASSKEY", "Lipa na M-Pesa passkey", True),
        ("callback_url", "MPESA_CALLBACK_URL", "Callback URL (public address of this server)", False),
        ("callback_secret", "MPESA_CALLBACK_SECRET", "Callback secret token", True),
    ]},
    "sms": {"label": "SMS", "fields": [
        ("provider", "SMS_PROVIDER", "Provider: africastalking or twilio", False),
        ("account", "SMS_ACCOUNT_SID", "Username (Africa's Talking) or Account SID (Twilio)", False),
        ("api_key", "SMS_AUTH_TOKEN", "API key / auth token", True),
        ("sender_id", "SMS_SENDER_ID", "Sender ID or from-number", False),
    ]},
    "whatsapp": {"label": "WhatsApp Business (Meta Cloud API)", "fields": [
        ("phone_number_id", "WHATSAPP_PHONE_NUMBER_ID", "Phone number ID", False),
        ("access_token", "WHATSAPP_ACCESS_TOKEN", "Permanent access token", True),
        ("app_secret", "WHATSAPP_APP_SECRET", "App secret (verifies incoming webhooks)", True),
    ]},
    "email": {"label": "Outgoing e-mail (SMTP) — invoices, campaigns", "fields": [
        ("host", "SMTP_HOST", "SMTP server", False),
        ("port", "SMTP_PORT", "Port (587)", False),
        ("username", "SMTP_USERNAME", "Username", False),
        ("password", "SMTP_PASSWORD", "Password", True),
        ("from_email", "SMTP_FROM_EMAIL", "From address", False),
        ("enabled", "CRM_OUTBOUND_EMAIL_ENABLED", "Send e-mail (true/false)", False),
    ]},
    "voice": {"label": "Voice calls (Africa's Talking Voice)", "fields": [
        ("provider", "VOICE_PROVIDER", "Provider: africastalking", False),
        ("username", "VOICE_AT_USERNAME", "Username", False),
        ("api_key", "VOICE_AT_API_KEY", "API key", True),
        ("phone_number", "VOICE_AT_PHONE_NUMBER", "Voice number (+254…)", False),
        ("callback_secret", "VOICE_CALLBACK_SECRET", "Callback secret token", True),
    ]},
    # M60: web-shop connectors and the Stripe webhook signing secret (Stripe API keys are saved in Finance > card payments).
    "shopify": {"label": "Shopify (custom app)", "fields": [
        ("shop_domain", "SHOPIFY_SHOP_DOMAIN", "Shop domain (<name>.myshopify.com)", False),
        ("access_token", "SHOPIFY_ACCESS_TOKEN", "Admin API access token", True),
        ("webhook_secret", "SHOPIFY_WEBHOOK_SECRET", "Client secret (verifies webhooks)", True),
        ("webhook_token", "SHOPIFY_WEBHOOK_TOKEN", "Webhook URL token (multi-company servers)", True),
        ("location_id", "SHOPIFY_LOCATION_ID", "Shopify location id (stock)", False),
        ("customer_id", "SHOPIFY_CUSTOMER_ID", "ERP web-store customer id", False),
        ("warehouse_id", "SHOPIFY_WAREHOUSE_ID", "ERP warehouse id", False),
    ]},
    "woocommerce": {"label": "WooCommerce (REST API v3)", "fields": [
        ("site_url", "WOOCOMMERCE_SITE_URL", "Shop address (https://...)", False),
        ("consumer_key", "WOOCOMMERCE_CONSUMER_KEY", "Consumer key", True),
        ("consumer_secret", "WOOCOMMERCE_CONSUMER_SECRET", "Consumer secret", True),
        ("webhook_secret", "WOOCOMMERCE_WEBHOOK_SECRET", "Webhook secret (verifies webhooks)", True),
        ("webhook_token", "WOOCOMMERCE_WEBHOOK_TOKEN", "Webhook URL token (multi-company servers)", True),
        ("customer_id", "WOOCOMMERCE_CUSTOMER_ID", "ERP web-store customer id", False),
        ("warehouse_id", "WOOCOMMERCE_WAREHOUSE_ID", "ERP warehouse id", False),
    ]},
    "jumia": {"label": "Jumia Seller Center", "fields": [
        ("base_url", "JUMIA_BASE_URL", "Seller API address for your country", False),
        ("user_id", "JUMIA_USER_ID", "UserID (seller e-mail)", False),
        ("api_key", "JUMIA_API_KEY", "API key", True),
        ("customer_id", "JUMIA_CUSTOMER_ID", "ERP marketplace customer id", False),
        ("warehouse_id", "JUMIA_WAREHOUSE_ID", "ERP warehouse id", False),
        ("push_price", "JUMIA_PUSH_PRICE", "Also push selling prices (true/false)", False),
    ]},
    "stripe": {"label": "Stripe webhook", "fields": [
        ("webhook_secret", "STRIPE_WEBHOOK_SECRET", "Webhook signing secret (whsec_...)", True),
    ]},
    "brand_vault": {"label": "POVU Brand Vault server (approved brand and product images)", "fields": [
        ("base_url", "BRAND_VAULT_URL", "Vault server address (https://vault.example.com)", False),
        ("api_key", "BRAND_VAULT_API_KEY", "Service API key (role erp)", True),
        ("webhook_secret", "BRAND_VAULT_WEBHOOK_SECRET", "Webhook signing secret", True),
    ]},
    # M43.S00.T004: delegated OAuth apps (mail + calendar). Client registration with Google / Microsoft is a future
    # activation step (M47.S02.T002); until then these stay empty and the connectors report NOT_CONFIGURED.
    "google": {"label": "Google OAuth app (Gmail, Google Calendar)", "fields": [
        ("client_id", "GOOGLE_OAUTH_CLIENT_ID", "OAuth client ID", False),
        ("client_secret", "GOOGLE_OAUTH_CLIENT_SECRET", "OAuth client secret", True),
    ]},
    # M60 G1b: AI providers, S3-compatible object storage and direct bank API connections (these were .env only).
    "ai": {"label": "AI providers (Claude, OpenAI, Gemini)", "fields": [
        ("provider", "AI_PROVIDER", "Preferred provider: auto, anthropic, openai, gemini or mock", False),
        ("anthropic_api_key", "ANTHROPIC_API_KEY", "Anthropic (Claude) API key", True),
        ("openai_api_key", "OPENAI_API_KEY", "OpenAI API key", True),
        ("gemini_api_key", "GEMINI_API_KEY", "Google Gemini API key", True),
    ]},
    "object_storage": {"label": "Object storage (own MinIO or S3-compatible) for media and exports", "fields": [
        ("backend", "M51_STORAGE_BACKEND", "Storage: local (server disk) or s3", False),
        ("endpoint", "M51_S3_ENDPOINT", "Endpoint (https://minio.example.com)", False),
        ("bucket", "M51_S3_BUCKET", "Bucket", False),
        ("region", "M51_S3_REGION", "Region (us-east-1 for MinIO)", False),
        ("access_key", "M51_S3_ACCESS_KEY", "Access key", False),
        ("secret_key", "M51_S3_SECRET_KEY", "Secret key", True),
        ("allow_private", "M51_S3_ALLOW_PRIVATE", "Plain http to a private LAN store (true/false)", False),
    ]},
    "bank_api": {"label": "Bank API connections (one entry per bank, statements and balances)", "fields": [
        ("configs_json", "BANK_API_CONFIGS_JSON", "Bank connections as JSON: {\"<credentials_ref>\": {base_url, token_url, client_id, client_secret, ...}}", True),
    ]},
    "microsoft": {"label": "Microsoft Entra app (Outlook mail, Outlook Calendar)", "fields": [
        ("client_id", "MICROSOFT_OAUTH_CLIENT_ID", "Application (client) ID", False),
        ("client_secret", "MICROSOFT_OAUTH_CLIENT_SECRET", "Client secret", True),
        ("tenant", "MICROSOFT_OAUTH_TENANT", "Tenant (common, organizations or a tenant ID)", False),
    ]},
    # M60 INT-002/043: every connector with a settings-based adapter keeps its credentials here (encrypted), never in config_json.
    "meta_ads": {"label": "Meta Ads (Marketing API)", "fields": [
        ("access_token", "META_ADS_ACCESS_TOKEN", "Marketing API access token", True),
        ("pixel_id", "META_PIXEL_ID", "Meta pixel / dataset ID (conversions)", False),
    ]},
    "google_ads": {"label": "Google Ads", "fields": [
        ("developer_token", "GOOGLE_ADS_DEVELOPER_TOKEN", "Developer token", True),
        ("access_token", "GOOGLE_ADS_ACCESS_TOKEN", "OAuth access token", True),
        ("login_customer_id", "GOOGLE_ADS_LOGIN_CUSTOMER_ID", "Manager (login) customer ID", False),
        ("conversion_action", "GOOGLE_ADS_CONVERSION_ACTION", "Conversion action resource name", False),
    ]},
    "linkedin_ads": {"label": "LinkedIn Ads", "fields": [
        ("access_token", "LINKEDIN_ADS_ACCESS_TOKEN", "Marketing API access token", True),
        ("access_tier", "LINKEDIN_ADS_ACCESS_TIER", "Access tier: development or standard", False),
        ("conversion_id", "LINKEDIN_ADS_CONVERSION_ID", "Conversion rule ID", False),
    ]},
    "tiktok_ads": {"label": "TikTok Ads", "fields": [
        ("access_token", "TIKTOK_ADS_ACCESS_TOKEN", "Business API access token", True),
        ("app_secret", "TIKTOK_ADS_APP_SECRET", "App secret", True),
        ("event_source_id", "TIKTOK_EVENT_SOURCE_ID", "Events API event set ID", False),
    ]},
    "social": {"label": "Social publishing (Facebook, Instagram, LinkedIn, TikTok, YouTube, X)", "fields": [
        ("meta_app_id", "META_APP_ID", "Meta app ID", False),
        ("meta_app_secret", "META_APP_SECRET", "Meta app secret (verifies webhooks)", True),
        ("meta_webhook_verify_token", "META_WEBHOOK_VERIFY_TOKEN", "Meta webhook verify token", True),
        ("meta_page_access_token", "META_PAGE_ACCESS_TOKEN", "Facebook Page / Instagram access token", True),
        ("linkedin_access_token", "LINKEDIN_SOCIAL_ACCESS_TOKEN", "LinkedIn organisation access token", True),
        ("tiktok_access_token", "TIKTOK_SOCIAL_ACCESS_TOKEN", "TikTok Content Posting access token", True),
        ("tiktok_client_secret", "TIKTOK_CLIENT_SECRET", "TikTok client secret (verifies webhooks)", True),
        ("youtube_access_token", "YOUTUBE_SOCIAL_ACCESS_TOKEN", "YouTube access token", True),
        ("x_access_token", "X_SOCIAL_ACCESS_TOKEN", "X access token", True),
    ]},
    "etims": {"label": "KRA eTIMS", "fields": [
        ("provider", "ETIMS_PROVIDER", "simulation or http", False),
        ("api_url", "ETIMS_API_URL", "KRA / middleware base URL", False),
        ("pin", "ETIMS_PIN", "Taxpayer PIN", False),
        ("branch_id", "ETIMS_BRANCH_ID", "Branch ID (bhfId)", False),
        ("device_serial_no", "ETIMS_DEVICE_SERIAL_NO", "Device serial number", False),
        ("environment", "ETIMS_ENV", "sandbox or production", False),
    ]},
    "mqtt": {"label": "MQTT broker (factory IoT)", "fields": [
        ("broker_url", "MQTT_BROKER_URL", "Broker URL (mqtts://host:8883)", False),
        ("username", "MQTT_USERNAME", "Username", False),
        ("password", "MQTT_PASSWORD", "Password", True),
        ("topics", "MQTT_TOPICS", "Topic filters (comma separated)", False),
    ]},
}
REQUIRED = {"voice": ("provider", "username", "api_key", "phone_number", "callback_secret"), "google": ("client_id", "client_secret"), "microsoft": ("client_id", "client_secret"), "mpesa": ("shortcode", "consumer_key", "consumer_secret", "passkey"), "sms": ("provider", "account", "api_key"),
            "whatsapp": ("phone_number_id", "access_token"), "email": ("host", "from_email"),
            "meta_ads": ("access_token",), "google_ads": ("developer_token", "access_token"), "linkedin_ads": ("access_token",),
            "tiktok_ads": ("access_token",), "social": ("meta_page_access_token",),
            "etims": ("api_url", "pin", "branch_id"), "mqtt": ("broker_url",),
            "shopify": ("shop_domain", "access_token"), "woocommerce": ("site_url", "consumer_key", "consumer_secret"),
            "jumia": ("base_url", "user_id", "api_key"), "stripe": ("webhook_secret",),
            "brand_vault": ("base_url", "api_key"), "ai": (), "object_storage": ("endpoint", "bucket", "access_key", "secret_key"),
            "bank_api": ("configs_json",)}
ANY_OF = {"ai": ("anthropic_api_key", "openai_api_key", "gemini_api_key")}     # configured when at least one of these is set
MULTILINE = {("bank_api", "configs_json")}                                   # shown as a text area in the form


def _cipher() -> Fernet:
    key = hashlib.sha256(b"fmcg-erp:provider-credentials:v1\0" + settings.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key))


async def _load(db) -> dict[str, dict[str, str]]:
    from app.models.utilities import SystemConfig

    out = {}
    for cfg in (await db.execute(select(SystemConfig).where(SystemConfig.key.like(f"{KEY_PREFIX}%")))).scalars():
        name = cfg.key[len(KEY_PREFIX):]
        try:
            out[name] = json.loads(_cipher().decrypt(cfg.value.encode()).decode()) if cfg.value else {}
        except (InvalidToken, ValueError):
            log.error("provider credentials %s cannot be decrypted (SECRET_KEY changed?)", name)
    return out


def _json_dict(raw: str) -> dict:
    try:
        out = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def bank_entries(stored_raw: str, env_raw: str) -> list[dict]:
    """Which banks are set up and where each entry comes from; never the client id or secret."""
    stored, env = _json_dict(stored_raw), _json_dict(env_raw)
    return [{"credentials_ref": ref, "source": "erp" if ref in stored else "env",
             "base_url": (stored.get(ref) or env.get(ref) or {}).get("base_url")} for ref in sorted({**env, **stored})]


def validate_bank_configs(raw: str) -> dict:
    """The entries must parse and name a base URL, a token URL and the client credentials (typed here or an env variable)."""
    try:
        cfgs = json.loads(raw)
    except ValueError:
        raise HTTPException(422, "Bank API connections must be valid JSON.") from None
    if not isinstance(cfgs, dict) or not cfgs:
        raise HTTPException(422, "Bank API connections must be a JSON object with one entry per bank.")
    for ref, cfg in cfgs.items():
        if not isinstance(cfg, dict):
            raise HTTPException(422, f"Bank entry {ref}: must be an object.")
        if not all(str(cfg.get(key) or "").startswith(("https://", "http://")) for key in ("base_url", "token_url")):
            raise HTTPException(422, f"Bank entry {ref}: base_url and token_url must be web addresses starting with https://.")
        if not all(cfg.get(what) or cfg.get(what + "_env") for what in ("client_id", "client_secret")):
            raise HTTPException(422, f"Bank entry {ref}: client_id and client_secret are required.")
    return cfgs


def _coerce(attr: str, value: str):
    current = getattr(settings, attr, None)
    if isinstance(current, bool):
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if isinstance(current, int):
        return int(value)
    return value


async def apply(db) -> None:
    """Make the stored credentials of the ACTIVE company (the default company outside a company context) the values that
    `settings.X` returns for that company (startup, refresh loop per company, after a save). Another company never sees them."""
    from app.core.config import COMPANY_OVERLAYS, CREDENTIAL_ATTRS, MULTI_COMPANY
    from app.core.tenant_context import current_company_id
    from sqlalchemy import text
    CREDENTIAL_ATTRS.update(f[1] for spec in PROVIDERS.values() for f in spec["fields"])
    # N3: with several active companies, only the default company keeps the .env keys as fallback; every other company without
    # stored keys is NOT_CONFIGURED (settings.X returns the code default for it)
    MULTI_COMPANY[0] = ((await db.execute(text("SELECT count(*) FROM companies WHERE is_active"))).scalar() or 0) > 1
    cid = current_company_id.get() or (await db.execute(text("SELECT app_default_company_id()"))).scalar()
    stored = await _load(db)
    overlay: dict[str, Any] = {}
    for name, values in stored.items():
        for field, attr, _, _ in PROVIDERS.get(name, {}).get("fields", []):
            if values.get(field) not in (None, ""):
                try:
                    overlay[attr] = _coerce(attr, values[field])
                except ValueError:
                    log.warning("provider %s: bad value for %s", name, field)
    if "BANK_API_CONFIGS_JSON" in overlay:        # entries typed in the ERP win per bank; banks only in the .env file stay usable
        env_cfg = _json_dict(object.__getattribute__(settings, "BANK_API_CONFIGS_JSON"))
        overlay["BANK_API_CONFIGS_JSON"] = json.dumps({**env_cfg, **_json_dict(overlay["BANK_API_CONFIGS_JSON"])})
    if cid is not None:
        COMPANY_OVERLAYS[cid] = overlay
    from app.services import connector_enablement
    await connector_enablement.refresh(db)        # connectors switched on although off by default


async def status(db) -> list[dict]:
    stored = await _load(db)
    out = []
    for name, spec in PROVIDERS.items():
        values = stored.get(name, {})
        fields = []
        for field, attr, label, secret in spec["fields"]:
            current = values.get(field) or getattr(settings, attr, "") or ""
            fields.append({"field": field, "label": label, "secret": secret, "is_set": bool(str(current).strip()),
                           "value": None if secret else str(current)})
        is_set = {f["field"]: f["is_set"] for f in fields}
        configured = any(is_set[r] for r in ANY_OF[name]) if name in ANY_OF else all(is_set[r] for r in REQUIRED[name])
        for f in fields:
            f["multiline"] = (name, f["field"]) in MULTILINE
        item = {"provider": name, "label": spec["label"], "configured": configured, "fields": fields}
        if name == "bank_api":
            item["entries"] = bank_entries(values.get("configs_json", ""), object.__getattribute__(settings, "BANK_API_CONFIGS_JSON"))
        out.append(item)
    return out


async def save(db, provider: str, values: dict, user_id, commit: bool = True) -> None:
    from app.models.utilities import ConfigCategory, SystemConfig

    spec = PROVIDERS.get(provider)
    if spec is None:
        raise HTTPException(404, "Unknown provider")
    allowed = {f[0]: f for f in spec["fields"]}
    unknown = set(values) - set(allowed)
    if unknown:
        raise HTTPException(422, f"Unknown fields: {', '.join(sorted(unknown))}")
    merged = dict((await _load(db)).get(provider, {}))
    for field, raw in values.items():
        value = "" if raw is None else str(raw).strip()
        multiline = (provider, field) in MULTILINE
        if (("\n" in value or "\r" in value) and not multiline) or len(value) > (20000 if multiline else 2000):
            raise HTTPException(422, f"{field}: invalid value")
        if allowed[field][3] and value == "":
            continue  # blank secret = keep the stored one
        try:
            _coerce(allowed[field][1], value) if value else None
        except ValueError:
            raise HTTPException(422, f"{field}: must be a number") from None
        merged[field] = value
    if provider == "mpesa" and merged.get("environment") not in (None, "", "sandbox", "production"):
        raise HTTPException(422, "environment must be sandbox or production")
    if provider == "brand_vault" and merged.get("base_url") and not str(merged["base_url"]).startswith(("http://", "https://")):
        raise HTTPException(422, "base_url must start with http:// or https://")
    if provider == "bank_api" and merged.get("configs_json"):
        validate_bank_configs(merged["configs_json"])
    if provider == "ai" and merged.get("provider") not in (None, "", "auto", "anthropic", "openai", "gemini", "mock"):
        raise HTTPException(422, "AI provider must be auto, anthropic, openai, gemini or mock")
    if provider == "object_storage":
        if merged.get("backend") not in (None, "", "local", "s3"):
            raise HTTPException(422, "Storage must be local or s3")
        if merged.get("endpoint") and not str(merged["endpoint"]).startswith(("http://", "https://")):
            raise HTTPException(422, "endpoint must start with http:// or https://")
    if provider == "sms" and merged.get("provider") not in (None, "", "twilio", "africastalking"):
        raise HTTPException(422, "SMS provider must be africastalking or twilio")
    key = KEY_PREFIX + provider
    cfg = (await db.execute(select(SystemConfig).where(SystemConfig.key == key))).scalar_one_or_none()
    if cfg is None:
        cfg = SystemConfig(key=key, category=ConfigCategory.SYSTEM, is_editable=False,
                           description=f"{spec['label']} credentials (encrypted)")
        db.add(cfg)
    cfg.value = _cipher().encrypt(json.dumps(merged).encode()).decode()
    cfg.updated_by_id = user_id
    await db.flush()
    await apply(db)
    if commit:
        await db.commit()
