"""M57.S01.T006 (audit D9): M-Pesa callbacks settle only the pushed amount, replays never book twice, and the client fails closed.

All three callback paths are covered: integrations (payment links), sales orders and van (moto) sales. A success callback for a
different or missing amount is not settled and goes to reconciliation (money moved). A replayed van callback no longer adds a second
payment. An STK push with configured but unreachable credentials raises instead of returning a simulated push, and production never
simulates. DB parts need ECO_DB=1. Synthetic POVU data only, no provider is called.
"""
import os
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def test_amount_rules():
    from app.services.mpesa_daraja_service import amount_matches, callback_amount
    assert amount_matches(Decimal("400.00"), 400) and amount_matches(Decimal("400.75"), "400")   # STK pushes whole shillings
    assert not amount_matches(Decimal("400"), 1) and not amount_matches(Decimal("400"), None)
    assert callback_amount([{"Name": "MpesaReceiptNumber", "Value": "Q1"}, {"Name": "Amount", "Value": 400}]) == Decimal("400")
    assert callback_amount([{"Name": "MpesaReceiptNumber", "Value": "Q1"}]) is None


@pytest.mark.asyncio
async def test_stk_push_fails_closed(monkeypatch):
    from app.core.config import settings
    from app.services import mpesa_daraja_service as d

    async def no_token():
        return None
    monkeypatch.setattr(d, "_get_access_token", no_token)
    monkeypatch.setattr(settings, "MPESA_CONSUMER_KEY", "k")
    monkeypatch.setattr(settings, "MPESA_CONSUMER_SECRET", "s")
    monkeypatch.setattr(settings, "MPESA_SHORTCODE", "174379")
    monkeypatch.setattr(settings, "MPESA_PASSKEY", "p")
    if settings.MPESA_CONFIGURED:                                       # configured but the token call failed: no simulated push
        with pytest.raises(HTTPException) as e:
            await d._stk_push_request("254700000001", 100, "POVU-1")
        assert e.value.status_code == 502
    for key in ("MPESA_CONSUMER_KEY", "MPESA_CONSUMER_SECRET", "MPESA_SHORTCODE", "MPESA_PASSKEY"):
        monkeypatch.setattr(settings, key, "")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    with pytest.raises(HTTPException) as e:
        await d._stk_push_request("254700000001", 100, "POVU-1")
    assert e.value.status_code == 503
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")       # development keeps the labelled simulator
    _cid, _mid, resp = await d._stk_push_request("254700000001", 100, "POVU-1")
    assert resp["_simulated"] is True


def _daraja_cb(checkout, amount, receipt="QPOVU0001"):
    items = [{"Name": "MpesaReceiptNumber", "Value": receipt}] + ([{"Name": "Amount", "Value": amount}] if amount is not None else [])
    return {"Body": {"stkCallback": {"MerchantRequestID": "m", "CheckoutRequestID": checkout, "ResultCode": 0, "ResultDesc": "ok",
                                     "CallbackMetadata": {"Item": items}}}}


