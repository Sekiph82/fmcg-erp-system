"""M60 Stripe (Checkout Session -> PaymentIntent, signed webhook, refunds) behind the card payment abstraction, plus Pesapal/Stripe routing.
Adapter, signature and routing logic need no DB; settlement / webhook / refund / routing-in-DB need M60_DB=1 (disposable PostgreSQL, same
world builder as test_m48_s01_t010_card_payments). Local simulator only, no real money, synthetic POVU data."""
from __future__ import annotations

import asyncio
import json
import os
import time
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from tests.provider_sim.stripe_app import BASE, SIM_PK, SIM_SK, SIM_WHSEC, create_stripe_app, sign

DB = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the task-owned disposable PostgreSQL (M60_DB=1)")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M60_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@pytest.fixture
def sim(monkeypatch):
    from app.core import provider_http
    from app.core.config import settings
    from app.services import card_payment_service as cards
    app = create_stripe_app()
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    monkeypatch.setattr(settings, "PUBLIC_API_URL", "http://erp.test")
    monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", SIM_WHSEC)
    monkeypatch.setattr(cards, "_live_flag", lambda: True)
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    yield app
    provider_http.set_test_transport(None)


def _ctl(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE)


async def _pay(app, session, outcome="paid", **kw):
    async with _ctl(app) as c:
        return (await c.post("/_sim/pay", json={"session": session, "outcome": outcome, **kw})).json()


# ── signature + money (no DB) ────────────────────────────────────────────────

def test_stripe_signature_window_tamper_and_unset_secret():
    from app.services.stripe_adapter import minor, verify_signature
    body = b'{"type": "checkout.session.completed"}'
    now = int(time.time())
    good = sign(body, SIM_WHSEC, now)
    assert verify_signature(body, good, SIM_WHSEC)
    assert not verify_signature(body + b" ", good, SIM_WHSEC) and not verify_signature(body, good, "whsec_other")
    assert not verify_signature(body, sign(body, SIM_WHSEC, now - 301), SIM_WHSEC)              # outside the 5 minute window
    assert not verify_signature(body, sign(body, SIM_WHSEC, now + 301), SIM_WHSEC)
    assert not verify_signature(body, good, "") and not verify_signature(body, None, SIM_WHSEC) and not verify_signature(body, "garbage", SIM_WHSEC)
    rotated = good + ",v1=" + "0" * 64                                                            # several v1 during secret rotation: any may match
    assert verify_signature(body, rotated, SIM_WHSEC)
    assert minor(Decimal("1250.50")) == 125050 and minor(Decimal("40")) == 4000


@pytest.mark.asyncio
async def test_adapter_checkout_idempotency_pay_refund_and_failures(sim):
    from app.services import card_payment_service as cards
    from app.services.stripe_adapter import Stripe
    st = Stripe(BASE, SIM_PK, SIM_SK)
    kw = dict(reference="POVU-INV-1-AB", amount=Decimal("1250.50"), currency="KES", description="POVU invoice INV-1",
              callback_url="http://erp.test/api/v1/public/card-ipn/return", email="duka@example.com", phone=None, name="Mama Duka")
    o = await st.create_order(**kw)
    assert o["tracking_id"].startswith("cs_test_") and o["redirect_url"].startswith("https://checkout.stripe.com/")
    assert (await st.create_order(**kw))["tracking_id"] == o["tracking_id"]                      # same Idempotency-Key -> same session
    s = await st.status(o["tracking_id"])
    assert (s["state"], s["amount"], s["currency"], s["merchant_reference"]) == ("PENDING", Decimal("1250.50"), "KES", "POVU-INV-1-AB")
    pay = await _pay(sim, o["tracking_id"])
    s = await st.status(o["tracking_id"])
    assert s["state"] == "COMPLETED" and s["confirmation_code"] == pay["payment_intent"] and s["method"] == "card"
    ok, msg = await st.refund(confirmation_code=s["confirmation_code"], amount=Decimal("1250.50"), username="fin", remarks="Damaged POVU AllClean 1 L")
    assert ok and msg.startswith("succeeded")
    assert (await st.status(o["tracking_id"]))["state"] == "REVERSED"                          # full refund shows as REVERSED
    ok, msg = await st.refund(confirmation_code=s["confirmation_code"], amount=Decimal("1"), username="fin", remarks="again")
    assert not ok and "unrefunded" in msg                                                       # over-refund is a refusal, not an error
    o2 = await st.create_order(**{**kw, "reference": "POVU-INV-2-CD", "currency": "USD", "amount": Decimal("40")})
    await _pay(sim, o2["tracking_id"], "expired")
    assert (await st.status(o2["tracking_id"]))["state"] == "FAILED"
    with pytest.raises(cards.CardError, match="secret key"):
        await Stripe(BASE, SIM_PK, "sk_test_wrong").status(o["tracking_id"])
    with pytest.raises(cards.CardError):
        await st.status("cs_test_nope")


