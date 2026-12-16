"""M60.G10b dealer M-Pesa without a database: the multi-merchant Daraja simulator keeps its contract, account numbers and phones are read
loosely, credentials are sealed and never shown, CONNECT may use the new dealer routes, and the callback addresses find their company."""
import asyncio
import base64
import re
import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.core import external_auth as ext
from app.core import public_resolver as pr
from app.services import dealer_mpesa as dm
from tests.provider_sim import daraja_dealer_app as sim

M = {"600111": {"consumer_key": "k1", "consumer_secret": "s1", "passkey": "pk1"}, "600222": {"consumer_key": "k2", "consumer_secret": "s2", "passkey": "pk2"}}
ID = str(uuid.uuid4())


def test_simulator_checks_each_merchants_own_credentials_and_password():
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=sim.make_app(M)), base_url="http://daraja.test") as c:
            def basic(k, s):
                return {"Authorization": "Basic " + base64.b64encode(f"{k}:{s}".encode()).decode()}
            assert (await c.get("/oauth/v1/generate", params={"grant_type": "client_credentials"}, headers=basic("k1", "wrong"))).status_code == 400
            t1 = (await c.get("/oauth/v1/generate", params={"grant_type": "client_credentials"}, headers=basic("k1", "s1"))).json()["access_token"]
            ts = "20261216120000"
            body = {"BusinessShortCode": "600111", "Password": base64.b64encode(f"600111pk1{ts}".encode()).decode(), "Timestamp": ts,
                    "TransactionType": "CustomerPayBillOnline", "Amount": 10, "PartyA": "254712345678", "PartyB": "600111", "PhoneNumber": "254712345678",
                    "CallBackURL": "https://x.example.com/cb", "AccountReference": "ABCD1234", "TransactionDesc": "Order payment"}
            h = {"Authorization": f"Bearer {t1}"}
            ok = await c.post("/mpesa/stkpush/v1/processrequest", headers=h, json=body)
            assert ok.status_code == 200 and ok.json()["ResponseCode"] == "0"
            assert (await c.post("/mpesa/stkpush/v1/processrequest", headers=h, json={**body, "BusinessShortCode": "600222"})).status_code == 400   # another dealer's number
            assert (await c.post("/mpesa/stkpush/v1/processrequest", headers=h, json={**body, "AccountReference": "A" * 13})).status_code == 400    # Daraja: 12 characters
            cb = (await c.get(f"/_control/stk_callback/{ok.json()['CheckoutRequestID']}")).json()["Body"]["stkCallback"]
            assert cb["ResultCode"] == 0 and {i["Name"] for i in cb["CallbackMetadata"]["Item"]} >= {"Amount", "MpesaReceiptNumber", "PhoneNumber"}
    asyncio.run(go())


@pytest.mark.parametrize("raw,want", [("0712345678", "254712345678"), ("+254 712 345 678", "254712345678"), ("712345678", "254712345678"), ("0112345678", "254112345678")])
def test_phones_are_read_loosely(raw, want):
    assert dm.phone254(raw) == want and dm.valid_phone(want)


def test_bad_phones_are_refused():
    assert not any(dm.valid_phone(dm.phone254(p)) for p in ("", "12345", "0212345678", "25471234567"))


def test_account_numbers_are_compared_without_case_dashes_or_spaces():
    assert dm.norm_ref(" dlr-261216-ab12 cd34 ") == "DLR261216AB12CD34" == dm.norm_ref("DLR261216AB12CD34")


def test_credentials_are_sealed_and_the_account_view_never_has_them(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "PUBLIC_API_URL", "http://erp.test")
    c = {"consumer_key": "ck-secret-1", "consumer_secret": "cs-secret-2", "passkey": "pk-secret-3", "callback_token": "tok-secret-4"}
    sealed = dm._seal(c)
    assert not any(v in sealed for v in c.values())
    acct = SimpleNamespace(id=uuid.uuid4(), credentials_enc=sealed, is_active=True, kind="paybill", shortcode="600111", till_number=None, account_rule="order_code",
                           environment="sandbox", c2b_registered_at=None)
    assert dm._creds(acct) == c and dm.ready(acct)
    out = dm.account_out(acct, SimpleNamespace(code="DX-1"))
    flat = repr({k: v for k, v in out.items() if k != "urls"})
    assert not any(v in flat for v in list(c.values())[:3]) and out["credentials"] == {"consumer_key": True, "consumer_secret": True, "passkey": True}
    assert out["urls"]["stk_callback"] == "http://erp.test/api/v1/dealer-self/mpesa/stk-callback/tok-secret-4"
    acct.credentials_enc = dm._seal({"consumer_key": "a"})
    assert not dm.ready(acct)                                   # a half-filled account sends nothing
    acct.credentials_enc = "garbage"
    assert dm._creds(acct) == {} and not dm.ready(acct)         # an undecryptable value is "not set", never an exception


@pytest.mark.parametrize("path", ["mpesa-account", "mpesa-account/register-c2b", "statement", "payments", "payments/review", f"payments/{ID}/status",
                                   f"payments/{ID}/assign", f"payments/{ID}/resolve", f"orders/{ID}/request-payment"])
def test_connect_may_use_dealer_payment_screens(path):
    assert ext.CONNECT_DEALER_PATHS.match(f"/api/v1/dealer-self/{path}")


def test_connect_may_pay_a_dealer_order_but_not_the_callbacks():
    assert ext.CONNECT_PORTAL_PATHS.match(f"/api/v1/portal-self/orders/{ID}/pay-mpesa")
    for p in ("/api/v1/dealer-self/mpesa/stk-callback/abc", "/api/v1/dealer-self/mpesa/c2b/abc/confirmation", f"/api/v1/dealer-self/payments/{ID}/other"):
        assert not ext.CONNECT_DEALER_PATHS.match(p)


def test_callback_addresses_have_a_company_rule():
    docs = dict((p, d) for p, d in pr.describe())
    hits = [d for p, d in docs.items() if re.match(p, "/dealer-self/mpesa/stk-callback/abc") or re.match(p, "/dealer-self/mpesa/c2b/abc/confirmation")]
    assert hits and all("dealer M-Pesa account" in h for h in hits)
    assert any(re.match(p, "/dealer-self/mpesa/company-c2b/confirmation") for p in docs)
    from app.db.tenancy import RESOLVER_KEYS
    assert ("dealer_mpesa_accounts", "callback_token_hash") in RESOLVER_KEYS


def test_payment_status_follows_what_was_paid():
    from app.services.dealer_network import refresh_payment_status
    from decimal import Decimal
    o = SimpleNamespace(total=Decimal("1300"), paid_amount=Decimal("0"), payment_status=None)
    for paid, want in (("0", "UNPAID"), ("1000", "PARTIAL"), ("1300", "PAID"), ("1400", "OVERPAID")):
        o.paid_amount = Decimal(paid)
        refresh_payment_status(o)
        assert o.payment_status == want
