"""M60.G10b dealer M-Pesa through the real app on a disposable PostgreSQL and a local multi-merchant Daraja simulator (tests/provider_sim):
each dealer's own number with encrypted credentials; STK push to the dealer's shortcode (success, timeout, duplicate callback, wrong amount);
C2B by hand (pay code, unknown account -> review queue, replay); the dealer paying the company by Paybill with its dealer code; statement
with receipt numbers; isolation between dealers and between companies. Synthetic POVU data only; nothing leaves the process."""
from __future__ import annotations

import json
import uuid
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlsplit

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

from tests.m60_g10_support import PW, build_world, migrate_head, skip_without_db, staff
from tests.provider_sim import daraja_dealer_app as sim

pytestmark = [skip_without_db, pytest.mark.asyncio(loop_scope="module")]
P, D, N = "/api/v1/portal-self", "/api/v1/dealer-self", "/api/v1/dealer-network"
TOMORROW = (date.today() + timedelta(days=1)).isoformat()
MERCHANTS = {"600111": {"consumer_key": "dx-consumer-key", "consumer_secret": "dx-consumer-secret", "passkey": "dx-passkey-sim"},
             "600222": {"consumer_key": "dy-consumer-key", "consumer_secret": "dy-consumer-secret", "passkey": "dy-passkey-sim"}}
SECRETS = ["dx-consumer-key", "dx-consumer-secret", "dx-passkey-sim", "dy-consumer-secret", "dy-passkey-sim"]
COMPANY_PAYBILL, COMPANY_SECRET = "174379", "sim-company-cb-secret"


def _acct(code, kind="paybill", rule="order_code", **kw):
    m = MERCHANTS[code]
    return {"kind": kind, "shortcode": code, "account_rule": rule, "environment": "sandbox", "consumer_key": m["consumer_key"],
            "consumer_secret": m["consumer_secret"], "passkey": m["passkey"], **kw}


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    yield
    from app.core import provider_http
    provider_http.set_test_transport(None)
    from app.db.session import engine
    await engine.dispose()


@pytest.fixture
def daraja(monkeypatch):
    from app.core import provider_http
    from app.core.config import settings
    app = sim.make_app(MERCHANTS)
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    for k, v in {"PROVIDER_EGRESS": "local", "MPESA_BASE_URL_OVERRIDE": "http://daraja.test", "PUBLIC_API_URL": "http://erp.test",
                 "MPESA_SHORTCODE": COMPANY_PAYBILL, "MPESA_CALLBACK_SECRET": COMPANY_SECRET}.items():
        monkeypatch.setattr(settings, k, v)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://daraja.test")


def _c():
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _login(key, w):
    c = _c()
    r = await c.post(f"{P}/auth/login", json={"email": f"{key}-{w.s}@example.com", "password": PW})
    assert r.status_code == 200, r.text
    return c


def _order(ref, lines):
    return {"client_ref": ref, "requested_delivery_date": TOMORROW, "lines": [{"product_id": str(p), "quantity": str(q)} for p, q in lines]}


async def _world():
    from app.db.session import AsyncSessionLocal
    from app.models.sales import Customer
    migrate_head()
    async with AsyncSessionLocal() as db:
        await db.execute(text("DELETE FROM dealer_mpesa_payments"))     # the simulator's merchant numbers are fixed: every test starts without accounts
        await db.execute(text("DELETE FROM dealer_mpesa_accounts"))
        await db.commit()
        w = await build_world(db)
        for cid, phone in ((w.r1, "0712345678"), (w.r2, "0722345678"), (w.r3, "0733345678")):
            (await db.get(Customer, cid)).phone = phone
        await db.commit()
    return w


