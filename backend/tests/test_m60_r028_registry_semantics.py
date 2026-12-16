"""M60 INT-R028: the registry says what each connector really is. `implementation`: external (talks to an outside provider),
internal (works inside the ERP, no outside account) or catalog_only (listed, nothing built). `live_verified`: accepted against
a live provider account (none yet: live commissioning is the owner's). KEBS is an internal permit register, not an API. No DB."""
from app.core.integration_capabilities import CAPABILITIES, IntegrationCapabilityStatus as St, get_integration_capability


def test_every_connector_says_how_it_is_implemented_and_none_claims_live_acceptance():
    for c in CAPABILITIES:
        assert c.implementation in ("external", "internal", "catalog_only"), c.provider
        assert c.live_verified is False, c.provider
        d = c.to_dict()
        assert d["implementation"] == c.implementation and d["live_verified"] is False
        if c.implementation == "catalog_only":
            assert c.status in (St.PLANNED, St.STUB_ONLY, St.DISABLED) and not c.live_capable, c.provider
    for p in ("STRIPE", "WOOCOMMERCE", "JUMIA_SELLER", "OPC_UA", "MPESA_DARAJA"):
        assert get_integration_capability(p).implementation == "external", p
    assert get_integration_capability("WEBHOOKS").implementation == "internal"
    assert get_integration_capability("EQUITY_BANK").implementation == "catalog_only"


def test_kebs_is_an_internal_permit_register_not_an_api():
    k = get_integration_capability("KEBS")
    assert "API" not in k.label and "internal" in k.label.lower()
    assert k.implementation == "internal" and k.auth_type == "NONE" and not k.live_capable


def test_marketplace_rows_carry_the_semantics():
    from app.schemas.integrations import MarketplaceConnectorRead
    fields = MarketplaceConnectorRead.model_fields
    assert "implementation" in fields and "live_verified" in fields