@DB
@pytest.mark.asyncio
async def test_integrations_path_settles_only_the_pushed_amount(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationMpesaTransaction as T, MpesaTxStatus
    from app.services import mpesa_daraja_service as mp, reliability_service as rel

    isolated = []

    async def rec(source, key, **kw):
        isolated.append((key, kw.get("error_code")))
    monkeypatch.setattr(rel, "record_isolated", rec)
    ids = {}
    async with AsyncSessionLocal() as db:
        for k, paid in (("short", 1), ("none", None), ("ok", 400)):
            t = T(phone_number="254700000001", amount=Decimal("400"), merchant_reference=f"POVU-{uuid.uuid4().hex[:6]}",
                  checkout_request_id=f"ws_CO_{uuid.uuid4().hex[:20]}", status=MpesaTxStatus.PENDING)
            db.add(t)
            await db.flush()
            ids[k] = (t.id, t.checkout_request_id, paid)
        await db.commit()
    async with AsyncSessionLocal() as db:
        for k, (_tid, ck, paid) in ids.items():
            await mp.handle_callback(db, _daraja_cb(ck, paid, receipt=f"Q{k.upper()}"))
        await db.commit()
    async with AsyncSessionLocal() as db:
        got = {k: (await db.get(T, tid)).status for k, (tid, _c, _p) in ids.items()}
    assert got == {"short": MpesaTxStatus.FAILED, "none": MpesaTxStatus.FAILED, "ok": MpesaTxStatus.SUCCESS}
    assert sorted(code for _k, code in isolated) == ["amount_mismatch", "amount_mismatch"]


@DB
@pytest.mark.asyncio
async def test_sales_and_van_paths(monkeypatch):
    from sqlalchemy import func, select, text
    from app.db.session import AsyncSessionLocal
    from app.models.sales import MpesaTransaction, MpesaTxStatus, PaymentMethod, SalesOrder
    from app.models.van_sales import VanMpesaPayment, VanPayment, VanSalesTxn
    from app.services import moto_sales_service as moto, mpesa_service as ms, reliability_service as rel

    async def rec(*a, **k):
        return None
    monkeypatch.setattr(rel, "record_isolated", rec)
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET session_replication_role = replica"))   # synthetic parents only
        so = SalesOrder(order_no=f"SO-POVU-{uuid.uuid4().hex[:8]}", customer_id=uuid.uuid4(), order_date=date.today(),
                        requested_delivery_date=date.today(), payment_method=PaymentMethod.MPESA, currency="KES")
        db.add(so)
        await db.flush()
        stx = MpesaTransaction(so_id=so.id, phone_number="254700000002", amount=Decimal("1000"),
                               mpesa_request_id=f"ws_CO_{uuid.uuid4().hex[:20]}", status=MpesaTxStatus.PENDING)
        vtxn = VanSalesTxn(txn_no=f"VS-POVU-{uuid.uuid4().hex[:8]}", van_id=uuid.uuid4(), customer_id=uuid.uuid4(),
                           txn_datetime=datetime.utcnow(), total_amount=Decimal("250"))
        db.add_all([stx, vtxn])
        await db.flush()
        vbad = VanMpesaPayment(txn_id=vtxn.id, phone_number="254700000003", amount=Decimal("250"), status="PENDING",
                               checkout_request_id=f"ws_CO_{uuid.uuid4().hex[:20]}", request_time=datetime.utcnow())
        vok = VanMpesaPayment(txn_id=vtxn.id, phone_number="254700000003", amount=Decimal("250"), status="PENDING",
                              checkout_request_id=f"ws_CO_{uuid.uuid4().hex[:20]}", request_time=datetime.utcnow())
        db.add_all([vbad, vok])
        await db.commit()
        ref = dict(so=so.id, stx=stx.id, sck=stx.mpesa_request_id, vtxn=vtxn.id, vbad=vbad.checkout_request_id, vok=vok.checkout_request_id)

    async with AsyncSessionLocal() as db:                                # sales: a success for 10 shillings settles nothing
        tx = await ms.handle_callback(db, ref["sck"], 0, "ok", "QSALE01", Decimal("10"))
        await db.commit()
        assert tx.status != MpesaTxStatus.COMPLETED and "Amount mismatch" in tx.result_description
    async with AsyncSessionLocal() as db:
        assert (await db.get(SalesOrder, ref["so"])).mpesa_reference is None

    async with AsyncSessionLocal() as db:                                # van: wrong amount refused, right amount booked once
        bad = await moto.handle_stk_callback(db, ref["vbad"], "0", "ok", "QVAN00", raw={}, amount=Decimal("25"))
        assert bad.status == "FAILED" and bad.van_payment_id is None
    for _ in range(3):                                                    # the success and two replays
        async with AsyncSessionLocal() as db:
            await moto.handle_stk_callback(db, ref["vok"], "0", "ok", "QVAN01", raw=_daraja_cb(ref["vok"], 250))
    async with AsyncSessionLocal() as db:
        pays = (await db.execute(select(func.count()).select_from(VanPayment).where(VanPayment.txn_id == ref["vtxn"]))).scalar()
        txn = await db.get(VanSalesTxn, ref["vtxn"])
        assert pays == 1 and txn.paid_amount == Decimal("250") and txn.balance_due == 0
