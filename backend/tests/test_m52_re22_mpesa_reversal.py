"""M52 R-E22 M-Pesa reversal / refund through the Daraja Reversal API (local Daraja simulator in tests/provider_sim).
The contract test needs no DB; the reconcile-once test needs M52_DB=1. Synthetic POVU data only; nothing leaves the process."""
import os
import uuid
from datetime import date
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
    for k, v in {**daraja_app.sim_settings("http://daraja.test"), **daraja_app.reversal_settings(), "PROVIDER_EGRESS": "local"}.items():
        monkeypatch.setattr(settings, k, v)
    return sim, httpx.AsyncClient(transport=httpx.ASGITransport(app=sim), base_url="http://daraja.test")


@pytest.mark.asyncio
async def test_reversal_request_follows_the_documented_shape_and_validates(monkeypatch):
    from app.services import mpesa_daraja_service as dz
    sim, ctl = _wire(monkeypatch)
    ok = await dz._reversal_request("SIMRCPT01", 1000, "Damaged POVU AllClean 1 L", "http://erp.test/r?cid=x", "http://erp.test/r?cid=x")
    assert ok["ResponseCode"] == "0" and ok["OriginatorConversationID"].startswith("rev-sim-") and ok["ConversationID"].startswith("AG_")
    sent = (await ctl.get("/_control/calls")).json()[-1]
    assert sent["CommandID"] == "TransactionReversal" and sent["TransactionID"] == "SIMRCPT01" and sent["Amount"] == 1000
    assert sent["ReceiverParty"] == daraja_app.SHORTCODE and sent["RecieverIdentifierType"] == "11"
    result = (await ctl.get(f"/_control/reversal_result/{ok['OriginatorConversationID']}", params={"code": "0"})).json()["Result"]
    assert result["ResultCode"] == 0 and result["TransactionID"].startswith("SIMREV") and result["ConversationID"] == ok["ConversationID"]
    monkeypatch.setattr(dz.settings, "MPESA_SHORTCODE", "000000")      # Daraja refuses a reversal for a different receiver party
    assert "error" in await dz._reversal_request("SIMRCPT01", 1000, "x", "http://erp.test/r", "http://erp.test/r")


@pytest.mark.asyncio
async def test_unconfigured_initiator_refuses_instead_of_faking(monkeypatch):
    from fastapi import HTTPException
    from app.core.config import settings
    from app.services import mpesa_reversal_service as rs
    monkeypatch.setattr(settings, "MPESA_SECURITY_CREDENTIAL", "")
    with pytest.raises(HTTPException) as e:
        await rs.request_reversal(None, uuid.uuid4(), None, "Damaged POVU AllClean 1 L", None)
    assert e.value.status_code == 409


@DB
@pytest.mark.asyncio
async def test_reversal_reconciles_once_and_reopens_the_order(monkeypatch):
    from app.db.session import AsyncSessionLocal
    from app.models.m52_payments import MpesaReversal
    from app.models.sales import MpesaTransaction, MpesaTxStatus, PaymentMethod, SalesOrder, SOLine, SOPaymentStatus
    from app.services import mpesa_reversal_service as rs, mpesa_service as ms
    sim, ctl = _wire(monkeypatch)
    uid = uuid.uuid4()
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET session_replication_role = replica"))
        so = SalesOrder(order_no=f"SO-POVU-{uuid.uuid4().hex[:8]}", customer_id=uuid.uuid4(), order_date=date.today(),
                        requested_delivery_date=date.today(), payment_method=PaymentMethod.MPESA, currency="KES")
        db.add(so)
        await db.flush()
        db.add(SOLine(so_id=so.id, line_no=1, product_id=uuid.uuid4(), ordered_quantity=Decimal("2"), unit_price=Decimal("500")))
        await db.flush()
        tx = await ms.initiate_payment(db, so, "254700000004", Decimal("1000"), uid)
        await ms.handle_callback(db, tx.mpesa_request_id, 0, "ok", "SIMRCPT02", Decimal("1000"))
        await ms.settle_so_total(db, so.id)
        await db.commit()
        tx_id, so_id = tx.id, so.id
    async with AsyncSessionLocal() as db:
        assert (await db.get(SalesOrder, so_id, populate_existing=True)).payment_status == SOPaymentStatus.PAID

    async with AsyncSessionLocal() as db:
        rev = await rs.request_reversal(db, tx_id, None, "Customer returned POVU AllClean 1 L", uid)
        await db.commit()
        assert rev.status == "ACCEPTED" and rev.amount == Decimal("1000")
        oc = rev.originator_conversation_id
    async with AsyncSessionLocal() as db:                               # a second request on the same payment is refused
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as e:
            await rs.request_reversal(db, tx_id, None, "again", uid)
        assert e.value.status_code == 409

    payload = (await ctl.get(f"/_control/reversal_result/{oc}", params={"code": "0"})).json()
    for _ in range(3):                                                  # result + replays + a late duplicate
        async with AsyncSessionLocal() as db:
            await rs.handle_result(db, payload)
            await db.commit()
    async with AsyncSessionLocal() as db:
        rev = (await db.execute(MpesaReversal.__table__.select().where(MpesaReversal.originator_conversation_id == oc))).first()
        assert rev.status == "COMPLETED" and rev.reversal_receipt.startswith("SIMREV")
        n = (await db.execute(text("SELECT count(*) FROM mpesa_reversals WHERE mpesa_transaction_id = :t"), {"t": tx_id})).scalar()
        assert n == 1
        so = await db.get(SalesOrder, so_id, populate_existing=True)
        assert so.payment_status == SOPaymentStatus.PENDING             # the reversed money no longer counts as paid
        assert (await db.get(MpesaTransaction, tx_id)).status == MpesaTxStatus.COMPLETED
    async with AsyncSessionLocal() as db:                               # a failing result arriving after completion cannot undo it
        bad = (await ctl.get(f"/_control/reversal_result/{oc}", params={"code": "2001"})).json()
        await rs.handle_result(db, bad)
        await db.commit()
        assert (await db.execute(text("SELECT status FROM mpesa_reversals"))).scalar() == "COMPLETED"