@pytest.mark.asyncio
async def test_webhook_rejects_bad_signature_and_ignores_other_events(sim):
    from fastapi import FastAPI
    from app.api.v1.endpoints import card_payments_public
    app = FastAPI()
    app.include_router(card_payments_public.router, prefix="/api/v1/public/card-ipn")
    body = json.dumps({"type": "payment_intent.created", "data": {"object": {"id": "pi_1"}}}).encode()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp.test") as c:
        url = "/api/v1/public/card-ipn/stripe"
        assert (await c.post(url, content=body)).status_code == 401
        assert (await c.post(url, content=body, headers={"Stripe-Signature": sign(body, "whsec_forged")})).status_code == 401
        r = await c.post(url, content=body, headers={"Stripe-Signature": sign(body)})
        assert r.status_code == 200 and r.json()["status"] == "ignored"


# ── routing (no DB: the routing and provider modes are stubbed) ──────────────

@pytest.mark.asyncio
async def test_routing_default_kes_pesapal_usd_stripe_with_overrides_and_fallback(monkeypatch):
    from app.services import card_payment_service as cards
    routing = {"by_currency": {"KES": "PESAPAL", "USD": "STRIPE"}, "default": None, "by_link": {}}
    modes = {"PESAPAL": "SIMULATED", "FLUTTERWAVE": "NOT_CONFIGURED", "STRIPE": "SIMULATED"}

    async def fake_config(db, lock=False, provider="PESAPAL"):
        return provider

    async def fake_routing(db):
        return routing

    monkeypatch.setattr(cards, "config", fake_config)
    monkeypatch.setattr(cards, "get_routing", fake_routing)
    monkeypatch.setattr(cards, "mode", lambda cfg: modes[cfg])
    ap = cards.active_provider
    assert await ap(None, None, "KES") == "PESAPAL" and await ap(None, None, "USD") == "STRIPE"
    assert await ap(None, None, "EUR") == "PESAPAL"                       # no rule: the first set-up provider
    assert await ap(None, "STRIPE", "KES") == "STRIPE"                    # explicit payer / staff choice wins
    routing["by_link"] = {"link-1": "STRIPE"}
    assert await ap(None, None, "KES", "link-1") == "STRIPE" and await ap(None, None, "KES", "link-2") == "PESAPAL"
    modes["STRIPE"] = "BLOCKED"                                           # the routed provider is not usable: fall back, never fail
    assert await ap(None, None, "USD") == "PESAPAL"
    modes.update(STRIPE="NOT_CONFIGURED", PESAPAL="NOT_CONFIGURED")
    assert await ap(None, None, "USD") == "PESAPAL"                       # nothing usable: start_checkout reports the reasons
    routing.update(by_currency={}, default="STRIPE", by_link={})
    modes.update(STRIPE="LIVE", PESAPAL="LIVE")
    assert await ap(None, None, "KES") == "STRIPE"                        # company default when no currency rule


# ── DB: settlement once, webhook, refund, routing in the database ────────────

async def _enable(db, w, env="LIVE"):
    from app.models.m48_payments import CardProviderConfig
    from app.services import card_payment_service as cards
    await db.execute(CardProviderConfig.__table__.delete())
    cfg = await cards.save_stripe_config(db, SimpleNamespace(id=w.fin1, email="fin1@example.com", full_name="POVU Finance Officer"),
                                         env, SIM_PK, SIM_SK, base_url=BASE)
    if env == "LIVE":
        cfg.live_requested_by_id, cfg.live_approved_by_id, cfg.live_active = w.fin1, w.fin2, True
    await db.commit()


async def _checkout(w):
    from app.db.session import AsyncSessionLocal
    from app.models.payments_hub import PaymentLink
    from app.services import card_payment_service as cards
    async with AsyncSessionLocal() as db:
        link = await cards._lock(db, PaymentLink, w.link)
        p = await cards.start_checkout(db, link, None, None, None, provider_name="STRIPE")
        await db.commit()
        return p.id, p.order_tracking_id


async def _refresh(pid, **kw):
    from sqlalchemy import update
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardPayment
    from app.services import card_payment_service as cards
    async with AsyncSessionLocal() as db:
        await db.execute(update(CardPayment).where(CardPayment.id == pid).values(last_checked_at=None))
        await db.commit()
    async with AsyncSessionLocal() as db:
        p = await cards.refresh(db, pid, **kw)
        await db.commit()
        return p.status, p.settlement


@DB
@pytest.mark.asyncio
async def test_stripe_settles_once_kes_and_usd_and_wrong_currency_is_parked(sim):
    from app.db.session import AsyncSessionLocal
    from tests.test_m48_s01_t010_card_payments import _collections, _world
    wk, wu, wx = await _world(total="5000.00", currency="KES"), await _world(total="40.00", credit_limit="100", currency="USD"), await _world(total="40.00", credit_limit="100", currency="USD")
    async with AsyncSessionLocal() as db:
        await _enable(db, wk)
    out = {}
    for tag, w in (("KES", wk), ("USD", wu), ("wrong", wx)):
        pid, sid = await _checkout(w)
        assert await _refresh(pid) == ("PENDING", "NONE")
        await _pay(sim, sid, "paid", **({"amount": 4000 + 1} if tag == "wrong" else {}))
        await asyncio.gather(*[_refresh(pid, force=True) for _ in range(3)])                       # replays settle once
        out[tag] = (w, await _refresh(pid))
    assert out["KES"][1] == ("COMPLETED", "COLLECTION") and out["USD"][1] == ("COMPLETED", "COLLECTION")
    (kc,), (uc,) = await _collections(wk.inv), await _collections(wu.inv)
    assert (kc.currency, kc.amount) == ("KES", Decimal("5000.00")) and (uc.currency, uc.amount) == ("USD", Decimal("40.00"))
    assert out["wrong"][1] == ("COMPLETED", "NEEDS_REVIEW") and await _collections(wx.inv) == []


