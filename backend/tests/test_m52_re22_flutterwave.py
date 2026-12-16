"""M52 R-E22 Flutterwave v3 (hosted payment link, webhook verif-hash, verify, refund) through provider_client against the local simulator.
Adapter contract needs no DB; settlement / reconcile-once / KES+USD order-to-cash need M48_DB=1 (task-owned disposable PostgreSQL, same
world builder as test_m48_s01_t010_card_payments). Synthetic POVU data only, no real money, no real provider."""
from __future__ import annotations

import asyncio
import os
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from tests.provider_sim.flutterwave_app import BASE, SIM_HASH, SIM_PUBLIC, SIM_SECRET, create_flutterwave_app

DB = pytest.mark.skipif(os.environ.get("M48_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M48_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@pytest.fixture
def sim(monkeypatch):
    from app.core import provider_http
    from app.core.config import settings
    from app.services import card_payment_service as cards
    app = create_flutterwave_app()
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    monkeypatch.setattr(settings, "PUBLIC_API_URL", "http://erp.test")
    monkeypatch.setattr(settings, "FLUTTERWAVE_SECRET_HASH", SIM_HASH)
    monkeypatch.setattr(cards, "_live_flag", lambda: True)
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    yield app
    provider_http.set_test_transport(None)


def _ctl(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://flutterwave-sim.test")


async def _pay(app, ref, outcome="successful", **kw):
    async with _ctl(app) as c:
        return (await c.post("/_sim/pay", json={"tx_ref": ref, "outcome": outcome, **kw})).json()


# ── adapter contract (no DB) ─────────────────────────────────────────────────

def test_verif_hash_is_exact_and_an_unset_secret_rejects_everything():
    from app.services.flutterwave_adapter import verify_hash
    assert verify_hash(SIM_HASH, SIM_HASH) and not verify_hash("wrong", SIM_HASH) and not verify_hash(None, SIM_HASH)
    assert not verify_hash("", "") and not verify_hash(SIM_HASH, "")


@pytest.mark.asyncio
async def test_adapter_link_pending_success_decline_and_refund(sim):
    from app.services import card_payment_service as cards
    from app.services.flutterwave_adapter import Flutterwave
    f = Flutterwave(BASE, SIM_PUBLIC, SIM_SECRET)
    o = await f.create_order(reference="POVU-INV-1-AB", amount=Decimal("1250.50"), currency="KES", description="POVU invoice INV-1",
                             callback_url="http://erp.test/return", email="duka@example.com", phone=None, name="Mama Duka")
    assert o["redirect_url"].startswith("https://checkout.flutterwave.com/") and o["tracking_id"] == "POVU-INV-1-AB"
    assert (await f.status(o["tracking_id"]))["state"] == "PENDING"                    # payer has not paid yet: "No transaction was found"
    await _pay(sim, o["tracking_id"], "successful")
    s = await f.status(o["tracking_id"])
    assert s["state"] == "COMPLETED" and s["amount"] == Decimal("1250.50") and s["currency"] == "KES" and s["confirmation_code"].isdigit()
    ok, msg = await f.refund(confirmation_code=s["confirmation_code"], amount=Decimal("250.50"), username="fin", remarks="Damaged POVU AllClean 1 L")
    assert ok and msg.startswith("completed")
    ok, msg = await f.refund(confirmation_code=s["confirmation_code"], amount=Decimal("1"), username="fin", remarks="again")
    assert not ok                                                                      # one refund per payment
    await f.create_order(reference="POVU-INV-2-CD", amount=Decimal("10"), currency="USD", description="x", callback_url="http://erp.test/r",
                         email="a@example.com", phone=None, name="x")
    await _pay(sim, "POVU-INV-2-CD", "failed")
    assert (await f.status("POVU-INV-2-CD"))["state"] == "FAILED"
    with pytest.raises(cards.CardError, match="secret key"):
        await Flutterwave(BASE, SIM_PUBLIC, "wrong").status("POVU-INV-1-AB")
    with pytest.raises(cards.CardError):                                               # duplicate tx_ref refused by the provider
        await f.create_order(reference="POVU-INV-1-AB", amount=Decimal("1"), currency="KES", description="x", callback_url="http://erp.test/r",
                             email="a@example.com", phone=None, name="x")


# ── settlement, reconcile exactly once, KES/USD order-to-cash (DB) ───────────

async def _enable(db, w):
    """Flutterwave configured LIVE-mode (real-money path, so a verified payment becomes one PENDING collection) with two finance people."""
    from app.models.m48_payments import CardProviderConfig
    from app.services import card_payment_service as cards
    await db.execute(CardProviderConfig.__table__.delete())
    cfg = await cards.save_flutterwave_config(db, SimpleNamespace(id=w.fin1, email="fin1@example.com", full_name="POVU Finance Officer"),
                                              "LIVE", SIM_PUBLIC, SIM_SECRET, base_url=BASE)
    cfg.live_requested_by_id, cfg.live_approved_by_id, cfg.live_active = w.fin1, w.fin2, True
    await db.commit()


async def _checkout(w):
    from app.db.session import AsyncSessionLocal
    from app.models.payments_hub import PaymentLink
    from app.services import card_payment_service as cards
    async with AsyncSessionLocal() as db:
        link = await cards._lock(db, PaymentLink, w.link)
        p = await cards.start_checkout(db, link, None, None, None, provider_name="FLUTTERWAVE")
        await db.commit()
        return p.id, p.merchant_reference


async def _unthrottle(pid):
    from sqlalchemy import update
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardPayment
    async with AsyncSessionLocal() as db:
        await db.execute(update(CardPayment).where(CardPayment.id == pid).values(last_checked_at=None))
        await db.commit()


async def _refresh(pid, **kw):
    from app.db.session import AsyncSessionLocal
    from app.services import card_payment_service as cards
    await _unthrottle(pid)
    async with AsyncSessionLocal() as db:
        p = await cards.refresh(db, pid, **kw)
        await db.commit()
        return p.status, p.settlement


@DB
@pytest.mark.asyncio
async def test_success_pending_late_callback_decline_each_reconcile_once(sim):
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardPayment
    from tests.test_m48_s01_t010_card_payments import _collections, _world
    # success + replays (webhook, return, forced re-queries in parallel) -> exactly one collection
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
    pid, ref = await _checkout(w)
    async with AsyncSessionLocal() as db:
        p = await db.get(CardPayment, pid)
        assert p.provider == "FLUTTERWAVE" and p.order_tracking_id == ref and p.redirect_url.startswith("https://checkout.flutterwave.com/")
    assert await _refresh(pid) == ("PENDING", "NONE")                                   # nothing paid yet
    await _pay(sim, ref, "successful")
    await asyncio.gather(*[_refresh(pid, force=True) for _ in range(4)])
    assert await _refresh(pid) == ("COMPLETED", "COLLECTION")
    cols = await _collections(w.inv)
    assert len(cols) == 1 and cols[0].status == "PENDING" and cols[0].amount == Decimal("5000.00") and cols[0].currency == "KES"

    # decline: FAILED, no collection
    w2 = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w2)
    pid2, ref2 = await _checkout(w2)
    await _pay(sim, ref2, "failed")
    assert await _refresh(pid2) == ("FAILED", "NONE") and await _collections(w2.inv) == []

    # late callback: the checkout lapsed unpaid (EXPIRED), the payer then pays: money moved, so it still settles, once
    w3 = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w3)
    pid3, ref3 = await _checkout(w3)
    async with AsyncSessionLocal() as db:
        from app.services import card_payment_service as cards
        from datetime import datetime, timedelta, timezone
        assert await cards.expire_stale(db, datetime.now(timezone.utc) + timedelta(hours=1)) >= 1
        await db.commit()
    await _pay(sim, ref3, "successful")
    assert await _refresh(pid3) == ("COMPLETED", "COLLECTION")
    assert await _refresh(pid3) == ("COMPLETED", "COLLECTION")
    assert len(await _collections(w3.inv)) == 1


@DB
@pytest.mark.asyncio
async def test_webhook_verifies_hash_replays_and_late_delivery_settle_once(sim):
    from fastapi import FastAPI
    from app.api.v1.endpoints import card_payments_public
    from app.db.session import AsyncSessionLocal
    from tests.test_m48_s01_t010_card_payments import _collections, _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
    pid, ref = await _checkout(w)
    await _pay(sim, ref, "successful")
    app = FastAPI()
    app.include_router(card_payments_public.router, prefix="/api/v1/public/card-ipn")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp.test") as c:
        async with _ctl(sim) as s:
            hook = (await s.get(f"/_sim/webhook/{ref}")).json()
        url = "/api/v1/public/card-ipn/flutterwave"
        assert (await c.post(url, json=hook["body"], headers={"verif-hash": "forged"})).status_code == 401
        assert (await c.post(url, json=hook["body"])).status_code == 401
        assert (await c.post(url, json=hook["body"], headers=hook["headers"])).status_code == 200
        await _unthrottle(pid)
        assert (await c.post(url, json=hook["body"], headers=hook["headers"])).status_code == 200      # replay / late duplicate
        unknown = {"event": "charge.completed", "data": {"tx_ref": "POVU-NOT-OURS"}}
        r = await c.post(url, json=unknown, headers=hook["headers"])
        assert r.status_code == 200 and r.json()["status"] == "ignored"
    assert len(await _collections(w.inv)) == 1


@DB
@pytest.mark.asyncio
async def test_refund_two_people_reverses_once(sim):
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardPayment, CardRefund
    from app.services import card_payment_service as cards
    from tests.test_m48_s01_t010_card_payments import _as, _collections, _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)
    pid, ref = await _checkout(w)
    await _pay(sim, ref, "successful")
    assert await _refresh(pid) == ("COMPLETED", "COLLECTION")
    async with AsyncSessionLocal() as db:
        r = await cards.request_refund(db, await _as(db, w.fin1), pid, Decimal("5000.00"), "Damaged POVU AllClean 1 L")
        await db.commit()
        rid = r.id
    async with AsyncSessionLocal() as db:
        with pytest.raises(cards.CardError):                                           # the requester cannot approve
            await cards.decide_refund(db, await _as(db, w.fin1), rid, True)
    async with AsyncSessionLocal() as db:
        r = await cards.decide_refund(db, await _as(db, w.fin2), rid, True)
        await db.commit()
        assert r.status == "COMPLETED"
    async with AsyncSessionLocal() as db:
        p = await db.get(CardPayment, pid)
        assert (p.status, p.settlement) == ("REVERSED", "REFUNDED")
    cols = await _collections(w.inv)
    assert len(cols) == 1 and cols[0].status == "CANCELLED"                            # never booked: cancelled, nothing posted
    async with AsyncSessionLocal() as db:
        with pytest.raises(cards.CardError):                                           # one refund per payment
            await cards.request_refund(db, await _as(db, w.fin1), pid, Decimal("1.00"), "again")
    assert sum(1 for c in sim.state.sim["calls"] if c[1].endswith("/refund")) == 1


