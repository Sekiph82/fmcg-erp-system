from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from enum import Enum
from typing import Iterable

from app.core.config import settings


class IntegrationCapabilityStatus(str, Enum):
    LIVE_READY = "LIVE_READY"
    SANDBOX_READY = "SANDBOX_READY"
    SIMULATED_ONLY = "SIMULATED_ONLY"
    STUB_ONLY = "STUB_ONLY"
    DISABLED = "DISABLED"
    PLANNED = "PLANNED"          # catalog entry only: no adapter code exists yet


@dataclass(frozen=True)
class IntegrationCapability:
    provider: str
    label: str
    status: IntegrationCapabilityStatus
    live_env_vars: tuple[str, ...] = ()
    sandbox_supported: bool = False
    simulation_supported: bool = False
    production_execution_allowed: bool = False
    requires_signature_validation: bool = False
    frontend_route: str | None = None
    notes: str = ""
    # --- marketplace catalog (M60 INT-041): the catalog is DERIVED from this registry ---
    connector_code: str = ""          # marketplace code; empty = internal capability, not listed in the marketplace
    category: str = "Other"
    icon: str = "🔌"
    auth_type: str | None = None      # API_KEY | OAUTH2 | BASIC | WEBHOOK | NONE
    guide: str | None = None
    credential_provider: str | None = None   # key in provider_credentials.PROVIDERS (the central encrypted store)
    credential_store: str = "none"    # provider_credentials | own_table (adapter keeps its own encrypted row) | env_only | none
    live_capable: bool = False        # a real adapter that can send/receive on a live account once credentials are entered
    sync_op: str | None = None        # name of the console manual-sync operation, when one exists
    sla_minutes: int = 60             # target: a connector with no success for this long is a missed SLA (INT-055)
    version: str = "1.0.0"
    min_erp_version: str = "0.1.0"        # lowest ERP (settings.VERSION) this connector runs on
    depends_on: tuple[str, ...] = ()  # capability providers this one needs (dependency map, INT-051)
    cost_metering: str = "none"       # actual (provider-reported cost) | estimated (ERP-computed) | none (no cost recorded; INT-R018)
    # INT-R028: what the connector really is. external = talks to an outside provider or device; internal = works inside the ERP with
    # no outside account; catalog_only = listed, nothing built. live_verified: accepted against a live provider account (none is yet:
    # every adapter is tested against simulators; live commissioning is the owner's).
    implementation: str = "external"
    live_verified: bool = False

    def to_dict(self) -> dict:
        data = asdict(self)
        data["status"] = self.status.value
        data["live_env_vars"] = list(self.live_env_vars)
        data["depends_on"] = list(self.depends_on)
        return data