@DB
@pytest.mark.asyncio
async def test_signed_webhook_settles_and_replay_is_harmless(sim):
    from fastapi import FastAPI
    from app.api.v1.endpoints import card_payments_public
    from app.db.session import AsyncSessionLocal
    from tests.test_m48_s01_t010_card_payments import _collections, _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
    pid, sid = await _checkout(w)
    await _pay(sim, sid, "paid")
    app = FastAPI()
    app.include_router(card_payments_public.router, prefix="/api/v1/public/card-ipn")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp.test") as c, _ctl(sim) as s:
        hook = (await s.get(f"/_sim/event/{sid}")).json()
        url = "/api/v1/public/card-ipn/stripe"
        assert (await c.post(url, content=hook["body"], headers={"Stripe-Signature": "t=1,v1=00"})).status_code == 401
        assert (await c.post(url, content=hook["body"], headers={"Stripe-Signature": hook["headers"]["Stripe-Signature"]})).status_code == 200
        await _refresh(pid)
        assert (await c.post(url, content=hook["body"], headers=hook["headers"])).status_code == 200
        other = json.dumps({"type": "checkout.session.completed", "data": {"object": {"id": "cs_test_not_ours"}}})
        r = await c.post(url, content=other, headers={"Stripe-Signature": sign(other.encode())})
        assert r.status_code == 200 and r.json()["status"] == "ignored"
    assert len(await _collections(w.inv)) == 1


@DB
@pytest.mark.asyncio
async def test_refund_two_people_reverses_once(sim):
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardPayment
    from app.services import card_payment_service as cards
    from tests.test_m48_s01_t010_card_payments import _as, _collections, _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
    pid, sid = await _checkout(w)
    await _pay(sim, sid, "paid")
    assert await _refresh(pid) == ("COMPLETED", "COLLECTION")
    async with AsyncSessionLocal() as db:
        r = await cards.request_refund(db, await _as(db, w.fin1), pid, Decimal("5000.00"), "Damaged POVU AllClean 1 L")
        await db.commit()
        rid = r.id
    async with AsyncSessionLocal() as db:
        with pytest.raises(cards.CardError):
            await cards.decide_refund(db, await _as(db, w.fin1), rid, True)
    async with AsyncSessionLocal() as db:
        r = await cards.decide_refund(db, await _as(db, w.fin2), rid, True)
        await db.commit()
        assert r.status == "COMPLETED"
    async with AsyncSessionLocal() as db:
        assert ((p := await db.get(CardPayment, pid)).status, p.settlement) == ("REVERSED", "REFUNDED")
    assert sim.state.sim["refunds"] == [500000]
    cols = await _collections(w.inv)
    assert len(cols) == 1 and cols[0].status == "CANCELLED"


@DB
@pytest.mark.asyncio
async def test_pesapal_and_stripe_both_active_route_by_currency_and_link(sim):
    from fastapi import HTTPException
    from app.api.v1.endpoints import payment_links as pl
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardProviderConfig
    from app.services import card_payment_service as cards
    from tests.test_m48_s01_t010_card_payments import _world
    w = await _world(total="5000.00", currency="KES")
    fin1 = SimpleNamespace(id=w.fin1, email="fin1@example.com", full_name="POVU Finance Officer")
    async with AsyncSessionLocal() as db:
        await db.execute(CardProviderConfig.__table__.delete())
        await db.commit()
        v = await pl.save_stripe_config(pl.StripeConfigIn(environment="SANDBOX", publishable_key=SIM_PK, secret_key=SIM_SK, base_url=BASE), db, fin1)
        assert v["provider"] == "STRIPE" and v["mode"] == "SIMULATED"
        with pytest.raises(HTTPException) as e:                                   # sk_live_ key on a SANDBOX setup, and a foreign host
            await pl.save_stripe_config(pl.StripeConfigIn(environment="SANDBOX", publishable_key=SIM_PK, secret_key="sk_live_0123456789", base_url=BASE), db, fin1)
        assert e.value.status_code == 422
        with pytest.raises(HTTPException) as e:
            await pl.save_stripe_config(pl.StripeConfigIn(environment="LIVE", publishable_key=SIM_PK, secret_key="sk_live_0123456789", base_url="https://evil.example.com"), db, fin1)
        assert e.value.status_code == 422
        pes = CardProviderConfig(provider="PESAPAL", environment="SANDBOX", base_url="http://pesapal-sim.test/pesapalv3", consumer_key="k",
                                 consumer_secret_stored="x", ipn_id="ipn-1")
        db.add(pes)
        await db.commit()
        assert await cards.active_provider(db, None, "KES") == "PESAPAL"          # default: local customers -> Pesapal
        assert await cards.active_provider(db, None, "USD") == "STRIPE"           # international cards -> Stripe
        out = await pl.save_card_routing(pl.RoutingIn(by_currency={"KES": "STRIPE", "USD": "PESAPAL"}, default=None, by_link={str(w.link): "PESAPAL"}), db, fin1)
        assert out["by_currency"] == {"KES": "STRIPE", "USD": "PESAPAL"}
        assert await cards.active_provider(db, None, "KES") == "STRIPE" and await cards.active_provider(db, None, "USD") == "PESAPAL"
        assert await cards.active_provider(db, None, "KES", w.link) == "PESAPAL"  # the link's own routing beats the currency rule
        assert (await pl.card_routing(db))["by_link"] == {str(w.link): "PESAPAL"}
        with pytest.raises(HTTPException) as e:
            await pl.save_card_routing(pl.RoutingIn(by_currency={"KE": "STRIPE"}), db, fin1)
        assert e.value.status_code == 422
        # the public page shows the routed provider and lists both
        view = await pl.pls.public_view(db, await pl.pls.resolve(db, w.token))
        assert view["providers"]["card_provider"] == "PESAPAL" and set(view["providers"]["card_providers"]) == {"PESAPAL", "STRIPE"}


