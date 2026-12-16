"""M60 INT-078 / G-11: pluggable bank API adapter (generic OAuth2 client credentials REST) against a local simulator. No DB."""
import asyncio
import json
import os
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from app.core import provider_http
from app.services.bank_adapters import BankAdapterError, GenericOAuth2RestAdapter, load_adapter
from tests.provider_sim.bank_oauth_app import CLIENT, create_bank_oauth_app

CFG = {"base_url": "http://bank.test/v1", "token_url": "http://bank.test/oauth/token", "client_id_env": "M60_BANK_ID",
       "client_secret_env": "M60_BANK_SECRET", "balance_field": "data.availableBalance", "transactions_field": "data.items",
       "txn_fields": {"reference": "id", "date": "bookingDate", "description": "narrative", "amount": "amount",
                      "direction": "type", "balance": "runningBalance"},
       "payment_status_path": "/payments/{ref}", "payment_status_field": "data.status"}


@pytest.fixture
def sim(monkeypatch):
    monkeypatch.setenv("M60_BANK_ID", CLIENT[0])
    monkeypatch.setenv("M60_BANK_SECRET", CLIENT[1])
    app = create_bank_oauth_app()
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    yield app
    provider_http.set_test_transport(None)


def run(c):
    return asyncio.run(c)


def test_balance_transactions_and_payment_status(sim):
    a = GenericOAuth2RestAdapter(CFG)
    async def go():
        return (await a.get_balance("0100123"), await a.get_transactions("0100123", date(2026, 12, 1), date(2026, 12, 31)),
                await a.get_payment_status("PAY-1"), await a.get_payment_status("PAY-2"))
    bal, txns, p1, p2 = run(go())
    assert bal == Decimal("107499.5")
    assert [(t.reference, t.is_credit, t.amount, t.balance_after) for t in txns] == [
        ("TX-1", True, Decimal("12000.0"), Decimal("112000.0")), ("TX-2", False, Decimal("4500.5"), Decimal("107499.5"))]
    assert (p1.normalized, p2.normalized) == ("PENDING", "SUCCESS")
    assert sim.state.tokens_issued == 1            # one token reused for all calls


def test_date_window_filters_transactions(sim):
    assert [t.reference for t in run(GenericOAuth2RestAdapter(CFG).get_transactions("x", date(2026, 12, 11), date(2026, 12, 31)))] == ["TX-2"]


def test_wrong_secret_and_outage_raise_adapter_errors(sim, monkeypatch):
    monkeypatch.setenv("M60_BANK_SECRET", "wrong")
    with pytest.raises(BankAdapterError):
        run(GenericOAuth2RestAdapter(CFG).get_balance("x"))
    monkeypatch.setenv("M60_BANK_SECRET", CLIENT[1])
    a = GenericOAuth2RestAdapter(CFG)
    run(a.get_balance("x"))
    sim.state.down = True
    with pytest.raises(BankAdapterError):
        run(a.get_balance("x"))


def test_missing_env_credentials(monkeypatch):
    monkeypatch.delenv("M60_BANK_ID", raising=False)
    with pytest.raises(BankAdapterError):
        run(GenericOAuth2RestAdapter(CFG).get_balance("x"))


def test_load_adapter_from_settings():
    s = SimpleNamespace(BANK_API_CONFIGS_JSON=json.dumps({"BANK-REF-1": CFG}))
    assert isinstance(load_adapter("BANK-REF-1", s), GenericOAuth2RestAdapter)
    with pytest.raises(BankAdapterError):
        load_adapter("UNKNOWN", s)
    with pytest.raises(BankAdapterError):
        load_adapter("A", SimpleNamespace(BANK_API_CONFIGS_JSON=json.dumps({"A": {"base_url": "x"}})))


# ── M60 G1b: client id/secret typed in the ERP (inline in the stored entry), env variables as fallback ───────────────────