CAPABILITIES: tuple[IntegrationCapability, ...] = (
    IntegrationCapability(
        provider="MPESA_DARAJA",
        connector_code="mpesa_daraja", category="Payment", icon="📱", auth_type="API_KEY", credential_provider="mpesa", credential_store="provider_credentials", live_capable=True, sla_minutes=30,
        guide="Enter shortcode, consumer key/secret, passkey and callback URL under Integrations > Provider keys. Use sandbox first.",
        label="M-Pesa Daraja",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        live_env_vars=(
            "MPESA_CONSUMER_KEY",
            "MPESA_CONSUMER_SECRET",
            "MPESA_SHORTCODE",
            "MPESA_PASSKEY",
            "MPESA_CALLBACK_URL",
        ),
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        requires_signature_validation=True,
        frontend_route="/dashboard/integrations/mpesa",
        notes="Daraja STK push is implemented and falls back to sandbox simulation when credentials are missing.",
    ),
    IntegrationCapability(
        provider="WEBHOOKS",
        connector_code="webhooks", category="Platform", icon="🪝", auth_type="WEBHOOK", live_capable=True, sla_minutes=15,
        label="Webhook / Event Engine",
        status=IntegrationCapabilityStatus.LIVE_READY,
        sandbox_supported=True,
        production_execution_allowed=True,
        requires_signature_validation=True,
        frontend_route="/dashboard/webhooks",
        notes="Outbound delivery is HMAC-signed with per-subscription secrets (rotation supported), retried with "
              "exponential backoff and a dead-letter state; inbound callbacks verify signatures per provider.",
    ),
    IntegrationCapability(
        provider="AI_PROVIDERS",
        connector_code="ai_providers", category="AI", icon="🧠", auth_type="API_KEY", credential_provider="ai", credential_store="provider_credentials", live_capable=True, sla_minutes=60,
        label="AI Providers",
        status=IntegrationCapabilityStatus.SIMULATED_ONLY,
        live_env_vars=("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"),
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        frontend_route="/dashboard/ai",
        notes="Live providers are available when configured; mock mode must remain visibly labeled.",
    ),
    IntegrationCapability(
        provider="EMAIL_SYNC",
        connector_code="email_sync", category="Communication", icon="📧", auth_type="BASIC", credential_store="own_table", live_capable=True, sync_op="EMAIL_SYNC", sla_minutes=30,
        guide="Connect each mailbox (IMAP/SMTP app password) from the E-mail screen.",
        label="Mailboxes (Microsoft 365 Graph, IMAP/SMTP)",
        status=IntegrationCapabilityStatus.LIVE_READY,
        frontend_route="/dashboard/email",
        notes="Real IMAP in / SMTP out per connected mailbox (M36.S01.T001); Microsoft 365 (Graph) is the default mail provider (owner decision 2026-12-16); the Gmail adapter stays but is disabled by default (GMAIL_SYNC). Microsoft OAuth sign-in is a live gate.",
    ),
    IntegrationCapability(
        provider="WHATSAPP",
        connector_code="whatsapp_cloud", category="Communication", icon="💬", auth_type="OAUTH2", credential_provider="whatsapp", credential_store="provider_credentials", live_capable=True, sla_minutes=30,
        guide="Phone number ID and permanent access token from Meta Business Manager; app secret verifies inbound webhooks.",
        label="WhatsApp",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        live_env_vars=(),  # credentials stored in DB per WhatsAppConfig row, not env vars
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        requires_signature_validation=True,
        frontend_route="/dashboard/whatsapp",
        notes=(
            "Live Meta Cloud API send implemented. "
            "Credentials (api_token, business_phone_id, webhook_verify_token) stored in whatsapp_configs table. "
            "Set is_demo_mode=False via Config tab PATCH to enable live sends. "
            "Requires Meta Business Manager account, approved phone number, and system user access token."
        ),
    ),
    IntegrationCapability(
        provider="ETIMS",
        connector_code="kra_etims", category="Regulatory", icon="🏛️", auth_type="API_KEY", credential_provider="etims", credential_store="provider_credentials", live_capable=True, sla_minutes=60,
        guide="Kenya Revenue Authority eTIMS API for invoice signing. Required for VAT-registered businesses.",
        label="KRA eTIMS (Kenya e-Invoice)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        live_env_vars=(
            "ETIMS_API_URL",
            "ETIMS_PIN",
            "ETIMS_BRANCH_ID",
            "ETIMS_DEVICE_SERIAL_NO",
        ),
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=False,
        requires_signature_validation=True,
        frontend_route="/dashboard/finance/etims",
        notes=("Providers: oscu (direct KRA OSCU, live-capable once configured; field names are unverified against the KRA sandbox), "
               "http (third-party middleware) and simulation (default). Not production-approved: production_execution_allowed stays False "
               "until KRA sandbox validation is complete."),
    ),
    IntegrationCapability(
        provider="IOT",
        connector_code="mqtt_broker", category="IoT", icon="🏭", auth_type="BASIC", credential_provider="mqtt", credential_store="provider_credentials", live_capable=True, sla_minutes=15,
        label="IoT / Machine Streaming (MQTT)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        live_env_vars=("MQTT_BROKER_URL", "MQTT_USERNAME", "MQTT_PASSWORD", "MQTT_TOPICS"),
        production_execution_allowed=True,
        requires_signature_validation=True,
        frontend_route="/dashboard/iot",
        notes="Broker-agnostic MQTT bridge into native IoT ingest (readings, batches, machine states, "
              "threshold alerts, audited/idempotent ingest messages); verified against a local Mosquitto "
              "broker. TLS (mqtts) required in production. OPC-UA needs an edge gateway publishing to MQTT.",
    ),
    IntegrationCapability(
        provider="ECOMMERCE_SYNC",
        connector_code="shopify", category="E-Commerce", icon="🛒", auth_type="OAUTH2", credential_provider="shopify", credential_store="provider_credentials", live_capable=True, sync_op="ECOMMERCE_SYNC", sla_minutes=60,
        label="E-commerce sync (Shopify, WooCommerce, Jumia)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        live_env_vars=("SHOPIFY_SHOP_DOMAIN", "SHOPIFY_ACCESS_TOKEN", "SHOPIFY_LOCATION_ID",
                       "SHOPIFY_CUSTOMER_ID", "SHOPIFY_WAREHOUSE_ID"),
        production_execution_allowed=True,
        frontend_route="/dashboard/integrations/sync",
        notes="Order import and stock push dispatch to every configured store (Shopify, WooCommerce, Jumia; several can be active). Shopify is beta and becomes live-ready after its first real-store run; each store keeps its own credentials in Provider keys.",
    ),
    IntegrationCapability(
        provider="BARCODE_PRINTING",
        label="Barcode / Label Printing (ZPL / TSPL over TCP 9100)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        production_execution_allowed=True,
        frontend_route="/dashboard/gs1/print-queue",
        notes="GS1 lot (GS1-128) and SSCC labels are rendered as ZPL or TSPL and sent to registered private-network "
              "printers; verified against a raw TCP test listener. Physical printer/media acceptance is pending.",
    ),
    IntegrationCapability(
        provider="BANK_API",
        label="Bank API / Open Banking",
        status=IntegrationCapabilityStatus.SIMULATED_ONLY,
        simulation_supported=True,
        frontend_route="/dashboard/bank-api",
        notes=("Mock Kenyan sync stays simulated and is refused in production. Real bank connections are BANK_API_DIRECT; "
               "statement file import (BANK_STATEMENT_FILES) works with no bank credentials."),
    ),
    IntegrationCapability(
        provider="BANK_STATEMENT_FILES",
        label="Bank statement files (camt.053 / MT940 / OFX / CSV)",
        status=IntegrationCapabilityStatus.LIVE_READY,
        production_execution_allowed=True,
        frontend_route="/dashboard/bank-reconciliation/import",
        notes="Bank-exported files are parsed and imported after balance, currency and account checks; "
              "no bank credentials are needed.",
    ),
    IntegrationCapability(
        provider="GRAPHQL_API",
        label="GraphQL API (read-only)",
        status=IntegrationCapabilityStatus.LIVE_READY,
        production_execution_allowed=True,
        frontend_route="/dashboard/developer/graphql",
        notes="POST /api/v1/graphql: read-only queries for products, materials, customers, suppliers, sales, "
              "purchase and production orders and stock; same permissions as REST; mutations stay on REST.",
    ),
)