@DB
@pytest.mark.asyncio
async def test_currency_without_a_routing_rule_is_refused_until_configured(sim):
    from app.db.session import AsyncSessionLocal
    from app.models.payments_hub import PaymentLink
    from app.services import card_payment_service as cards
    from tests.test_m48_s01_t010_card_payments import _world
    w = await _world(total="5000.00", currency="KES")
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
        fin1 = SimpleNamespace(id=w.fin1, email="fin1@example.com", full_name="POVU Finance Officer")
        await cards.save_routing(db, fin1, {"USD": "STRIPE"}, None, {})            # KES has no rule and there is no default
        await db.commit()
    async with AsyncSessionLocal() as db:
        link = await cards._lock(db, PaymentLink, w.link)
        with pytest.raises(cards.CardError) as e:
            await cards.start_checkout(db, link, None, None, None, provider_name="STRIPE")
        assert e.value.status == 422 and "KES" in str(e.value)
        await db.rollback()
    async with AsyncSessionLocal() as db:
        fin1 = SimpleNamespace(id=w.fin1, email="fin1@example.com", full_name="POVU Finance Officer")
        await cards.save_routing(db, fin1, {"KES": "STRIPE"}, None, {})
        await db.commit()
    pid, _sid = await _checkout(w)                                                  # configured: the checkout starts
    assert pid


# ── INT-R019: refunds and payment jobs on a multi-company server ─────────────

async def _second_company():
    import uuid
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        cid = (await db.execute(text(
            "INSERT INTO companies (id, name, short_code, is_active, is_default, country, base_currency, created_at, updated_at) "
            "VALUES (gen_random_uuid(), 'POVU R019 co', :c, true, false, 'Kenya', 'KES', now(), now()) RETURNING id"),
            {"c": f"R19{uuid.uuid4().hex[:6]}"})).scalar_one()
        await db.commit()
    return cid


async def _drop_company(cid):
    from sqlalchemy import text
    from app.core.tenant_context import current_company_id
    from app.db.session import AsyncSessionLocal
    current_company_id.set(None)
    async with AsyncSessionLocal() as db:
        await db.execute(text("DELETE FROM companies WHERE id = :c"), {"c": cid})
        await db.commit()


def _refund_event(pi, refunded_minor, full):
    body = json.dumps({"id": "evt_r019", "object": "event", "type": "charge.refunded",
                       "data": {"object": {"id": "ch_r019", "object": "charge", "payment_intent": pi, "refunded": full,
                                           "amount_refunded": refunded_minor}}})
    return body, {"Stripe-Signature": sign(body.encode())}


@DB
@pytest.mark.asyncio
async def test_r019_dashboard_refunds_find_their_company_partial_refunds_reverse_their_amount_and_unknown_events_retry(sim):
    """A charge.refunded event names the PaymentIntent only. With two companies it used to resolve to no company and was
    acknowledged as unknown (200), so a refund made in the Stripe dashboard never reached the ERP; a partial refund (refunded=false)
    was never seen at all. Now the PaymentIntent finds the company, a partial refund reverses exactly its amount, and an event no
    company owns answers 503 so Stripe retries it."""
    from app.db.session import AsyncSessionLocal
    from app.main import app as erp
    from app.models.m48_payments import CardPayment
    from tests.test_m48_s01_t010_card_payments import _collections, _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
    pid, sid = await _checkout(w)
    pi = (await _pay(sim, sid, "paid"))["payment_intent"]
    assert await _refresh(pid) == ("COMPLETED", "COLLECTION")
    other = await _second_company()
    try:
        async with _ctl(sim) as s:                       # refunded in the Stripe dashboard, not through the ERP: 1200.00 of 5000.00
            r = await s.post("/v1/refunds", data={"payment_intent": pi, "amount": "120000"}, headers={"Authorization": f"Bearer {SIM_SK}"})
            assert r.status_code == 200
        url = "/api/v1/public/card-ipn/stripe"
        from starlette.requests import Request
        from app.core import public_resolver as pr
        body, headers = _refund_event(pi, 120000, False)

        async def receive():
            return {"type": "http.request", "body": body.encode(), "more_body": False}
        async with AsyncSessionLocal() as db:
            own = (await db.execute(__import__("sqlalchemy").text("SELECT app_default_company_id()"))).scalar_one()
            assert await pr._stripe(Request({"type": "http", "method": "POST", "path": url, "headers": [], "query_string": b""},
                                            receive), None, db) == own          # the PaymentIntent names the payment's company
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=erp), base_url="http://erp.test") as c:
            r = await c.post(url, content=body, headers=headers)
            assert r.status_code == 200 and r.json()["status"] == "success", r.text
            async with AsyncSessionLocal() as db:
                p = await db.get(CardPayment, pid)
                assert p.status == "REVERSED" and p.settlement == "COLLECTION" and "1200.00 of 5000.00" in p.status_description
            (col,) = await _collections(w.inv)
            assert (col.status, col.amount) == ("PENDING", Decimal("3800.00"))   # the collection shrinks by the refund only

            body, headers = _refund_event("pi_not_ours_r019", 100, False)       # no company owns it: Stripe must retry
            r = await c.post(url, content=body, headers=headers)
            assert r.status_code == 503 and r.json()["status"] == "retry"
    finally:
        await _drop_company(other)