@DB
@pytest.mark.asyncio
async def test_kes_and_usd_order_to_cash_settle_in_their_own_currency(sim):
    """FI-3: an invoice issued in KES and one in USD each settle through Flutterwave in that currency; a payment reported in the wrong
    currency is parked for finance review instead of being booked."""
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardPayment
    from tests.test_m48_s01_t010_card_payments import _collections, _world
    wk, wu, wx = await _world(total="5000.00", currency="KES"), await _world(total="40.00", credit_limit="100", currency="USD"), await _world(total="40.00", credit_limit="100", currency="USD")
    async with AsyncSessionLocal() as db:
        await _enable(db, wk)
    paid = {}
    for tag, w in (("KES", wk), ("USD", wu), ("USD-wrong", wx)):
        pid, ref = await _checkout(w)
        await _pay(sim, ref, "successful", **({"currency": "KES"} if tag == "USD-wrong" else {}))
        paid[tag] = (w, pid, await _refresh(pid))
    assert paid["KES"][2] == ("COMPLETED", "COLLECTION") and paid["USD"][2] == ("COMPLETED", "COLLECTION")
    (kc,), (uc,) = await _collections(wk.inv), await _collections(wu.inv)
    assert (kc.currency, kc.amount) == ("KES", Decimal("5000.00")) and (uc.currency, uc.amount) == ("USD", Decimal("40.00"))
    assert paid["USD-wrong"][2] == ("COMPLETED", "NEEDS_REVIEW") and await _collections(wx.inv) == []
    async with AsyncSessionLocal() as db:
        assert (await db.get(CardPayment, paid["USD"][1])).currency == "USD"