# Real adapters found in backend/app/services (M60 INT-041 / G-16).
_ADAPTER_CAPABILITIES: tuple[IntegrationCapability, ...] = (
    IntegrationCapability(
        provider="META_ADS",
        sync_op="META_ADS",
        label="Meta Ads (Facebook / Instagram)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="meta_ads",
        category="Marketing",
        icon="📲",
        auth_type="OAUTH2",
        credential_provider='meta_ads',
        credential_store='provider_credentials',
        frontend_route='/dashboard/marketing/ads',
        sla_minutes=240,
        live_capable=True,
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        notes='Read/report, campaign create/budget/pause and audience sync through ads_adapters; LIVE vs SIMULATED is decided fail-closed in ads_service. Needs a Marketing API access token and ad account.',
    ),
    IntegrationCapability(
        provider="GOOGLE_ADS",
        sync_op="GOOGLE_ADS",
        label="Google Ads",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="google_ads",
        category="Marketing",
        icon="🔎",
        auth_type="OAUTH2",
        credential_provider='google_ads',
        credential_store='provider_credentials',
        frontend_route='/dashboard/marketing/ads',
        sla_minutes=240,
        live_capable=True,
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        notes='Google Ads API reporting and campaign mutations plus Data Manager audience ingest. Needs developer token, access token and customer id.',
    ),
    IntegrationCapability(
        provider="LINKEDIN_ADS",
        sync_op="LINKEDIN_ADS",
        label="LinkedIn Ads",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="linkedin_ads",
        category="Marketing",
        icon="💼",
        auth_type="OAUTH2",
        credential_provider='linkedin_ads',
        credential_store='provider_credentials',
        frontend_route='/dashboard/marketing/ads',
        sla_minutes=240,
        live_capable=True,
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        notes='LinkedIn Marketing API reporting, campaign mutations and predictive audiences.',
    ),
    IntegrationCapability(
        provider="TIKTOK_ADS",
        sync_op="TIKTOK_ADS",
        label="TikTok Ads",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="tiktok_ads",
        category="Marketing",
        icon="🎵",
        auth_type="OAUTH2",
        credential_provider='tiktok_ads',
        credential_store='provider_credentials',
        frontend_route='/dashboard/marketing/ads',
        sla_minutes=240,
        live_capable=True,
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        notes='TikTok Business API reporting, campaign mutations and lookalike audiences.',
    ),
    IntegrationCapability(
        provider="SOCIAL_PUBLISHING",
        sync_op="SOCIAL_PUBLISHING",
        label="Social publishing (Facebook, Instagram, LinkedIn, TikTok, YouTube, X)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="social_publishing",
        category="Marketing",
        icon="📣",
        auth_type="OAUTH2",
        credential_provider='social',
        credential_store='provider_credentials',
        frontend_route='/dashboard/marketing/social',
        sla_minutes=240,
        depends_on=('META_ADS',),
        live_capable=True,
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        notes='Organic publishing state machine through documented platform APIs plus comment-to-DM automation.',
    ),
    IntegrationCapability(
        provider="AUDIENCE_SYNC",
        label="Audience sync (customer lists to ad platforms)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="audience_sync",
        category="Marketing",
        icon="👥",
        auth_type="OAUTH2",
        credential_store='provider_credentials',
        credential_provider='meta_ads',
        frontend_route='/dashboard/marketing/audiences',
        sla_minutes=240,
        depends_on=('META_ADS', 'GOOGLE_ADS', 'LINKEDIN_ADS', 'TIKTOK_ADS'),
        live_capable=True,
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        notes='Hashed customer-list create/add/remove/lookalike through the ad platform adapters; only SHA-256 hashes leave the ERP.',
    ),
    IntegrationCapability(
        provider="CALENDAR_SYNC",
        sync_op="CALENDAR_SYNC",
        label="Calendar sync (Microsoft 365 / Outlook)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="calendar_sync",
        category="Productivity",
        icon="📅",
        auth_type="OAUTH2",
        credential_provider='microsoft',
        credential_store='provider_credentials',
        frontend_route='/dashboard/calendar',
        sla_minutes=60,
        live_capable=True,
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        notes='Default calendar provider (owner decision 2026-12-16): two-way meeting sync through Microsoft Graph; each user connects through the Microsoft Entra app. The Google adapter stays in code but is disabled by default (CALENDAR_SYNC_GOOGLE).',
    ),
    IntegrationCapability(
        provider="ECOSYSTEM",
        label="POVU ecosystem feed and commands",
        status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="povu_ecosystem",
        category="Platform",
        icon="🌐",
        auth_type="API_KEY",
        credential_store='own_table',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        requires_signature_validation=True,
        sla_minutes=60,
        notes='Per-company change feed, snapshots and idempotent commands for ecosystem apps (contract v1); partner access is by ecosystem identity.',
    ),
    IntegrationCapability(
        provider="DATA_SYNC",
        sync_op="DATA_SYNC",
        label="No-code data sync",
        status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="data_sync",
        category="Platform",
        icon="🔄",
        auth_type="API_KEY",
        credential_store='own_table',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        frontend_route='/dashboard/integrations/sync',
        sla_minutes=120,
        notes='CSV/JSON/HTTP IN and OUT syncs with versioned mappings, dry runs, replay and rollback.',
    ),
    IntegrationCapability(
        provider="SSO",
        label="Single sign-on (OpenID Connect and SAML 2.0)",
        status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="sso",
        category="Identity",
        icon="🔐",
        auth_type="OAUTH2",
        credential_store='own_table',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        requires_signature_validation=True,
        sla_minutes=1440,
        notes='Staff SSO with PKCE (OIDC) or signed assertions (SAML). Needs the identity provider issuer / client or metadata and certificate.',
    ),
    IntegrationCapability(
        provider="WAREHOUSE_EXPORT",
        sync_op="WAREHOUSE_EXPORT",
        label="Warehouse export (own MinIO / S3-compatible, PostgreSQL)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="warehouse_export",
        category="Analytics",
        icon="🏢",
        auth_type="API_KEY",
        credential_store='own_table',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        sla_minutes=1440,
        notes='Default targets (owner decision 2026-12-16): S3-compatible store (own MinIO) and PostgreSQL; Snowflake / BigQuery are disabled by default (WAREHOUSE_EXPORT_CLOUD). Incremental dataset export with watermark, deletes and manifest; targets are configured per job.',
    ),
    IntegrationCapability(
        provider="PESAPAL",
        sync_op="PESAPAL",
        label="PesaPal card payments",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="pesapal",
        category="Payment",
        icon="💰",
        auth_type="API_KEY",
        credential_store='own_table',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        requires_signature_validation=True,
        sla_minutes=60,
        notes='Pesapal API 3.0 hosted checkout on customer payment links, IPN and polling; keys are stored encrypted in the card provider config.',
    ),
    IntegrationCapability(
        provider="FLUTTERWAVE",
        label="Flutterwave card payments",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="flutterwave",
        category="Payment",
        icon="🦋",
        auth_type="API_KEY",
        credential_store='own_table',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        requires_signature_validation=True,
        sla_minutes=60,
        notes='Flutterwave v3 hosted checkout behind the same card payment service.',
    ),
    IntegrationCapability(
        provider="TWILIO_SMS",
        label="Twilio SMS",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="twilio_sms",
        category="Communication",
        icon="📨",
        auth_type="API_KEY",
        credential_provider='sms',
        credential_store='provider_credentials',
        live_capable=True,
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        sla_minutes=60,
        notes="Fallback SMS adapter: select it in Provider keys (SMS provider = twilio) when Africa's Talking is not used.",
    ),
    IntegrationCapability(
        provider="AFRICAS_TALKING_SMS",
        label="Africa's Talking SMS",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="africas_talking",
        category="Communication",
        icon="📡",
        auth_type="API_KEY",
        credential_provider='sms',
        credential_store='provider_credentials',
        live_capable=True,
        sandbox_supported=True,
        simulation_supported=True,
        production_execution_allowed=True,
        sla_minutes=60,
        notes="Default SMS provider (owner decision 2026-12-16): transactional SMS and OTP through Africa's Talking.",
    ),
    IntegrationCapability(
        provider="SMTP_EMAIL",
        label="Outgoing e-mail (SMTP)",
        status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="smtp_email",
        category="Communication",
        icon="✉️",
        auth_type="BASIC",
        credential_provider='email',
        credential_store='provider_credentials',
        live_capable=True,
        production_execution_allowed=True,
        sla_minutes=60,
        notes='Invoices, campaigns and notifications through the configured SMTP server.',
    ),
    IntegrationCapability(
        provider="VOICE",
        label="Voice calls (Africa's Talking / Twilio)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="voice_calls",
        category="Communication",
        icon="☎️",
        auth_type="API_KEY",
        credential_provider='voice',
        credential_store='provider_credentials',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        requires_signature_validation=True,
        sla_minutes=60,
        notes='Click-to-call, call logs and recordings for the contact center.',
    ),
    IntegrationCapability(
        provider="ESIGN",
        label="E-signature (DocuSign)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="esign",
        category="Documents",
        icon="✍️",
        auth_type="OAUTH2",
        credential_store='own_table',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        requires_signature_validation=True,
        sla_minutes=240,
        notes='DocuSign JWT grant envelopes with signed callbacks; the ERP internal signature (ESIGN_INTERNAL) is active beside it, the Adobe adapter stays but is disabled by default; credentials are kept encrypted in the e-sign provider config.',
    ),
    IntegrationCapability(
        provider="OBJECT_STORAGE",
        label="S3-compatible object storage (MinIO, AWS S3)",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="object_storage",
        category="Platform",
        icon="🗄️",
        auth_type="API_KEY",
        credential_provider='object_storage',
        credential_store='provider_credentials',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        sla_minutes=120,
        notes='Media and export storage through a SigV4 client.',
    ),
    IntegrationCapability(
        provider="SEARCH_CONSOLE",
        label="Google Search Console",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="google_search_console",
        category="Marketing",
        icon="📈",
        auth_type="OAUTH2",
        credential_provider='google',
        credential_store='provider_credentials',
        live_capable=True,
        sandbox_supported=True,
        production_execution_allowed=True,
        sla_minutes=1440,
        notes='Search analytics, sitemaps and URL inspection.',
    ),
    IntegrationCapability(
        provider="WEB_PUSH",
        label="Web Push (PWA notifications)",
        status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="web_push",
        category="Communication",
        icon="🔔",
        auth_type="NONE",
        credential_store='own_table',
        live_capable=True,
        production_execution_allowed=True,
        sla_minutes=120,
        notes='RFC 8291/8292 push to installed devices; the VAPID key pair is created and stored encrypted by the ERP itself.',
    ),
    IntegrationCapability(
        provider="CBK_FOREX",
        sync_op="CBK_FOREX",
        label="CBK daily forex rates",
        status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="cbk_forex",
        category="Banking",
        icon="💱",
        auth_type="NONE",
        credential_store='none',
        live_capable=True,
        production_execution_allowed=True,
        sla_minutes=1440,
        notes='Daily USD/GBP/EUR to KES read from the Central Bank of Kenya page; nothing to configure.',
    ),
    IntegrationCapability(
        provider="CALENDAR_SYNC_GOOGLE", label="Google Calendar sync", status=IntegrationCapabilityStatus.DISABLED,
        connector_code="google_calendar", category="Productivity", icon="📆", auth_type="OAUTH2",
        credential_provider="google", credential_store="provider_credentials", live_capable=True, depends_on=("CALENDAR_SYNC",),
        notes="Adapter exists but is disabled by default (owner decision: Microsoft 365 is the calendar provider).",
    ),
    IntegrationCapability(
        provider="GMAIL_SYNC", label="Gmail mailbox sync", status=IntegrationCapabilityStatus.DISABLED,
        connector_code="gmail", category="Communication", icon="📬", auth_type="OAUTH2",
        credential_provider="google", credential_store="provider_credentials", live_capable=True,
        notes="Adapter exists but is disabled by default (owner decision: Microsoft 365 is the mail provider).",
    ),
    IntegrationCapability(
        provider="ESIGN_INTERNAL", label="ERP internal e-signature", status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="erp_esign", category="Documents", icon="🖋️", auth_type="NONE", live_capable=True,
        production_execution_allowed=True, sla_minutes=1440,
        notes="The ERP's own signature flow (esignature_service) stays active beside DocuSign; nothing to configure.",
    ),
    IntegrationCapability(
        provider="WAREHOUSE_EXPORT_CLOUD", label="Warehouse export to Snowflake / BigQuery", status=IntegrationCapabilityStatus.DISABLED,
        connector_code="warehouse_cloud", category="Analytics", icon="☁️", auth_type="API_KEY", live_capable=True, depends_on=("WAREHOUSE_EXPORT",),
        notes="Adapters exist but are disabled by default (owner decision 2026-12-16).",
    ),
    IntegrationCapability(
        provider="BANK_API_DIRECT", label="Bank API (direct connections)", status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="bank_api_direct", category="Banking", icon="🏦", auth_type="OAUTH2", credential_provider="bank_api", credential_store="provider_credentials",
        live_capable=True, sandbox_supported=True, production_execution_allowed=True, frontend_route="/dashboard/bank-api",
        sla_minutes=240, notes="Generic OAuth2 REST adapter, one entry per bank entered under Provider keys (client secret stored encrypted; BANK_API_CONFIGS_JSON in the environment stays as fallback); live-capable once configured. Payment initiation is not built: statements and balances only.",
    ),
    IntegrationCapability(
        provider="EDGE_COLLECTOR", label="Factory edge collector", status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="edge_collector", category="IoT", icon="🏭", auth_type="API_KEY", credential_store="own_table",
        live_capable=True, sandbox_supported=True, production_execution_allowed=True, frontend_route="/dashboard/iot", sla_minutes=15,
        depends_on=("IOT",), notes="Modbus (TCP, RTU, RTU over TCP), OPC-UA (read/subscribe), serial scales and barcode readers, ASCII scales over TCP, REST poll and file drop are live-ready; tested against in-process simulators, not yet against a physical device.",
    ),
    # M60 INT-R014: the POVU ecosystem servers are monitored like every other connector (internal: not marketplace items)
    IntegrationCapability(
        provider="BRAND_VAULT", label="POVU Brand Vault", status=IntegrationCapabilityStatus.LIVE_READY, category="Platform", icon="🖼️",
        auth_type="API_KEY", credential_provider="brand_vault", credential_store="provider_credentials", live_capable=True,
        production_execution_allowed=True, requires_signature_validation=True, frontend_route="/dashboard/marketing/brand-vault",
        sla_minutes=60, notes="Approved brand and product images from the owner's Vault server: signed webhooks plus a feed poll, "
                               "checksum-verified downloads, ERP manager approval before use. Waits for the real server address and key.",
    ),
    IntegrationCapability(
        provider="FORMULAB", label="FormuLab (formulas, SDS, stability)", status=IntegrationCapabilityStatus.LIVE_READY, category="Platform",
        icon="🧪", auth_type="API_KEY", credential_store="own_table", production_execution_allowed=True, sla_minutes=1440,
        depends_on=("ECOSYSTEM",), notes="FormuLab reads the change feed and sends contract commands with its own service account "
                                         "(Ecosystem identity); health is its last feed read.",
    ),
    IntegrationCapability(
        provider="PACKLAB", label="PackLab (packaging, BOM proposals)", status=IntegrationCapabilityStatus.LIVE_READY, category="Platform",
        icon="📦", auth_type="API_KEY", credential_store="own_table", production_execution_allowed=True, sla_minutes=1440,
        depends_on=("ECOSYSTEM",), notes="PackLab reads the change feed and sends contract commands with its own service account "
                                         "(Ecosystem identity); health is its last feed read.",
    ),
)