async def _staff_setup(w):
    from app.core.deps import get_current_user
    from app.main import app
    st = _c()
    app.dependency_overrides[get_current_user] = lambda: staff()
    try:
        for r, d in ((w.r1, w.dx), (w.r2, w.dx), (w.r3, w.dy)):
            assert (await st.post(f"{N}/assignments", json={"customer_id": str(r), "distributor_id": str(d)})).status_code == 201
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _dealer_ready(w, daraja_client):
    """Both dealers sign in, price and stock, and set up their own M-Pesa number. Returns (dx, dy, r1, r2, r3, urls of dx)."""
    await _staff_setup(w)
    dx, dy, r1, r2, r3 = [await _login(k, w) for k in ("dx", "dy", "r1", "r2", "r3")]
    for c, prods in ((dx, ((w.p1, "130"), (w.p2, "75"))), (dy, ((w.p1, "140"),))):
        for pid, price in prods:
            assert (await c.put(f"{D}/prices/{pid}", json={"price": price})).status_code == 200
            assert (await c.post(f"{D}/stock/adjust", json={"product_id": str(pid), "new_quantity": "100"})).status_code == 200
    a = await dx.put(f"{D}/mpesa-account", json=_acct("600111"))
    assert a.status_code == 200, a.text
    b = await dy.put(f"{D}/mpesa-account", json=_acct("600222", kind="till", till_number="600223"))
    assert b.status_code == 200, b.text
    return dx, dy, r1, r2, r3, a.json()["urls"]


async def _accepted_order(retailer, dealer, ref, products):
    o = await retailer.post(f"{P}/orders", json=_order(ref, products))
    assert o.status_code == 201, o.text
    oid = o.json()["id"]
    assert (await dealer.post(f"{D}/orders/{oid}/accept", json={})).status_code == 200
    return oid


def _path(url):
    return urlsplit(url).path


async def _stk_callback(client, urls, sim_client, checkout, **kw):
    body = (await sim_client.get(f"/_control/stk_callback/{checkout}", params=kw)).json()
    return await client.post(_path(urls["stk_callback"]), json=body)


async def _get(client_dealer, oid):
    return (await client_dealer.get(f"{D}/orders/{oid}")).json()


async def test_account_is_the_dealers_own_encrypted_and_never_returned(daraja):
    from app.db.session import AsyncSessionLocal
    from app.models.dealer_mpesa import DealerMpesaAccount
    w = await _world()
    dx, dy, r1, r2, r3, urls = await _dealer_ready(w, daraja)
    got = await dx.get(f"{D}/mpesa-account")
    blob = json.dumps(got.json())
    assert got.json()["ready"] is True and got.json()["credentials"] == {"consumer_key": True, "consumer_secret": True, "passkey": True}
    assert not any(s in blob for s in SECRETS)                                         # the secrets never leave the server
    assert got.json()["company_paybill"] == {"shortcode": COMPANY_PAYBILL, "account": f"DX-{w.s}"}
    async with AsyncSessionLocal() as db:
        raw = (await db.execute(select(DealerMpesaAccount.credentials_enc).where(DealerMpesaAccount.distributor_id == w.dx))).scalar_one()
        assert raw and not any(s in raw for s in SECRETS)                              # encrypted at rest
    # a blank secret keeps the stored one; a change of type keeps the number
    keep = await dx.put(f"{D}/mpesa-account", json={**_acct("600111"), "consumer_key": None, "consumer_secret": "", "passkey": None, "account_rule": "retailer_code"})
    assert keep.status_code == 200 and keep.json()["ready"] is True and keep.json()["account_rule"] == "retailer_code"
    assert (await dx.put(f"{D}/mpesa-account", json=_acct("600111"))).json()["urls"] == urls   # the callback address does not change by itself
    # one number, one dealer; the company's own Paybill is not a dealer number; a retailer has no such screen
    assert (await dy.put(f"{D}/mpesa-account", json=_acct("600111"))).status_code == 409
    assert (await dy.put(f"{D}/mpesa-account", json={**_acct("600222"), "shortcode": COMPANY_PAYBILL})).status_code == 409
    assert (await r1.get(f"{D}/mpesa-account")).status_code == 403
    assert (await dx.put(f"{D}/mpesa-account", json={**_acct("600111"), "shortcode": "12"})).status_code == 422
    # rotating the token gives new addresses and the old one stops working
    rot = await dx.put(f"{D}/mpesa-account", json={**_acct("600111"), "rotate_token": True})
    assert rot.json()["urls"]["stk_callback"] != urls["stk_callback"]
    assert (await _c().post(_path(urls["stk_callback"]), json={})).status_code == 404
    # registering the C2B addresses with Daraja uses the dealer's own credentials
    reg = await dx.post(f"{D}/mpesa-account/register-c2b")
    assert reg.status_code == 200 and reg.json()["c2b_registered_at"]
    assert (await daraja.get("/_control/c2b_urls/600111")).json()["confirmation"] == rot.json()["urls"]["c2b_confirmation"]


