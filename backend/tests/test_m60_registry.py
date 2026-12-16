"""M60 INT-041/G-03/G-05/G-16/G-17/YENİ-2/INT-084: the capability registry is the single source of truth (no database)."""
import pytest
from fastapi import HTTPException

from app.core.integration_capabilities import (
    CAPABILITIES, IntegrationCapabilityStatus as St, can_execute_in_environment, get_capability_by_connector_code,
    get_integration_capability, marketplace_capabilities, marketplace_status)
from app.services.integration_service import enforce_production_allowed

REAL_ADAPTERS = {"META_ADS", "GOOGLE_ADS", "LINKEDIN_ADS", "TIKTOK_ADS", "SOCIAL_PUBLISHING", "AUDIENCE_SYNC", "CALENDAR_SYNC",
                 "ECOSYSTEM", "DATA_SYNC", "SSO", "WAREHOUSE_EXPORT", "PESAPAL", "TWILIO_SMS", "AFRICAS_TALKING_SMS", "ESIGN"}


def test_registry_has_every_real_adapter_and_unique_codes():
    providers = {c.provider for c in CAPABILITIES}
    assert REAL_ADAPTERS <= providers
    assert len(providers) == len(CAPABILITIES)
    codes = [c.connector_code for c in CAPABILITIES if c.connector_code]
    assert len(codes) == len(set(codes))


@pytest.mark.connector_gate
def test_marketplace_status_is_derived_from_registry():
    assert marketplace_status(get_integration_capability("PESAPAL")) == "beta"          # was a hand-written coming_soon
    assert marketplace_status(get_integration_capability("WEBHOOKS")) == "active"
    assert marketplace_status(get_integration_capability("CBK_FOREX")) == "active"
    for c in marketplace_capabilities():
        want = {St.LIVE_READY: "active", St.SANDBOX_READY: "beta", St.SIMULATED_ONLY: "beta"}.get(c.status, "coming_soon")
        assert marketplace_status(c) == want, c.provider


def test_catalog_entries_without_code_are_coming_soon_and_never_executable():
    for code in ("quickbooks", "xero", "sage", "dhl_express"):
        cap = get_capability_by_connector_code(code)
        assert cap.status == St.PLANNED and marketplace_status(cap) == "coming_soon"
        assert not can_execute_in_environment(cap, environment="development")
        assert not can_execute_in_environment(cap, environment="production")


def test_webhooks_flag_not_stale_and_production_flag_enforced():
    wh = get_integration_capability("WEBHOOKS")
    assert wh.production_execution_allowed and can_execute_in_environment(wh, environment="production")
    enforce_production_allowed("webhooks", "production")                      # allowed
    enforce_production_allowed("kra_etims", "sandbox")                        # sandbox is fine
    with pytest.raises(HTTPException) as e:
        enforce_production_allowed("kra_etims", "production")                 # eTIMS stays blocked in production
    assert e.value.status_code == 400
    enforce_production_allowed("mpesa_daraja", "production")                  # M-Pesa unchanged
    assert not can_execute_in_environment(get_integration_capability("BANK_API"), environment="production")


def test_africas_talking_is_the_default_sms_provider():
    from app.core.config import Settings
    assert Settings.model_fields["SMS_PROVIDER"].default == "africastalking"
    assert "Default SMS provider" in get_integration_capability("AFRICAS_TALKING_SMS").notes
    assert "Fallback" in get_integration_capability("TWILIO_SMS").notes


@pytest.mark.connector_gate
def test_owner_defaults_microsoft_docusign_internal_esign_minio_cloud_disabled():
    g = get_integration_capability
    assert g("CALENDAR_SYNC").credential_provider == "microsoft" and g("CALENDAR_SYNC_GOOGLE").status == St.DISABLED
    assert g("GMAIL_SYNC").status == St.DISABLED and g("EMAIL_SYNC").status == St.LIVE_READY
    assert g("ESIGN").status != St.DISABLED and g("ESIGN_INTERNAL").status == St.LIVE_READY
    assert g("WAREHOUSE_EXPORT_CLOUD").status == St.DISABLED and g("WAREHOUSE_EXPORT").status != St.DISABLED
    assert g("STRIPE").status == St.SANDBOX_READY and "KES to Pesapal" in g("STRIPE").notes and g("PESAPAL").status != St.DISABLED
    for disabled in ("CALENDAR_SYNC_GOOGLE", "GMAIL_SYNC", "WAREHOUSE_EXPORT_CLOUD"):
        assert not can_execute_in_environment(g(disabled), environment="development")


def test_credential_providers_exist_and_no_env_only_connector_left():
    from app.services.provider_credentials import PROVIDERS, REQUIRED
    for c in CAPABILITIES:
        if c.credential_provider:
            assert c.credential_provider in PROVIDERS, c.provider
            assert c.credential_store == "provider_credentials", c.provider
        if c.live_capable:
            assert c.credential_store in {"provider_credentials", "own_table", "none"} or c.provider == "BANK_API_DIRECT", c.provider
    for name, req in REQUIRED.items():
        assert {f[0] for f in PROVIDERS[name]["fields"]} >= set(req), name
    assert set(PROVIDERS) == set(REQUIRED)