# Catalog entries added after the first registry. Several now have adapters (Stripe, WooCommerce, Jumia, OPC-UA: see their status and
# live_capable); the PLANNED ones have none and are never executable (INT-R028: the old "never executable" note was wrong for those).
_PLANNED_CAPABILITIES: tuple[IntegrationCapability, ...] = (
    IntegrationCapability(
        provider="STRIPE",
        label="Stripe Payments",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="stripe",
        category="Payment",
        icon="💳",
        auth_type="API_KEY",
        notes='Stripe is a card provider beside Pesapal (beta): routing KES to Pesapal and USD to Stripe via /payment-links/card/routing. API keys are saved in Finance > card payments; the webhook signing secret in Provider keys.',
        credential_provider='stripe', credential_store='provider_credentials', live_capable=True, sandbox_supported=True, production_execution_allowed=True, requires_signature_validation=True, sla_minutes=60,
    ),
    IntegrationCapability(
        provider="WOOCOMMERCE",
        label="WooCommerce",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="woocommerce",
        category="E-Commerce",
        icon="🛍️",
        auth_type="API_KEY",
        notes='WooCommerce REST API v3 order import, stock push and signed webhooks, behind the shared e-commerce dispatch (beta: not yet run against a live store).',
        credential_provider='woocommerce', credential_store='provider_credentials', live_capable=True, sandbox_supported=True, production_execution_allowed=True, requires_signature_validation=True, sync_op=None, sla_minutes=60,
    ),
    IntegrationCapability(
        provider="JUMIA_SELLER",
        label="Jumia Seller API",
        status=IntegrationCapabilityStatus.SANDBOX_READY,
        connector_code="jumia_seller",
        category="E-Commerce",
        icon="🏪",
        auth_type="API_KEY",
        notes='Jumia Seller Center API (HMAC-signed): order polling and stock push only. Unverified against a live Jumia account (beta).',
        credential_provider='jumia', credential_store='provider_credentials', live_capable=True, production_execution_allowed=True, sla_minutes=120,
    ),
    IntegrationCapability(
        provider="SENDGRID",
        label="SendGrid Email",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="sendgrid",
        category="Communication",
        icon="📧",
        auth_type="API_KEY",
        notes='Only inbound delivery-event webhooks are verified; sending through the SendGrid API is not built.',
    ),
    IntegrationCapability(
        provider="MAILGUN",
        label="Mailgun",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="mailgun",
        category="Communication",
        icon="📮",
        auth_type="API_KEY",
        notes='Only inbound delivery-event webhooks are verified; sending through the Mailgun API is not built.',
    ),
    IntegrationCapability(
        provider="QUICKBOOKS",
        label="QuickBooks Online",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="quickbooks",
        category="Accounting",
        icon="📊",
        auth_type="OAUTH2",
        notes='Not built.',
    ),
    IntegrationCapability(
        provider="XERO",
        label="Xero",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="xero",
        category="Accounting",
        icon="📈",
        auth_type="OAUTH2",
        notes='Not built.',
    ),
    IntegrationCapability(
        provider="SAGE",
        label="Sage 300",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="sage",
        category="Accounting",
        icon="🗂️",
        auth_type="API_KEY",
        notes='Not built.',
    ),
    IntegrationCapability(
        provider="GOOGLE_MAPS",
        label="Google Maps Platform",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="google_maps",
        category="Logistics",
        icon="🗺️",
        auth_type="API_KEY",
        notes='Not built (only map links are generated).',
    ),
    IntegrationCapability(
        provider="DHL_EXPRESS",
        label="DHL Express API",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="dhl_express",
        category="Logistics",
        icon="📦",
        auth_type="API_KEY",
        notes='Not built.',
    ),
    IntegrationCapability(
        provider="SENDY",
        label="Sendy Logistics (Kenya)",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="sendy",
        category="Logistics",
        icon="🚚",
        auth_type="API_KEY",
        notes='Not built.',
    ),
    IntegrationCapability(
        provider="OPC_UA",
        label="OPC-UA (PLC/SCADA)",
        status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="opc_ua",
        category="IoT",
        icon="⚙️",
        auth_type="BASIC",
        live_capable=True, sandbox_supported=True, production_execution_allowed=True, frontend_route="/dashboard/iot", sla_minutes=15,
        depends_on=("IOT",),
        notes='Read and subscribe through the factory edge collector (EDGE_COLLECTOR, asyncua); tested against an in-process OPC-UA server. Needs a reachable PLC/SCADA endpoint and NodeIds in the device configuration.',
    ),
    IntegrationCapability(
        provider="GOOGLE_ANALYTICS",
        label="Google Analytics 4",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="google_analytics",
        category="Analytics",
        icon="📉",
        auth_type="OAUTH2",
        notes='Not built.',
    ),
    IntegrationCapability(
        provider="KEBS",
        label="KEBS permit register (internal)",
        status=IntegrationCapabilityStatus.LIVE_READY,
        connector_code="kebs",
        category="Regulatory",
        icon="✅",
        auth_type="NONE",
        notes='Permit tracking only, inside the ERP: KEBS offers no external API, so there is nothing to connect.',
    ),
    IntegrationCapability(
        provider="EQUITY_BANK",
        label="Equity Bank API",
        status=IntegrationCapabilityStatus.PLANNED,
        connector_code="equity_bank",
        category="Banking",
        icon="🏦",
        auth_type="API_KEY",
        notes='Not built; use statement file import.',
    ),
)