async def test_stk_success_duplicate_callback_and_statement(daraja):
    w = await _world()
    dx, dy, r1, r2, r3, urls = await _dealer_ready(w, daraja)
    oid = await _accepted_order(r1, dx, "stk-ok-00001", [(w.p1, 10)])             # 10 x 130 = 1300
    assert (await _get(dx, oid))["pay_code"] and (await _get(dx, oid))["payment_status"] == "UNPAID"
    # the retailer pays by M-Pesa; the prompt goes to the dealer's shortcode, with the order's pay code as the reference
    pay = await r1.post(f"{P}/orders/{oid}/pay-mpesa", json={})
    assert pay.status_code == 201, pay.text
    assert pay.json()["status"] == "PENDING" and pay.json()["amount"] == 1300 and pay.json()["phone_hint"] == "…678"
    pushes = (await daraja.get("/_control/pushes")).json()
    (cid, p), = pushes.items()
    assert p["shortcode"] == "600111" and p["type"] == "CustomerPayBillOnline" and p["reference"] == (await _get(dx, oid))["pay_code"]
    assert p["callback_url"] == urls["stk_callback"] and p["amount"] == 1300 and p["phone"] == "254712345678"
    again = await r1.post(f"{P}/orders/{oid}/pay-mpesa", json={})
    assert again.status_code == 409                                                       # a prompt is already out
    anon = _c()
    assert (await _stk_callback(anon, urls, daraja, cid, receipt="SPOVU0001")).json()["ResultCode"] == 0
    o = await _get(dx, oid)
    assert o["payment_status"] == "PAID" and o["paid_amount"] == 1300 and o["amount_due"] == 0
    assert [(x["status"], x["match_status"], x["receipt"]) for x in o["payments"]] == [("SUCCESS", "MATCHED", "SPOVU0001")]
    # Safaricom resends the callback, and the C2B copy of the same payment arrives: nothing is booked twice
    await _stk_callback(anon, urls, daraja, cid, receipt="SPOVU0001")
    await anon.post(_path(urls["c2b_confirmation"]), json=sim.c2b_confirmation("600111", "SPOVU0001", 1300, (await _get(dx, oid))["pay_code"]))
    o = await _get(dx, oid)
    assert o["paid_amount"] == 1300 and len(o["payments"]) == 1
    # the retailer sees the receipt, and cannot push again for a paid order
    mine = (await r1.get(f"{P}/orders/{oid}")).json()
    assert mine["payment_status"] == "PAID" and mine["payments"][0]["receipt"] == "SPOVU0001"
    assert (await r1.post(f"{P}/orders/{oid}/pay-mpesa", json={})).status_code == 422
    # the dealer's statement shows the M-Pesa receipt
    st = (await dx.get(f"{D}/statement")).json()
    assert [(x["receipt"], x["amount"], x["match_status"], x["order_no"]) for x in st["received"]] == [("SPOVU0001", 1300, "MATCHED", o["order_no"])]
    assert st["received_total"] == 1300 and st["unapplied_total"] == 0
    assert st["company"]["pay_to"] == {"paybill": COMPANY_PAYBILL, "account": f"DX-{w.s}"}


