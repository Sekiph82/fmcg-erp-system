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
