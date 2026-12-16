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


def test_marketplace_status_is_derived_from_registry():
    assert marketplace_status(get_integration_capability("PESAPAL")) == "beta"          # was a hand-written coming_soon
    assert marketplace_status(get_integration_capability("WEBHOOKS")) == "active"
    assert marketplace_status(get_integration_capability("CBK_FOREX")) == "active"
    for c in marketplace_capabilities():
        want = {St.LIVE_READY: "active", St.SANDBOX_READY: "beta", St.SIMULATED_ONLY: "beta"}.get(c.status, "coming_soon")
        assert marketplace_status(c) == want, c.provider


def test_catalog_entries_without_code_are_coming_soon_and_never_executable():
    for code in ("woocommerce", "jumia_seller", "stripe", "quickbooks"):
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


def test_owner_defaults_microsoft_docusign_internal_esign_minio_cloud_disabled():
    g = get_integration_capability
    assert g("CALENDAR_SYNC").credential_provider == "microsoft" and g("CALENDAR_SYNC_GOOGLE").status == St.DISABLED
    assert g("GMAIL_SYNC").status == St.DISABLED and g("EMAIL_SYNC").status == St.LIVE_READY
    assert g("ESIGN").status != St.DISABLED and g("ESIGN_INTERNAL").status == St.LIVE_READY
    assert g("WAREHOUSE_EXPORT_CLOUD").status == St.DISABLED and g("WAREHOUSE_EXPORT").status != St.DISABLED
    assert "Pesapal AND Stripe" in g("STRIPE").notes and g("PESAPAL").status != St.DISABLED
    for disabled in ("CALENDAR_SYNC_GOOGLE", "GMAIL_SYNC", "WAREHOUSE_EXPORT_CLOUD"):
        assert not can_execute_in_environment(g(disabled), environment="development")


def test_credential_providers_exist_and_no_env_only_connector_left():
    from app.services.provider_credentials import PROVIDERS, REQUIRED
    for c in CAPABILITIES:
        if c.credential_provider:
            assert c.credential_provider in PROVIDERS, c.provider
            assert c.credential_store == "provider_credentials", c.provider
        if c.live_capable:
            assert c.credential_store in {"provider_credentials", "own_table", "none"}, c.provider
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