@DB
@pytest.mark.asyncio
async def test_r019_pesapal_post_ipn_resolves_by_its_body_and_payment_jobs_run_for_every_company(sim, monkeypatch):
    from starlette.requests import Request
    from app.core import public_resolver as pr
    from app.core.config import settings
    from app.core.tenant_context import current_company_id
    from app.db.session import AsyncSessionLocal
    from app.services import card_payment_service, etims_retry_queue, hub_tick, payment_link_service
    from tests.test_m48_s01_t010_card_payments import _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
        own = (await db.execute(__import__("sqlalchemy").text("SELECT app_default_company_id()"))).scalar_one()
    _pid, sid = await _checkout(w)
    other = await _second_company()
    try:
        def req(method, query, body):
            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}
            return Request({"type": "http", "method": method, "path": "/api/v1/public/card-ipn/pesapal", "headers": [],
                            "query_string": query.encode()}, receive)
        async with AsyncSessionLocal() as db:
            got = await pr._pesapal(req("POST", "", json.dumps({"OrderTrackingId": sid, "OrderNotificationType": "IPNCHANGE"}).encode()), None, db)
            assert got == own                                                     # the POST IPN body names the order
            assert await pr._pesapal(req("GET", f"OrderTrackingId={sid}", b""), None, db) == own
            assert await pr._pesapal(req("POST", "", b'{"OrderTrackingId": "not-ours-r019"}'), None, db) is None

        seen = {"poll": set(), "expire": set(), "etims": set()}

        async def poll(db, *a, **k):
            seen["poll"].add(current_company_id.get())
            return 0

        async def expire(db, *a, **k):
            seen["expire"].add(current_company_id.get())
            return 0

        async def queue(db, connector, *a, **k):
            seen["etims"].add(current_company_id.get())
            return {}
        monkeypatch.setattr(card_payment_service, "poll_open", poll)
        monkeypatch.setattr(payment_link_service, "expire_stale", expire)
        monkeypatch.setattr(etims_retry_queue, "run_retry_queue", queue)
        monkeypatch.setattr(settings, "ETIMS_PROVIDER", "oscu")
        async with AsyncSessionLocal() as db:
            await hub_tick._payment_attempts(db)
            await hub_tick._etims_retry(db)
        for job, companies in seen.items():
            assert {own, other} <= companies, job                              # every company, not only the default one
    finally:
        await _drop_company(other)


@DB
@pytest.mark.asyncio
async def test_a03_a_second_dashboard_refund_after_a_partial_one_reverses_the_rest(sim):
    """Own audit A03: after a partial Stripe refund the payment is REVERSED, and a later refund of the rest was ignored (the status
    was already REVERSED), so the collection stayed at the partly reversed amount although all the money went back. Each refund
    event now reverses what the provider reports beyond what was already reversed."""
    from app.db.session import AsyncSessionLocal
    from app.main import app as erp
    from app.models.m48_payments import CardPayment
    from tests.test_m48_s01_t010_card_payments import _collections, _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
    pid, sid = await _checkout(w)
    pi = (await _pay(sim, sid, "paid"))["payment_intent"]
    assert await _refresh(pid) == ("COMPLETED", "COLLECTION")
    url = "/api/v1/public/card-ipn/stripe"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=erp), base_url="http://erp.test") as c:
        for minor, total, full in (("120000", 120000, False), ("380000", 500000, True)):    # 1200.00, then the other 3800.00
            async with _ctl(sim) as s:
                r = await s.post("/v1/refunds", data={"payment_intent": pi, "amount": minor}, headers={"Authorization": f"Bearer {SIM_SK}"})
                assert r.status_code == 200, r.text
            body, headers = _refund_event(pi, total, full)
            r = await c.post(url, content=body, headers=headers)
            assert r.status_code == 200, r.text
            (col,) = await _collections(w.inv)
            if not full:
                assert (col.status, col.amount) == ("PENDING", Decimal("3800.00"))
    assert col.status == "CANCELLED", (col.status, col.amount)
    async with AsyncSessionLocal() as db:
        p = await db.get(CardPayment, pid)
        assert p.status == "REVERSED" and p.settlement == "REFUNDED" and Decimal(p.reversed_amount) == Decimal("5000.00")