async def test_stk_timeout_cancel_failure_and_a_new_push_works(daraja):
    from app.db.session import AsyncSessionLocal
    from app.models.dealer_mpesa import DealerMpesaPayment
    from app.services import dealer_mpesa as dm
    w = await _world()
    dx, dy, r1, r2, r3, urls = await _dealer_ready(w, daraja)
    oid = await _accepted_order(r2, dx, "stk-timeout-1", [(w.p2, 4)])            # 4 x 75 = 300
    anon = _c()
    for code, want in (("1037", "TIMEOUT"), ("1032", "CANCELLED"), ("1", "FAILED")):
        req = await dx.post(f"{D}/orders/{oid}/request-payment", json={})
        assert req.status_code == 201, req.text
        cid = list((await daraja.get("/_control/pushes")).json())[-1]
        assert (await _stk_callback(anon, urls, daraja, cid, code=code)).json()["ResultCode"] == 0
        async with AsyncSessionLocal() as db:       # the 2-minute guard only looks at pushes still waiting
            row = (await db.execute(select(DealerMpesaPayment).where(DealerMpesaPayment.checkout_request_id == cid))).scalar_one()
            assert row.status == want and row.receipt_number is None and row.applied_amount == 0
    o = await _get(dx, oid)
    assert o["payment_status"] == "UNPAID" and o["paid_amount"] == 0
    # a push nobody answers is a timeout after 15 minutes
    await dx.post(f"{D}/orders/{oid}/request-payment", json={})
    cid = list((await daraja.get("/_control/pushes")).json())[-1]
    async with AsyncSessionLocal() as db:
        await db.execute(text("UPDATE dealer_mpesa_payments SET created_at = now() - interval '20 minutes' WHERE checkout_request_id = :c"), {"c": cid})
        assert await dm.expire_stale(db) == 1
        await db.commit()
    # ... but the money of a late success is still honoured
    assert (await _stk_callback(anon, urls, daraja, cid, receipt="SPOVU0002")).status_code == 200
    assert (await _get(dx, oid))["payment_status"] == "PAID"
    # the dealer can also ask Daraja when no answer came (query: still processing, then done)
    oid2 = await _accepted_order(r2, dx, "stk-query-001", [(w.p2, 2)])
    pay = (await dx.post(f"{D}/orders/{oid2}/request-payment", json={})).json()
    assert (await dx.post(f"{D}/payments/{pay['id']}/status")).json()["status"] == "PENDING"
    cid2 = list((await daraja.get("/_control/pushes")).json())[-1]
    await daraja.post("/_control/outcome", json={"checkout_id": cid2, "code": "0"})
    done = (await dx.post(f"{D}/payments/{pay['id']}/status")).json()
    assert done["status"] == "SUCCESS" and (await _get(dx, oid2))["payment_status"] == "PAID"
    await _stk_callback(anon, urls, daraja, cid2, receipt="SPOVU0003")                        # the real callback only adds the receipt
    o2 = await _get(dx, oid2)
    assert o2["paid_amount"] == 150 and o2["payments"][0]["receipt"] == "SPOVU0003"


async def test_wrong_amounts_partial_and_over_payment_and_review_queue(daraja):
    w = await _world()
    dx, dy, r1, r2, r3, urls = await _dealer_ready(w, daraja)
    anon = _c()
    oid = await _accepted_order(r1, dx, "amt-partial-01", [(w.p1, 10)])           # 1300
    await dx.post(f"{D}/orders/{oid}/request-payment", json={})
    cid = list((await daraja.get("/_control/pushes")).json())[-1]
    await _stk_callback(anon, urls, daraja, cid, receipt="SPOVU0010", amount="1000")      # less than asked
    o = await _get(dx, oid)
    assert o["payment_status"] == "PARTIAL" and o["paid_amount"] == 1000 and o["amount_due"] == 300
    assert o["payments"][0]["match_status"] == "PARTIAL"
    # the rest by hand with the pay code, but too much: 400 for 300 due
    conf = sim.c2b_confirmation("600111", "SPOVU0011", 400, o["pay_code"].lower())
    assert (await anon.post(_path(urls["c2b_confirmation"]), json=conf)).json()["ResultCode"] == 0
    assert (await anon.post(_path(urls["c2b_confirmation"]), json=conf)).json()["ResultCode"] == 0   # replay: same receipt
    o = await _get(dx, oid)
    assert o["payment_status"] == "OVERPAID" and o["paid_amount"] == 1400
    queue = (await dx.get(f"{D}/payments/review")).json()
    assert [(q["receipt"], q["match_status"]) for q in queue] == [("SPOVU0011", "OVERPAID")]
    assert (await dx.post(f"{D}/payments/{queue[0]['id']}/resolve", json={"note": "refunded 100 to the shop"})).json()["review_status"] == "RESOLVED"
    assert (await dx.get(f"{D}/payments/review")).json() == []
    # an account that matches no order: the Paybill validation refuses it, the confirmation (when validation is off) waits for review
    bad = sim.c2b_confirmation("600111", "SPOVU0012", 500, "NOSUCHCODE")
    assert (await anon.post(_path(urls["c2b_validation"]), json=bad)).json()["ResultCode"] == "C2B00012"
    assert (await anon.post(_path(urls["c2b_validation"]), json=sim.c2b_confirmation("600111", "x", 5, o["pay_code"]))).json()["ResultCode"] == 0
    assert (await anon.post(_path(urls["c2b_confirmation"]), json=bad)).json()["ResultCode"] == 0
    queue = (await dx.get(f"{D}/payments/review")).json()
    assert [(q["receipt"], q["match_status"], q["order_id"]) for q in queue] == [("SPOVU0012", "UNMATCHED", None)]
    # the dealer puts it on another of its orders (not on another dealer's)
    oid2 = await _accepted_order(r2, dx, "amt-assign-001", [(w.p2, 8)])           # 600
    assert (await dx.post(f"{D}/payments/{queue[0]['id']}/assign", json={"order_id": oid2})).status_code == 200
    o2 = await _get(dx, oid2)
    assert o2["payment_status"] == "PARTIAL" and o2["paid_amount"] == 500
    assert (await dx.get(f"{D}/payments/review")).json() == []
    assert (await dx.post(f"{D}/payments/{queue[0]['id']}/resolve", json={"note": "again"})).status_code == 409     # no longer waiting
    # a short delivery lowers the total: what was paid shows as an overpayment of the order
    assert (await dx.post(f"{D}/orders/{oid2}/deliver", json={"delivered": {o2["lines"][0]["id"]: "5"}})).status_code == 200   # 5 x 75 = 375
    assert (await _get(dx, oid2))["payment_status"] == "OVERPAID"


