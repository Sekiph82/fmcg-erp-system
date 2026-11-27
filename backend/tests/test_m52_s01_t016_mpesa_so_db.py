"""M52.S01.T016 sales-order STK pushes are reconciled through the Daraja STK Push Query (local Daraja simulator in tests/provider_sim).
DB part needs M52_DB=1. Synthetic POVU data only; nothing leaves the process."""
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text

from tests.provider_sim import daraja_app

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _cleanup():
    from app.core import provider_http
    yield
    provider_http.set_test_transport(None)
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _wire(monkeypatch):
    from app.core import provider_http
    from app.core.config import settings
    sim = daraja_app.make_app()
    provider_http.set_test_transport(httpx.ASGITransport(app=sim))
    for k, v in {**daraja_app.sim_settings("http://daraja.test"), "PROVIDER_EGRESS": "local"}.items():
        monkeypatch.setattr(settings, k, v)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=sim), base_url="http://daraja.test")


def test_simulator_enforces_the_documented_query_contract():
    import asyncio
    import base64
    app = daraja_app.make_app()

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://daraja.test") as c:
            tok = (await c.get("/oauth/v1/generate", params={"grant_type": "client_credentials"},
                               headers={"Authorization": "Basic " + base64.b64encode(b"sim-consumer-key:sim-consumer-secret").decode()})).json()["access_token"]
            h = {"Authorization": f"Bearer {tok}"}
            ts = "20261127120000"
            pw = base64.b64encode(f"{daraja_app.SHORTCODE}{daraja_app.PASSKEY}{ts}".encode()).decode()
            push = (await c.post("/mpesa/stkpush/v1/processrequest", headers=h, json={
                "BusinessShortCode": daraja_app.SHORTCODE, "Password": pw, "Timestamp": ts, "TransactionType": "CustomerPayBillOnline", "Amount": 10,
                "PartyA": "254700000001", "PartyB": daraja_app.SHORTCODE, "PhoneNumber": "254700000001", "CallBackURL": "https://x.example.com/cb",
                "AccountReference": "SO-1", "TransactionDesc": "Pay"})).json()
            cid = push["CheckoutRequestID"]
            body = {"BusinessShortCode": daraja_app.SHORTCODE, "Password": pw, "Timestamp": ts, "CheckoutRequestID": cid}
            r = await c.post("/mpesa/stkpushquery/v1/query", headers=h, json=body)
            assert r.status_code == 500 and r.json()["errorCode"] == "500.001.1001"                     # still being processed
            await c.post("/_control/outcome", json={"checkout_id": cid, "code": "0"})
            ok = (await c.post("/mpesa/stkpushquery/v1/query", headers=h, json=body)).json()
            assert ok["ResultCode"] == "0" and ok["CheckoutRequestID"] == cid and ok["ResponseCode"] == "0" and ok["ResultDesc"]
            bad = await c.post("/mpesa/stkpushquery/v1/query", headers=h, json={**body, "Password": "wrong"})
            assert bad.status_code == 400
    asyncio.run(go())