@DB
@pytest.mark.asyncio
async def test_a10_two_workers_never_resend_the_same_etims_invoice():
    """Own audit A10: the eTIMS retry queue read RETRY_PENDING submissions without claiming them. With background jobs in more than one
    process (web and worker), both resent the same invoice to KRA, and the later answer (e.g. a duplicate refusal) overwrote an
    ACCEPTED status. Each submission is now claimed (FOR UPDATE SKIP LOCKED) and committed on its own."""
    from datetime import datetime, timedelta, timezone
    from app.db.session import AsyncSessionLocal
    from app.models.tax_regulatory import ETimsStatus, ETimsSubmission
    from app.services.etims_connector import ETimsConnectorResponse
    from app.services.etims_retry_queue import run_retry_queue
    from tests.test_m48_s01_t010_card_payments import _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        sub = ETimsSubmission(invoice_id=w.inv, status=ETimsStatus.RETRY_PENDING, attempt_count=1, retry_count=1,
                              request_payload={"invcNo": f"POVU-A10-{w.s}"},
                              last_attempt_at=datetime.now(timezone.utc) - timedelta(hours=2))
        db.add(sub)
        await db.commit()
        sid = sub.id
    calls = []

    class Kra:
        async def submit_invoice(self, payload):
            calls.append(payload["invcNo"])
            await asyncio.sleep(0.5)                            # KRA takes its time; the other worker runs meanwhile
            return ETimsConnectorResponse(success=True, status="ACCEPTED", provider_name="sim", environment="sandbox",
                                          control_unit_invoice_no=f"SIM-A10-{len(calls)}")

    async def worker():
        async with AsyncSessionLocal() as db:
            return await run_retry_queue(db, Kra())
    await asyncio.gather(worker(), worker())
    assert calls == [f"POVU-A10-{w.s}"], calls
    async with AsyncSessionLocal() as db:
        s = await db.get(ETimsSubmission, sid)
        assert s.status == ETimsStatus.ACCEPTED and s.control_unit_invoice_no == "SIM-A10-1" and s.attempt_count == 2


# ── INT-N007 / INT-N008 (third integrator audit): refund ledger, idempotency, lock order ─────────────────────────────────

async def _confirmed_stripe_payment(sim):
    """A Stripe card payment whose collection finance has confirmed (booked: AR 0, card clearing 5000)."""
    from app.api.v1.endpoints import collections as collections_api
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardPayment
    from tests.test_m48_s01_t010_card_payments import _as, _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
    pid, sid = await _checkout(w)
    pi = (await _pay(sim, sid, "paid"))["payment_intent"]
    assert await _refresh(pid) == ("COMPLETED", "COLLECTION")
    async with AsyncSessionLocal() as db:
        col = (await db.get(CardPayment, pid)).collection_id
        assert (await collections_api.confirm(col, db, await _as(db, w.fin2)))["status"] == "CONFIRMED"
    return w, pid, pi


async def _dashboard_refund(sim, pi, minor):
    async with _ctl(sim) as s:
        r = await s.post("/v1/refunds", data={"payment_intent": pi, "amount": str(minor)}, headers={"Authorization": f"Bearer {SIM_SK}"})
        assert r.status_code == 200, r.text


async def _request(w, pid, amount):
    from app.db.session import AsyncSessionLocal
    from app.services import card_payment_service as cards
    from tests.test_m48_s01_t010_card_payments import _as
    async with AsyncSessionLocal() as db:
        r = await cards.request_refund(db, await _as(db, w.fin1), pid, Decimal(amount), "Damaged POVU AllClean 1 L")
        await db.commit()
        return r.id


async def _approve(w, rid):
    """fin2 approves; commits on success, rolls back on any error and returns it (the API's get_db does the same)."""
    from app.db.session import AsyncSessionLocal
    from app.services import card_payment_service as cards
    from tests.test_m48_s01_t010_card_payments import _as
    async with AsyncSessionLocal() as db:
        try:
            r = await cards.decide_refund(db, await _as(db, w.fin2), rid, True)
            await db.commit()
            return r.status
        except Exception as e:                                    # noqa: BLE001 - the test inspects what was raised
            await db.rollback()
            return e


@DB
@pytest.mark.asyncio
async def test_n007_each_partial_refund_of_a_booked_payment_gets_its_own_journal(sim):
    """INT-N007: every reversal of one payment used the posting key sales:CUSTOMER_CARD_REFUND:<payment id>, so the second partial
    refund found the first refund's journal and booked nothing while the invoice's paid amount still dropped: the ledger and the
    invoice disagreed by the second refund. Each reversal now has its own key (a replay still finds its own entry)."""
    from sqlalchemy import func, select
    from app.db.session import AsyncSessionLocal
    from app.main import app as erp
    from app.models.finance import JournalEntry
    from app.models.m48_payments import CardPayment
    from app.models.sales import Invoice
    from tests.test_m48_s01_t010_card_payments import _balance
    w, pid, pi = await _confirmed_stripe_payment(sim)
    url = "/api/v1/public/card-ipn/stripe"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=erp), base_url="http://erp.test") as c:
        for minor, total in ((120000, 120000), (130000, 250000)):            # 1200.00, then 1300.00 more, in the Stripe dashboard
            await _dashboard_refund(sim, pi, minor)
            body, headers = _refund_event(pi, total, False)
            for _ in range(2):                                                 # each event delivered twice: books once
                r = await c.post(url, content=body, headers=headers)
                assert r.status_code == 200, r.text
                await _refresh(pid)
    async with AsyncSessionLocal() as db:
        n = (await db.execute(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.source_event == "CUSTOMER_CARD_REFUND", JournalEntry.source_ref == pi))).scalar_one()
        assert n == 2, n
        assert await _balance(db, w.ar) == Decimal("2500") and await _balance(db, w.bank) == Decimal("2500")
        assert (await db.get(Invoice, w.inv)).paid_amount == Decimal("2500")
        assert Decimal((await db.get(CardPayment, pid)).reversed_amount) == Decimal("2500")