def test_inline_client_credentials_work_without_environment_variables(sim, monkeypatch):
    monkeypatch.delenv("M60_BANK_ID")
    monkeypatch.delenv("M60_BANK_SECRET")
    inline = {k: v for k, v in CFG.items() if not k.endswith("_env")} | {"client_id": CLIENT[0], "client_secret": CLIENT[1]}
    assert run(GenericOAuth2RestAdapter(inline).get_balance("0100123")) == Decimal("107499.5")
    with pytest.raises(BankAdapterError):                   # neither inline nor env: refused, not guessed
        run(GenericOAuth2RestAdapter(CFG).get_balance("x"))


def test_inline_wins_over_env_and_load_adapter_accepts_either_form():
    inline = {"base_url": "http://bank.test/v1", "token_url": "http://bank.test/oauth/token", "client_id": "id", "client_secret": "s"}
    assert isinstance(load_adapter("equity", SimpleNamespace(BANK_API_CONFIGS_JSON=json.dumps({"equity": inline}))), GenericOAuth2RestAdapter)
    assert isinstance(load_adapter("kcb", SimpleNamespace(BANK_API_CONFIGS_JSON=json.dumps({"kcb": CFG}))), GenericOAuth2RestAdapter)
    broken = {**inline}
    del broken["client_secret"]
    with pytest.raises(BankAdapterError, match="client id or client secret"):
        load_adapter("equity", SimpleNamespace(BANK_API_CONFIGS_JSON=json.dumps({"equity": broken})))


def test_bank_config_validation_and_entries_never_show_secrets():
    from fastapi import HTTPException
    from app.services import provider_credentials as pc
    good = {"equity": {"base_url": "https://api.bank.example/v1", "token_url": "https://api.bank.example/oauth", "client_id": "i", "client_secret": "SECRET-1"}}
    assert pc.validate_bank_configs(json.dumps(good)) == good
    for bad in ("not json", "[]", "{}", json.dumps({"x": "y"}), json.dumps({"x": {**good["equity"], "token_url": "ftp://b"}}),
                json.dumps({"x": {k: v for k, v in good["equity"].items() if k != "client_secret"}})):
        with pytest.raises(HTTPException) as e:
            pc.validate_bank_configs(bad)
        assert e.value.status_code == 422
    entries = pc.bank_entries(json.dumps(good), json.dumps({"kcb": CFG}))
    assert entries == [{"credentials_ref": "equity", "source": "erp", "base_url": "https://api.bank.example/v1"},
                       {"credentials_ref": "kcb", "source": "env", "base_url": "http://bank.test/v1"}]
    assert "SECRET-1" not in json.dumps(entries)


def test_new_provider_sections_are_registered_and_the_registry_points_at_them():
    from app.core.integration_capabilities import get_integration_capability as g
    from app.services import provider_credentials as pc
    for name, provider in (("ai", "AI_PROVIDERS"), ("object_storage", "OBJECT_STORAGE"), ("bank_api", "BANK_API_DIRECT")):
        assert name in pc.PROVIDERS and name in pc.REQUIRED
        assert g(provider).credential_provider == name and g(provider).credential_store == "provider_credentials"
    secret_fields = {f[0] for f in pc.PROVIDERS["object_storage"]["fields"] if f[3]}
    assert secret_fields == {"secret_key"} and ("bank_api", "configs_json") in pc.MULTILINE


def test_carrier_cost_text_is_parsed_for_the_cost_ledger():
    from decimal import Decimal as D
    from app.services.integration_usage_service import parse_cost
    assert parse_cost("KES 0.8000") == (D("0.8000"), "KES") and parse_cost("USD 0.0075") == (D("0.0075"), "USD")
    assert parse_cost("0.8", "KES") == (D("0.8"), "KES") and parse_cost("0.8 kes") == (D("0.8"), "KES")
    assert parse_cost(None) is None and parse_cost("0") is None and parse_cost("free") is None