CAPABILITIES = CAPABILITIES + _ADAPTER_CAPABILITIES + _PLANNED_CAPABILITIES

# Where the central cost report gets a figure for each connector (INT-R018). Every other connector records no cost: the report
# lists the live-capable ones as "not metered" instead of implying they cost nothing.
_COST_METERING = {"AFRICAS_TALKING_SMS": "actual", "TWILIO_SMS": "actual", "AI_PROVIDERS": "estimated", "META_ADS": "actual",
                  "GOOGLE_ADS": "actual", "LINKEDIN_ADS": "actual", "TIKTOK_ADS": "actual"}
CAPABILITIES = tuple(replace(c, cost_metering=_COST_METERING[c.provider]) if c.provider in _COST_METERING else c for c in CAPABILITIES)

# INT-R028: implementation per connector (see the field). Internal: no outside party is involved at all.
_INTERNAL = {"WEBHOOKS", "BARCODE_PRINTING", "BANK_STATEMENT_FILES", "GRAPHQL_API", "ESIGN_INTERNAL", "KEBS"}
CAPABILITIES = tuple(replace(c, implementation="catalog_only" if c.status in (IntegrationCapabilityStatus.PLANNED,
                                                                           IntegrationCapabilityStatus.STUB_ONLY)
                             else "internal" if c.provider in _INTERNAL else "external") for c in CAPABILITIES)