# ── public checkout uses the company's configured card provider (Flutterwave or Pesapal) ────────────────────

@pytest.mark.asyncio
async def test_active_provider_picks_the_configured_one_and_honours_a_valid_choice(monkeypatch):
    from app.services import card_payment_service as cards
    modes = {"PESAPAL": "NOT_CONFIGURED", "FLUTTERWAVE": "SIMULATED", "STRIPE": "NOT_CONFIGURED"}

    async def fake_config(db, lock=False, provider="PESAPAL"):
        return provider

    async def no_routing(db):    # M60: the company routing is empty here (no DB); the original order applies
        return {"by_currency": {}, "default": None, "by_link": {}}

    monkeypatch.setattr(cards, "config", fake_config)
    monkeypatch.setattr(cards, "get_routing", no_routing)
    monkeypatch.setattr(cards, "mode", lambda cfg: modes[cfg])
    assert await cards.active_provider(None) == "FLUTTERWAVE"                 # only Flutterwave is set up
    assert await cards.active_provider(None, "PESAPAL") == "FLUTTERWAVE"      # a choice that is not set up is not honoured
    modes["PESAPAL"] = "LIVE"
    assert await cards.active_provider(None) == "PESAPAL"                     # both set up: Pesapal first
    assert await cards.active_provider(None, "FLUTTERWAVE") == "FLUTTERWAVE"  # ... unless the choice is set up
    modes.update(PESAPAL="NOT_CONFIGURED", FLUTTERWAVE="BLOCKED")
    assert await cards.active_provider(None) == "PESAPAL"                     # nothing usable: start_checkout reports why
    assert await cards.active_provider(None, "FLUTTERWAVE") == "FLUTTERWAVE"