async def test_retailer_code_rule_and_till_without_account(daraja):
    w = await _world()
    dx, dy, r1, r2, r3, urls = await _dealer_ready(w, daraja)
    anon = _c()
    rc = await dx.put(f"{D}/mpesa-account", json=_acct("600111", rule="retailer_code"))
    assert rc.status_code == 200
    o1 = await _accepted_order(r1, dx, "rc-order-0001", [(w.p1, 2)])                # 260
    o2 = await _accepted_order(r1, dx, "rc-order-0002", [(w.p2, 4)])                # 300
    code = f"R1-{w.s}"
    # one payment for the shop pays its oldest order first, then the next
    res = await anon.post(_path(urls["c2b_confirmation"]), json=sim.c2b_confirmation("600111", "SPOVU0020", 400, code))
    assert res.status_code == 200
    a, b = await _get(dx, o1), await _get(dx, o2)
    assert (a["payment_status"], a["paid_amount"], b["payment_status"], b["paid_amount"]) == ("PAID", 260, "PARTIAL", 140)
    # the dealer with a till: no account number, so the payer's phone picks the retailer (dealer Y, retailer R3)
    oy = await _accepted_order(r3, dy, "till-order-001", [(w.p1, 3)])                # 3 x 140 = 420
    ty = (await dy.get(f"{D}/mpesa-account")).json()["urls"]
    res = await anon.post(_path(ty["c2b_confirmation"]), json=sim.c2b_confirmation("600222", "SPOVU0021", 420, "", msisdn="254733345678"))
    assert res.status_code == 200 and (await _get(dy, oy))["payment_status"] == "PAID"
    # a till payment from a phone nobody knows waits for review
    await anon.post(_path(ty["c2b_confirmation"]), json=sim.c2b_confirmation("600222", "SPOVU0022", 50, "", msisdn="254799999999"))
    assert [q["receipt"] for q in (await dy.get(f"{D}/payments/review")).json()] == ["SPOVU0022"]
    # money paid to some other number than this dealer's is never booked
    await anon.post(_path(ty["c2b_confirmation"]), json=sim.c2b_confirmation("999999", "SPOVU0023", 50, "x"))
    assert {q["receipt"] for q in (await dy.get(f"{D}/payments/review")).json()} == {"SPOVU0022", "SPOVU0023"}