_CAPABILITY_BY_PROVIDER = {capability.provider: capability for capability in CAPABILITIES}


def list_integration_capabilities() -> tuple[IntegrationCapability, ...]:
    return CAPABILITIES


def get_integration_capability(provider: str) -> IntegrationCapability | None:
    return _CAPABILITY_BY_PROVIDER.get(provider.upper())


# A connector that is DISABLED by default can be switched on by an integrations administrator (with a written reason). company id ->
# set of enabled providers; filled from system_configs by app.services.connector_enablement.refresh (startup, refresh loop, after a change).
ENABLED_OVERRIDES: dict = {}


def _company_key():
    from app.core import tenant_context as tc
    return tc.current_company_id.get() or tc._default_cache["id"]


FORCE_ENABLED: set = set()     # test hook only (tests/conftest.py): providers treated as enabled in every company; always empty in production


def is_enabled_override(provider: str) -> bool:
    return provider in FORCE_ENABLED or provider in ENABLED_OVERRIDES.get(_company_key(), ())


def effective_capability_status(capability: IntegrationCapability) -> IntegrationCapabilityStatus:
    if capability.status == IntegrationCapabilityStatus.DISABLED and is_enabled_override(capability.provider):
        return IntegrationCapabilityStatus.SANDBOX_READY      # on, but never LIVE_READY: production stays gated by the flags below
    if capability.provider == "MPESA_DARAJA" and settings.MPESA_CONFIGURED:
        return (
            IntegrationCapabilityStatus.LIVE_READY
            if settings.MPESA_ENV == "production"
            else IntegrationCapabilityStatus.SANDBOX_READY
        )
    if capability.provider == "AI_PROVIDERS" and settings.AI_CONFIGURED:
        return IntegrationCapabilityStatus.LIVE_READY
    return capability.status