@DB
@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["ledger_refused", "crash_after_provider"])
async def test_n008_an_approval_retried_after_the_provider_refunded_never_refunds_twice(sim, failure):
    """INT-N008: the refund POST had no idempotency key. When Stripe had refunded but the ERP did not commit (the refund journal was
    refused, e.g. a closed period, or the process died), the refund stayed REQUESTED and a second approval refunded the money again.
    Now the request has a stable key, and a ledger refusal keeps the refund SUBMITTED so the status check books it later."""
    from fastapi import HTTPException
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardRefund
    from app.models.sales import Invoice
    from app.services import sales_service
    from app.services.stripe_adapter import Stripe
    from tests.test_m48_s01_t010_card_payments import _balance
    w, pid, _pi = await _confirmed_stripe_payment(sim)
    rid = await _request(w, pid, "1000.00")
    with pytest.MonkeyPatch.context() as mp:
        if failure == "ledger_refused":
            async def refused(*a, **k):
                raise HTTPException(422, "Accounting period is closed (synthetic).")
            mp.setattr(sales_service, "_post_sales_journal", refused)
        else:
            real = Stripe.refund

            async def dies(self, **kw):
                await real(self, **kw)
                raise RuntimeError("process killed after the provider refunded (synthetic)")
            mp.setattr(Stripe, "refund", dies)
        first = await _approve(w, rid)
    second = await _approve(w, rid)                    # the other approver, or the same one again, retries
    assert sim.state.sim["refunds"] == [100000], (first, second, sim.state.sim["refunds"])
    await _refresh(pid, force=True)                    # the status check books what the provider did
    async with AsyncSessionLocal() as db:
        assert (await db.get(CardRefund, rid)).status == "COMPLETED"
        assert await _balance(db, w.ar) == Decimal("1000") and (await db.get(Invoice, w.inv)).paid_amount == Decimal("4000")


@DB
@pytest.mark.asyncio
async def test_n008_an_unknown_refund_of_ours_is_not_completed_by_a_smaller_dashboard_refund(sim):
    """INT-N008: our 1000.00 refund ended UNKNOWN (no answer) and never happened; a 300.00 refund made in the Stripe dashboard then
    reversed the payment. The ERP booked our 1000.00 and marked our refund COMPLETED. It now books what Stripe reports (300.00)
    and keeps our refund open until the provider's total covers it."""
    from app.db.session import AsyncSessionLocal
    from app.main import app as erp
    from app.models.m48_payments import CardPayment, CardRefund
    from app.services import card_payment_service as cards
    from app.services.stripe_adapter import Stripe
    w, pid, pi = await _confirmed_stripe_payment(sim)
    rid = await _request(w, pid, "1000.00")

    async def lost(self, **kw):
        raise cards.ProviderUnknown("Stripe did not answer (synthetic timeout).")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Stripe, "refund", lost)
        assert await _approve(w, rid) == "UNKNOWN"
    await _dashboard_refund(sim, pi, 30000)
    body, headers = _refund_event(pi, 30000, False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=erp), base_url="http://erp.test") as c:
        assert (await c.post("/api/v1/public/card-ipn/stripe", content=body, headers=headers)).status_code == 200
    async with AsyncSessionLocal() as db:
        assert Decimal((await db.get(CardPayment, pid)).reversed_amount) == Decimal("300.00")
        assert (await db.get(CardRefund, rid)).status == "UNKNOWN"


@DB
@pytest.mark.asyncio
async def test_n008_approval_and_status_check_lock_in_one_order_and_a_reversed_payment_is_not_refunded_again(sim, monkeypatch):
    """INT-N008: decide_refund locked the refund then the payment; the status check locks the payment then the refund. An approval
    running while a dashboard reversal was being applied deadlocked (PostgreSQL killed one side). Both now lock the payment first;
    the approval then sees the payment was reversed meanwhile and refuses instead of refunding it at the provider again."""
    from sqlalchemy.exc import DBAPIError
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardRefund
    from app.services import card_payment_service as cards
    from app.services.stripe_adapter import Stripe
    w, pid, pi = await _confirmed_stripe_payment(sim)
    rid = await _request(w, pid, "1000.00")
    await _dashboard_refund(sim, pi, 30000)                       # the ERP learns of it in the status check below
    inside, go = asyncio.Event(), asyncio.Event()
    real = Stripe.status

    async def slow(self, tracking_id):
        inside.set()
        await go.wait()
        return await real(self, tracking_id)
    monkeypatch.setattr(Stripe, "status", slow)

    async def check():
        async with AsyncSessionLocal() as db:
            p = await cards.refresh(db, pid, force=True)          # holds the payment row while it asks Stripe
            await db.commit()
            return p.status

    b = asyncio.create_task(check())
    await inside.wait()
    a = asyncio.create_task(_approve(w, rid))
    await asyncio.sleep(0.5)                                      # the approval is waiting for its lock now
    go.set()
    got_b, got_a = await asyncio.gather(b, a, return_exceptions=True)
    assert not isinstance(got_a, DBAPIError) and not isinstance(got_b, DBAPIError), (got_a, got_b)
    assert got_b == "REVERSED"
    assert isinstance(got_a, cards.CardError) and got_a.status == 409, got_a
    assert sim.state.sim["refunds"] == [30000]
    async with AsyncSessionLocal() as db:
        assert (await db.get(CardRefund, rid)).status == "REQUESTED"