async def test_dealer_pays_the_company_by_paybill_with_its_dealer_code(daraja):
    from app.db.session import AsyncSessionLocal
    from app.models.field_ops import CashCollection
    from app.models.sales import Invoice, InvoiceStatus, PaymentMethod, SalesOrder
    w = await _world()
    dx, dy, r1, r2, r3, urls = await _dealer_ready(w, daraja)
    anon = _c()
    async with AsyncSessionLocal() as db:
        so = SalesOrder(order_no=f"SO-POVU-{uuid.uuid4().hex[:8]}", customer_id=w.cx, order_date=date.today(), requested_delivery_date=date.today(),
                        payment_method=PaymentMethod.CREDIT, currency="KES")
        db.add(so)
        await db.flush()
        invs = [Invoice(invoice_no=f"INV-POVU-{uuid.uuid4().hex[:8]}", so_id=so.id, customer_id=w.cx, invoice_date=date.today(), due_date=date.today() + timedelta(days=n),
                        status=InvoiceStatus.ISSUED, currency="KES", subtotal=Decimal(t), total_amount=Decimal(t), paid_amount=Decimal("0")) for n, t in ((10, 3000), (20, 2000))]
        db.add_all(invs)
        await db.commit()
        nos = [i.invoice_no for i in invs]
    url = "/api/v1/dealer-self/mpesa/company-c2b/confirmation"
    assert (await anon.post(url, json=sim.c2b_confirmation(COMPANY_PAYBILL, "SPOVU0030", 3500, f"dx-{w.s}"))).status_code == 403    # no callback secret
    ok = await anon.post(url, params={"token": COMPANY_SECRET}, json=sim.c2b_confirmation(COMPANY_PAYBILL, "SPOVU0030", 3500, f"dx-{w.s}"))
    assert ok.json()["ResultCode"] == 0
    await anon.post(url, params={"token": COMPANY_SECRET}, json=sim.c2b_confirmation(COMPANY_PAYBILL, "SPOVU0030", 3500, f"dx-{w.s}"))   # replay
    async with AsyncSessionLocal() as db:
        cols = (await db.execute(select(CashCollection).where(CashCollection.customer_id == w.cx).order_by(CashCollection.amount.desc()))).scalars().all()
        assert [(c.amount, c.status, c.method, c.mpesa_code) for c in cols] == [(Decimal("3000.00"), "PENDING", "MPESA", "SPOVU0030"), (Decimal("500.00"), "PENDING", "MPESA", None)]
        assert [c.invoice_id for c in cols] == [(await db.execute(select(Invoice.id).where(Invoice.invoice_no == n))).scalar_one() for n in nos]
    st = (await dx.get(f"{D}/statement")).json()
    assert [(p["receipt"], p["applied"], p["match_status"]) for p in st["company"]["payments"]] == [("SPOVU0030", 3500, "MATCHED")]
    assert st["company"]["paid_total"] == 3500 and st["company"]["outstanding"] == 5000 and st["company"]["on_account"] == 0
    assert sorted(i["awaiting_finance"] for i in st["company"]["invoices"]) == [500, 3000]
    # more than the open invoices: the excess waits in review as credit on account
    await anon.post(url, params={"token": COMPANY_SECRET}, json=sim.c2b_confirmation(COMPANY_PAYBILL, "SPOVU0031", 2000, f"DX-{w.s}"))
    st = (await dx.get(f"{D}/statement")).json()
    assert st["company"]["on_account"] == 500
    # an unknown dealer code is nobody's money yet: staff see it and book it for the right dealer
    await anon.post(url, params={"token": COMPANY_SECRET}, json=sim.c2b_confirmation(COMPANY_PAYBILL, "SPOVU0032", 700, "NO-SUCH-DEALER"))
    assert (await dy.get(f"{D}/payments/review")).json() == []                                   # a dealer never sees it
    from app.core.deps import get_current_user
    from app.main import app
    sc = _c()
    app.dependency_overrides[get_current_user] = lambda: staff()
    try:
        q = [x for x in (await sc.get(f"{N}/mpesa/review")).json() if x["receipt"] == "SPOVU0032"]
        assert q and q[0]["match_status"] == "UNMATCHED" and q[0]["dealer"] is None
        assert (await sc.post(f"{N}/mpesa/review/{q[0]['id']}/assign-dealer", json={"distributor_id": str(w.dy)})).status_code == 200   # dy has no customer record yet
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    # dealer Y has a customer record but no open invoice: the money stays on account for finance
    assert [(p["receipt"], p["match_status"]) for p in (await dy.get(f"{D}/statement")).json()["company"]["payments"]] == [("SPOVU0032", "OVERPAID")]