def can_execute_in_environment(
    capability: IntegrationCapability,
    *,
    environment: str | None = None,
) -> bool:
    env = (environment or settings.ENVIRONMENT).lower()
    status = effective_capability_status(capability)
    if status in {IntegrationCapabilityStatus.DISABLED, IntegrationCapabilityStatus.PLANNED}:
        return False
    if env == "production" and status in {
        IntegrationCapabilityStatus.SIMULATED_ONLY,
        IntegrationCapabilityStatus.STUB_ONLY,
    }:
        return False
    if env == "production" and not capability.production_execution_allowed:
        return False
    return True


def production_block_reason(capability: IntegrationCapability) -> str | None:
    status = effective_capability_status(capability)
    if can_execute_in_environment(capability, environment="production"):
        return None
    if status == IntegrationCapabilityStatus.DISABLED:
        return "Provider is disabled."
    if status == IntegrationCapabilityStatus.PLANNED:
        return "Provider is planned: no adapter exists yet."
    if status == IntegrationCapabilityStatus.STUB_ONLY:
        return "Provider is stub-only and must not execute in production."
    if status == IntegrationCapabilityStatus.SIMULATED_ONLY:
        return "Provider only returns simulated/demo results and must not execute in production."
    if not capability.production_execution_allowed:
        return "Provider needs production execution hardening before live use."
    return "Provider is not approved for production execution."


def iter_blocked_production_capabilities(
    capabilities: Iterable[IntegrationCapability] = CAPABILITIES,
) -> tuple[IntegrationCapability, ...]:
    return tuple(
        capability
        for capability in capabilities
        if not can_execute_in_environment(capability, environment="production")
    )


def marketplace_status(capability: IntegrationCapability) -> str:
    """Marketplace badge DERIVED from the registry: active = live-ready, beta = sandbox/simulated, coming_soon = stub/planned/disabled."""
    status = effective_capability_status(capability)
    if status == IntegrationCapabilityStatus.LIVE_READY:
        return "active"
    if status in {IntegrationCapabilityStatus.SANDBOX_READY, IntegrationCapabilityStatus.SIMULATED_ONLY}:
        return "beta"
    return "coming_soon"


def marketplace_capabilities() -> tuple[IntegrationCapability, ...]:
    """Capabilities listed in the integration marketplace (those with a connector code)."""
    return tuple(c for c in CAPABILITIES if c.connector_code)


def get_capability_by_connector_code(code: str) -> IntegrationCapability | None:
    code = (code or "").lower()
    return next((c for c in CAPABILITIES if c.connector_code == code), None)