@DB
@pytest.mark.asyncio
async def test_public_card_checkout_starts_flutterwave_when_it_is_the_configured_provider(sim):
    from app.api.v1.endpoints import payment_links as pl
    from app.db.session import AsyncSessionLocal
    from tests.test_m48_s01_t010_card_payments import _world
    w = await _world()
    async with AsyncSessionLocal() as db:
        await _enable(db, w)                                                     # only Flutterwave exists (Pesapal rows were deleted)
    async with AsyncSessionLocal() as db:
        out = await pl.card(w.token, pl.CardIn(), db)                            # the public route: no provider named by the payer
    assert out["redirect_url"].startswith("https://checkout.flutterwave.com/") and out["message"].endswith("Flutterwave page.")
    async with AsyncSessionLocal() as db:
        view = await pl.pls.public_view(db, await pl.pls.resolve(db, w.token))
    assert view["providers"]["card_provider"] == "FLUTTERWAVE" and view["providers"]["card"] == "LIVE"


@DB
@pytest.mark.asyncio
async def test_staff_set_up_flutterwave_through_the_api_and_the_payer_sees_both_providers(sim):
    """M52 T019: Flutterwave credentials are saved through the staff API (not only the service), its live switch needs a second
    finance approver like Pesapal's, and the public page lists every usable card provider so the payer can pick one."""
    from fastapi import HTTPException
    from app.api.v1.endpoints import payment_links as pl
    from app.db.session import AsyncSessionLocal
    from app.models.m48_payments import CardProviderConfig
    from app.services import card_payment_service as cards
    from tests.test_m48_s01_t010_card_payments import _world
    w = await _world()
    fin1, fin2 = SimpleNamespace(id=w.fin1, email="fin1@example.com", full_name="POVU Finance Officer"), SimpleNamespace(id=w.fin2, email="fin2@example.com", full_name="POVU Finance Manager")
    async with AsyncSessionLocal() as db:
        await db.execute(CardProviderConfig.__table__.delete())
        await db.commit()
        assert (await pl.card_config("FLUTTERWAVE", db))["disabled_reasons"] == ["No Flutterwave credentials saved yet."]
        v = await pl.save_flutterwave_config(pl.FlutterwaveConfigIn(environment="SANDBOX", public_key=SIM_PUBLIC, secret_key=SIM_SECRET, base_url=BASE), db, fin1)
        assert v["provider"] == "FLUTTERWAVE" and v["mode"] == "SIMULATED" and v["consumer_key_set"] and v["ipn_registered"]
        assert (await pl.card_config("FLUTTERWAVE", db))["provider"] == "FLUTTERWAVE" and (await pl.card_config("PESAPAL", db))["mode"] == "NOT_CONFIGURED"
        with pytest.raises(HTTPException) as e:
            await pl.save_flutterwave_config(pl.FlutterwaveConfigIn(environment="LIVE", public_key=SIM_PUBLIC, secret_key=SIM_SECRET, base_url="https://evil.example.com/v3"), db, fin1)
        assert e.value.status_code == 422                                          # only the official host or a local simulator
        with pytest.raises(HTTPException) as e:
            await pl.card_config_action("register-ipn", "FLUTTERWAVE", db, fin1)  # webhooks are set in the Flutterwave dashboard
        assert e.value.status_code == 404
        await pl.save_flutterwave_config(pl.FlutterwaveConfigIn(environment="LIVE", public_key=SIM_PUBLIC, secret_key=SIM_SECRET, base_url=BASE), db, fin1)
        assert (await pl.card_config_action("request-live", "FLUTTERWAVE", db, fin1))["live_requested"]
        with pytest.raises(HTTPException) as e:
            await pl.card_config_action("approve-live", "FLUTTERWAVE", db, fin1)  # the requester cannot approve
        assert e.value.status_code == 403
        v = await pl.card_config_action("approve-live", "FLUTTERWAVE", db, fin2)
        assert v["provider"] == "FLUTTERWAVE" and v["live_active"] and v["mode"] == "LIVE"
        assert (await cards.config(db, provider="PESAPAL")) is None                # Pesapal untouched
        await cards.save_config(db, fin1, "SANDBOX", "povu-pesapal-key", "povu-pesapal-secret")
        (await cards.config(db)).ipn_id = "povu-ipn"
        await db.commit()
    async with AsyncSessionLocal() as db:
        view = await pl.pls.public_view(db, await pl.pls.resolve(db, w.token))
    assert view["providers"]["card_providers"] == ["PESAPAL", "FLUTTERWAVE"] and view["providers"]["card_provider"] == "PESAPAL"
    async with AsyncSessionLocal() as db:
        out = await pl.card(w.token, pl.CardIn(provider="FLUTTERWAVE"), db)    # the payer's pick is honoured
    assert out["redirect_url"].startswith("https://checkout.flutterwave.com/")