@DB
@pytest.mark.asyncio
async def test_sales_order_push_is_reconciled_by_the_tick_and_stays_idempotent_with_the_callback(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.sales import MpesaTransaction, MpesaTxStatus, PaymentMethod, SalesOrder, SOLine, SOPaymentStatus
    from app.services import m52_reconcile as rc, mpesa_service as ms
    sim_client = _wire(monkeypatch)
    uid = uuid.uuid4()
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET session_replication_role = replica"))       # synthetic customer / product / user ids without parent rows
        so = SalesOrder(order_no=f"SO-POVU-{uuid.uuid4().hex[:8]}", customer_id=uuid.uuid4(), order_date=date.today(),
                        requested_delivery_date=date.today(), payment_method=PaymentMethod.MPESA, currency="KES")
        db.add(so)
        await db.flush()
        db.add(SOLine(so_id=so.id, line_no=1, product_id=uuid.uuid4(), ordered_quantity=Decimal("2"), unit_price=Decimal("500"), uom="PCS")
               if hasattr(SOLine, "uom") else SOLine(so_id=so.id, line_no=1, product_id=uuid.uuid4(), ordered_quantity=Decimal("2"), unit_price=Decimal("500")))
        await db.flush()
        tx = await ms.initiate_payment(db, so, "254700000003", Decimal("1000"), uid)            # a real push to the local Daraja simulator
        tx.created_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        await db.commit()
        tx_id, so_id, cid = tx.id, so.id, tx.mpesa_request_id
    assert cid.startswith("ws_CO_") and "SIM" not in cid                                            # came from the simulator, not the offline fallback

    async with AsyncSessionLocal() as db:
        await rc.mpesa_pending_tick(db)
    async with AsyncSessionLocal() as db:
        assert (await db.get(MpesaTransaction, tx_id, populate_existing=True)).status == MpesaTxStatus.PENDING     # Daraja: still being processed

    await sim_client.post("/_control/outcome", json={"checkout_id": cid, "code": "0"})
    async with AsyncSessionLocal() as db:
        await rc.mpesa_pending_tick(db)
    async with AsyncSessionLocal() as db:
        tx = await db.get(MpesaTransaction, tx_id, populate_existing=True)
        so = await db.get(SalesOrder, so_id, populate_existing=True)
        assert tx.status == MpesaTxStatus.COMPLETED and so.payment_status == SOPaymentStatus.PAID

    # the callback arrives afterwards (success with the receipt, then a replayed failure): nothing is booked twice or flipped back
    async with AsyncSessionLocal() as db:
        await ms.handle_callback(db, cid, 0, "ok", "SIMRCPT01", Decimal("1000"))
        await ms.handle_callback(db, cid, 1032, "cancelled (replay)", None, None)
        await db.commit()
    async with AsyncSessionLocal() as db:
        tx = await db.get(MpesaTransaction, tx_id, populate_existing=True)
        so = await db.get(SalesOrder, so_id, populate_existing=True)
        assert tx.status == MpesaTxStatus.COMPLETED and tx.mpesa_reference == "SIMRCPT01" and so.payment_status == SOPaymentStatus.PAID
        n = (await db.execute(text("SELECT count(*) FROM mpesa_transactions WHERE so_id = :s AND status = 'COMPLETED'"), {"s": so_id})).scalar()
        assert n == 1

    calls = (await sim_client.get("/_control/calls")).json()
    assert calls and all(c["BusinessShortCode"] == daraja_app.SHORTCODE and c["CheckoutRequestID"] == cid and len(c["Timestamp"]) == 14 for c in calls)


@DB
@pytest.mark.asyncio
async def test_cancelled_sales_order_push_is_marked_cancelled_and_the_order_payment_failed(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.sales import MpesaTransaction, MpesaTxStatus, PaymentMethod, SalesOrder, SOPaymentStatus
    from app.services import m52_reconcile as rc, mpesa_service as ms
    sim_client = _wire(monkeypatch)
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET session_replication_role = replica"))
        so = SalesOrder(order_no=f"SO-POVU-{uuid.uuid4().hex[:8]}", customer_id=uuid.uuid4(), order_date=date.today(),
                        requested_delivery_date=date.today(), payment_method=PaymentMethod.MPESA, currency="KES")
        db.add(so)
        await db.flush()
        tx = await ms.initiate_payment(db, so, "254700000004", Decimal("300"), uuid.uuid4())
        tx.created_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        await db.commit()
        tx_id, so_id, cid = tx.id, so.id, tx.mpesa_request_id
    await sim_client.post("/_control/outcome", json={"checkout_id": cid, "code": "1032"})
    async with AsyncSessionLocal() as db:
        await rc.mpesa_pending_tick(db)
    async with AsyncSessionLocal() as db:
        assert (await db.get(MpesaTransaction, tx_id, populate_existing=True)).status == MpesaTxStatus.CANCELLED
        assert (await db.get(SalesOrder, so_id, populate_existing=True)).payment_status == SOPaymentStatus.FAILED
        await db.execute(text("RESET session_replication_role"))


# ── N1 and follow-ups ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_token_outage_with_credentials_is_not_a_cancel_but_an_unconfigured_push_is_a_simulation(monkeypatch):
    from app.core.config import settings
    from app.services import mpesa_daraja_service as mp

    async def no_token():
        return None
    monkeypatch.setattr(mp, "_get_access_token", no_token)
    monkeypatch.setattr(settings, "MPESA_CONSUMER_KEY", "k")
    monkeypatch.setattr(settings, "MPESA_CONSUMER_SECRET", "s")
    monkeypatch.setattr(settings, "MPESA_SHORTCODE", "174379")
    monkeypatch.setattr(settings, "MPESA_PASSKEY", "p")
    assert await mp._query_stk_status("ws_CO_1") == {"error": "token unavailable"}          # configured: "could not ask", stays PENDING
    monkeypatch.setattr(settings, "MPESA_CONSUMER_KEY", "")
    assert (await mp._query_stk_status("ws_CO_1"))["ResultCode"] == "17"                     # unconfigured offline simulation only


@DB
@pytest.mark.asyncio
async def test_an_oauth_outage_leaves_sales_and_integration_pushes_pending_and_references_are_never_blanked(monkeypatch):
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationMpesaTransaction as IT, MpesaTxStatus as IStatus
    from app.models.sales import MpesaTransaction, MpesaTxStatus, PaymentMethod, SalesOrder
    from app.services import m52_reconcile as rc, mpesa_daraja_service as mp, mpesa_service as ms
    sim_client = _wire(monkeypatch)
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET session_replication_role = replica"))
        so = SalesOrder(order_no=f"SO-POVU-{uuid.uuid4().hex[:8]}", customer_id=uuid.uuid4(), order_date=date.today(),
                        requested_delivery_date=date.today(), payment_method=PaymentMethod.MPESA, currency="KES", mpesa_reference="EXISTING1")
        db.add(so)
        await db.flush()
        tx = await ms.initiate_payment(db, so, "254700000005", Decimal("100"), uuid.uuid4())
        tx.created_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        itx = IT(phone_number="254700000006", amount=Decimal("10"), merchant_reference=f"POVU-{uuid.uuid4().hex[:6]}", checkout_request_id=f"ws_CO_{uuid.uuid4().hex[:18]}",
                 status=IStatus.PENDING, created_at=datetime.now(timezone.utc) - timedelta(minutes=10))
        db.add(itx)
        await db.commit()
        tx_id, so_id, cid, itx_id = tx.id, so.id, tx.mpesa_request_id, itx.id
    monkeypatch.setattr(settings, "MPESA_CONSUMER_SECRET", "wrong-secret")                    # the OAuth call now fails: no token
    async with AsyncSessionLocal() as db:
        await rc.mpesa_pending_tick(db)
    async with AsyncSessionLocal() as db:
        assert (await db.get(MpesaTransaction, tx_id, populate_existing=True)).status == MpesaTxStatus.PENDING        # not cancelled
        assert (await db.get(IT, itx_id, populate_existing=True)).status == IStatus.PENDING
    monkeypatch.setattr(settings, "MPESA_CONSUMER_SECRET", daraja_app.CONSUMER_SECRET)          # outage over, push succeeded meanwhile
    await sim_client.post("/_control/outcome", json={"checkout_id": cid, "code": "0"})
    async with AsyncSessionLocal() as db:
        await rc.mpesa_pending_tick(db)
    async with AsyncSessionLocal() as db:
        assert (await db.get(MpesaTransaction, tx_id, populate_existing=True)).status == MpesaTxStatus.COMPLETED
        assert (await db.get(SalesOrder, so_id, populate_existing=True)).mpesa_reference == "EXISTING1"               # query carries no receipt: kept
        await db.execute(text("RESET session_replication_role"))


@pytest.mark.asyncio
async def test_a_failing_van_audit_write_does_not_turn_a_successful_action_into_a_500(monkeypatch):
    from types import SimpleNamespace
    from app.api.v1.endpoints import van_sales as vs

    async def broken(*a, **k):
        raise RuntimeError("audit db down")
    monkeypatch.setattr(vs, "_audit", broken)
    async with vs._audited(SimpleNamespace(id=uuid.uuid4()), "VAN_X", None):
        pass                                                                    # no exception escapes
    with pytest.raises(ValueError):
        async with vs._audited(SimpleNamespace(id=uuid.uuid4()), "VAN_Y", None):
            raise ValueError("the real error is still the one raised")


def test_so_status_query_dead_letters_need_finance_create():
    from app.api.v1.endpoints import reliability as r
    assert r.SOURCE_PERMISSION["mpesa_so_status_query"] == "finance.create"