def test_connector_config_secrets_are_split_off_and_unknown_secrets_refused():
    from app.services.integration_service import split_connector_config
    plain, creds = split_connector_config("mpesa_daraja", {"consumer_key": "ck-1", "MPESA_PASSKEY": "pk-1", "shortcode": "174379",
                                                           "note": "POVU Nairobi", "consumer_secret": "***"})
    assert creds == {"consumer_key": "ck-1", "passkey": "pk-1", "shortcode": "174379"} and plain == {"note": "POVU Nairobi"}
    with pytest.raises(HTTPException) as e:
        split_connector_config("webhooks", {"api_key": "zzz"})
    assert e.value.status_code == 400 and "zzz" not in str(e.value.detail)
    with pytest.raises(HTTPException):
        split_connector_config("mpesa_daraja", {"extra": {"nested": {"password": "x"}}})


# ── M60 INT-052/055: shared retry policy and circuit breaker maths (no database) ─────────────────────────────────

def test_retry_delay_exponential_jitter_and_retry_after():
    from app.services.integration_resilience import RetryPolicy, retry_delay, parse_retry_after
    p = RetryPolicy(base=1.0, cap=10.0, jitter=False)
    assert [retry_delay(n, p) for n in (1, 2, 3, 4, 5)] == [1.0, 2.0, 4.0, 8.0, 10.0]
    j = RetryPolicy(base=1.0, cap=10.0)
    assert retry_delay(3, j, rng=lambda: 0.5) == 2.0 and retry_delay(3, j, rng=lambda: 0.0) == 0.0
    assert retry_delay(1, p, retry_after=7) == 7 and retry_delay(1, p, retry_after=99999) == 300.0   # Retry-After wins, bounded
    assert parse_retry_after("30") == 30.0 and parse_retry_after("nonsense") is None and parse_retry_after(None) is None


async def test_call_with_retry_retries_only_safe_errors():
    import httpx
    from app.services.integration_resilience import RetryPolicy, TransientError, call_with_retry
    slept = []

    async def sleep(s):
        slept.append(s)
    n = {"c": 0}

    async def flaky():
        n["c"] += 1
        if n["c"] < 3:
            raise TransientError("HTTP 503", retry_after=2 if n["c"] == 1 else None)
        return "ok"
    assert await call_with_retry(flaky, RetryPolicy(attempts=3, base=1.0, jitter=False), sleep=sleep) == "ok"
    assert slept == [2, 2.0]                                         # Retry-After first, then exponential
    n["c"] = 0

    async def timeout_unknown():                                      # outcome unknown: never retried
        n["c"] += 1
        raise httpx.ReadTimeout("slow")
    with pytest.raises(httpx.ReadTimeout):
        await call_with_retry(timeout_unknown, RetryPolicy(attempts=3), sleep=sleep)
    assert n["c"] == 1

    async def connect_down():
        raise httpx.ConnectError("down")
    with pytest.raises(httpx.ConnectError):
        await call_with_retry(connect_down, RetryPolicy(attempts=2, base=0.0), sleep=sleep)


def test_circuit_cooldown_doubles_and_sla_rule():
    from datetime import datetime, timedelta, timezone
    from app.services.integration_resilience import cooldown_seconds, sla_missed
    assert [cooldown_seconds(n) for n in (1, 2, 3, 7)] == [60, 120, 240, 3600]
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    assert sla_missed(now - timedelta(minutes=61), 60, now) and not sla_missed(now - timedelta(minutes=59), 60, now)
    assert not sla_missed(None, 60, now)                              # never ran: unknown, not a missed SLA


def test_commerce_and_regulatory_entries_follow_the_code():
    g = get_integration_capability
    assert g("ECOMMERCE_SYNC").status == St.SANDBOX_READY and "no connector" not in g("ECOMMERCE_SYNC").notes
    for p, prov in (("WOOCOMMERCE", "woocommerce"), ("JUMIA_SELLER", "jumia"), ("STRIPE", "stripe")):
        assert g(p).status == St.SANDBOX_READY and marketplace_status(g(p)) == "beta" and g(p).credential_provider == prov
    assert "polling only" in g("JUMIA_SELLER").notes.lower() or "polling" in g("JUMIA_SELLER").notes.lower()
    assert "oscu" in g("ETIMS").notes and not g("ETIMS").production_execution_allowed      # unverified against KRA: not production-approved
    assert g("BANK_API").status == St.SIMULATED_ONLY and g("BANK_API_DIRECT").live_capable and "not built" in g("BANK_API_DIRECT").notes
    assert g("EDGE_COLLECTOR").status == St.LIVE_READY and "simulators" in g("EDGE_COLLECTOR").notes
    assert g("KEBS").credential_store == "none" and "no external API" in g("KEBS").notes


def test_r014_ecosystem_servers_are_registered_internal_connectors():
    """INT-R014: the Brand Vault, FormuLab and PackLab are in the registry (monitored on the console), not marketplace items."""
    g = get_integration_capability
    vault, fl, pl = g("BRAND_VAULT"), g("FORMULAB"), g("PACKLAB")
    assert vault.credential_provider == "brand_vault" and vault.live_capable and vault.requires_signature_validation
    assert fl.depends_on == ("ECOSYSTEM",) and pl.depends_on == ("ECOSYSTEM",) and not fl.live_capable and not pl.live_capable
    assert not {vault.connector_code, fl.connector_code, pl.connector_code} - {""}
    assert {"BRAND_VAULT", "FORMULAB", "PACKLAB"}.isdisjoint({c.provider for c in marketplace_capabilities()})