@DB
@pytest.mark.asyncio
async def test_n008_a_rejected_refund_does_not_block_the_payment_for_good(sim):
    """Found while verifying INT-N008: one refund row per payment (unique), so a REJECTED or FAILED refund blocked every later refund
    of that payment. The row is now reused for a new request; the audit log keeps the earlier decision."""
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardRefund
    from app.services import card_payment_service as cards
    from tests.test_m48_s01_t010_card_payments import _as
    w, pid, _pi = await _confirmed_stripe_payment(sim)
    rid = await _request(w, pid, "1000.00")
    async with AsyncSessionLocal() as db:
        assert (await cards.decide_refund(db, await _as(db, w.fin2), rid, False)).status == "REJECTED"
        await db.commit()
    again = await _request(w, pid, "500.00")
    assert again == rid
    assert await _approve(w, again) == "COMPLETED"
    async with AsyncSessionLocal() as db:
        r = await db.get(CardRefund, rid)
        assert (r.status, r.amount) == ("COMPLETED", Decimal("500.00"))
    assert sim.state.sim["refunds"] == [50000]


# ── INT-N018 (third integrator audit): eTIMS retry queue head-of-line ─────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_n018_a_due_resend_is_not_starved_by_waiting_rows_and_one_bad_row_does_not_stop_the_queue():
    """Rows still in back-off filled the batch (oldest first) and the due one behind them was never examined; a row without a payload
    was never due and never given up; one exception from the connector ended the whole pass."""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.sales import Invoice
    from app.models.tax_regulatory import ETimsStatus, ETimsSubmission
    from app.services.etims_connector import ETimsConnectorResponse
    from app.services.etims_retry_queue import run_retry_queue
    from tests.test_m48_s01_t010_card_payments import _world
    w = await _world()
    now = datetime.now(timezone.utc)

    async def sub(db, tag, **kw):
        base = await db.get(Invoice, w.inv)
        inv = Invoice(invoice_no=f"INV-N18-{w.s}-{tag}", so_id=base.so_id, customer_id=base.customer_id, currency=base.currency,
                      invoice_date=base.invoice_date, due_date=base.due_date, status=base.status, subtotal=base.subtotal,
                      total_amount=base.total_amount)
        db.add(inv)
        await db.flush()
        row = ETimsSubmission(invoice_id=inv.id, status=ETimsStatus.RETRY_PENDING, retry_count=1, **kw)
        db.add(row)
        return row
    async with AsyncSessionLocal() as db:
        waiting = [await sub(db, f"W{i}", attempt_count=1, last_attempt_at=now, request_payload={"invcNo": f"POVU-N18-W{i}-{w.s}"})
                   for i in range(6)]                                                  # oldest, all in back-off
        await db.commit()
        wids = [x.id for x in waiting]
    async with AsyncSessionLocal() as db:
        boom = await sub(db, "B", attempt_count=1, last_attempt_at=now - timedelta(hours=2),
                         request_payload={"invcNo": f"POVU-N18-BOOM-{w.s}"})
        empty = await sub(db, "E", attempt_count=1, last_attempt_at=now - timedelta(hours=2), request_payload=None)
        due = await sub(db, "D", attempt_count=1, last_attempt_at=now - timedelta(hours=2),
                        request_payload={"invcNo": f"POVU-N18-DUE-{w.s}"})
        await db.commit()
        bid, eid, did = boom.id, empty.id, due.id
    calls = []

    class Kra:
        async def submit_invoice(self, payload):
            calls.append(payload["invcNo"])
            if "BOOM" in payload["invcNo"]:
                raise RuntimeError("connector bug")
            return ETimsConnectorResponse(success=True, status="ACCEPTED", provider_name="sim", environment="sandbox",
                                          control_unit_invoice_no=f"SIM-N18-{len(calls)}")
    async with AsyncSessionLocal() as db:
        out = await run_retry_queue(db, Kra(), limit=5)
    assert f"POVU-N18-DUE-{w.s}" in calls and not [c for c in calls if "-W" in c], (out, calls)
    async with AsyncSessionLocal() as db:
        got = {r.id: r for r in (await db.execute(select(ETimsSubmission).where(
            ETimsSubmission.id.in_([*wids, bid, eid, did])))).scalars()}
        assert got[did].status == ETimsStatus.ACCEPTED
        assert got[eid].status == ETimsStatus.ERROR and got[eid].error_code == "NO_PAYLOAD"           # given up for a person
        b = got[bid]
        assert b.status == ETimsStatus.RETRY_PENDING and b.attempt_count == 2 and b.last_attempt_at > now   # backs off, not hot-looped
        assert all(got[i].status == ETimsStatus.RETRY_PENDING and got[i].attempt_count == 1 for i in wids)