async def test_isolation_between_dealers_and_between_companies(daraja):
    from app.core.tenant_context import current_company_id
    from app.db.session import AsyncSessionLocal
    from app.models.dealer_mpesa import DealerMpesaPayment
    w = await _world()
    dx, dy, r1, r2, r3, urls = await _dealer_ready(w, daraja)
    anon = _c()
    oid = await _accepted_order(r1, dx, "iso-order-0001", [(w.p1, 1)])               # 130
    await dx.post(f"{D}/orders/{oid}/request-payment", json={})
    cid = list((await daraja.get("/_control/pushes")).json())[-1]
    # dealer Y cannot request, see, or settle anything of dealer X
    assert (await dy.post(f"{D}/orders/{oid}/request-payment", json={})).status_code == 404
    assert (await dy.get(f"{D}/payments")).json() == [] and (await dy.get(f"{D}/statement")).json()["received"] == []
    # X's checkout answered through Y's callback address is ignored (and so is a Y receipt for X's order account)
    ty = (await dy.get(f"{D}/mpesa-account")).json()["urls"]
    await _stk_callback(anon, ty, daraja, cid, receipt="SPOVU0040")
    assert (await _get(dx, oid))["payment_status"] == "UNPAID"
    await anon.post(_path(ty["c2b_confirmation"]), json=sim.c2b_confirmation("600222", "SPOVU0041", 130, (await _get(dx, oid))["pay_code"]))
    assert (await _get(dx, oid))["payment_status"] == "UNPAID"                                # not Y's order: Y's review queue only
    assert [q["receipt"] for q in (await dy.get(f"{D}/payments/review")).json()] == ["SPOVU0041"]
    # a retailer of another dealer cannot pay X's order
    assert (await r3.post(f"{P}/orders/{oid}/pay-mpesa", json={})).status_code == 404
    # a second company: its rows are invisible, the token still finds the right company, an invented token finds nothing
    async with AsyncSessionLocal() as db:
        cb = (await db.execute(text("INSERT INTO companies (id, name, short_code, is_active, is_default, country, base_currency, created_at, updated_at) "
                                    "VALUES (gen_random_uuid(), 'POVU Other', :c, true, false, 'Kenya', 'KES', now(), now()) RETURNING id"), {"c": f"ISO{w.s}"[:20]})).scalar_one()
        await db.commit()
    try:
        from app.core import public_resolver as pr
        token = _path((await dx.get(f"{D}/mpesa-account")).json()["urls"]["stk_callback"]).rsplit("/", 1)[1]
        async with AsyncSessionLocal() as db:
            a = (await db.execute(text("SELECT company_id FROM dealer_mpesa_accounts WHERE distributor_id = :d"), {"d": w.dx})).scalar_one()
            assert a != cb and (await db.execute(select(func.count()).select_from(DealerMpesaPayment).where(text("company_id = :c")), {"c": cb})).scalar_one() == 0
            assert await pr._unique(db, "dealer_mpesa_accounts", "callback_token_hash", pr.sha256(token)) == a    # the address finds its own company only
            assert await pr._unique(db, "dealer_mpesa_accounts", "callback_token_hash", pr.sha256(token + "x")) is None
        o = await anon.post(_path(urls["stk_callback"]) + "x", json={})
        assert o.status_code == 404                                                           # an invented token with two companies: no company, nothing
        cid2 = list((await daraja.get("/_control/pushes")).json())[-1]
        assert (await _stk_callback(anon, (await dx.get(f"{D}/mpesa-account")).json()["urls"], daraja, cid2, receipt="SPOVU0042")).status_code == 200
        assert (await _get(dx, oid))["payment_status"] == "PAID"                            # the real token resolves company A
    finally:
        current_company_id.set(None)
        async with AsyncSessionLocal() as db:
            await db.execute(text("DELETE FROM companies WHERE id = :c"), {"c": cb})
            await db.commit()
