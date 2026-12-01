"""M57.S01.T006 (audit E9): one M-Pesa STK ledger across payment links, sales orders and van sales, and its reconciliation view.

integration_mpesa_transactions is the ledger; the sales and van channel tables are mirrored into it by a database trigger in the
same transaction (every writer, incl. the callbacks). The integration paths act only on their own rows. The view flags what needs a
person. Needs ECO_DB=1. Synthetic POVU data only, no provider is called (callbacks are simulated inputs).
"""
import os
import uuid
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _viewer(*codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=uuid.uuid4(), username="fin", email="finance@povu.example", full_name="POVU finance", is_superuser=False,
                           is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms,
                                                                                    access_scopes=[])])


@DB
@pytest.mark.asyncio
async def test_one_ledger_for_three_channels_and_reconciliation_view(monkeypatch):
    from sqlalchemy import select, text

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.integrations import IntegrationMpesaTransaction as L, MpesaTxStatus
    from app.models.m52_reliability import M52DeadLetter
    from app.models.sales import MpesaTransaction, PaymentMethod, SalesOrder
    from app.models.van_sales import VanMpesaPayment, VanSalesTxn
    from app.services import mpesa_service as ms, reliability_service as rel

    async def rec(*a, **k):
        return None
    monkeypatch.setattr(rel, "record_isolated", rec)
    s = uuid.uuid4().hex[:8]
    ck = lambda: f"ws_CO_{uuid.uuid4().hex[:20]}"  # noqa: E731
    async with AsyncSessionLocal() as db:            # synthetic parents only (no customer/van master rows)
        await db.execute(text("SET session_replication_role = replica"))
        so = SalesOrder(order_no=f"SO-POVU-{s}", customer_id=uuid.uuid4(), order_date=date.today(), requested_delivery_date=date.today(),
                        payment_method=PaymentMethod.MPESA, currency="KES")
        vtxn = VanSalesTxn(txn_no=f"VS-POVU-{s}", van_id=uuid.uuid4(), customer_id=uuid.uuid4(), txn_datetime=datetime.utcnow(),
                           total_amount=Decimal("250"))
        db.add_all([so, vtxn])
        await db.commit()
        so_id, vtxn_id = so.id, vtxn.id
        await db.execute(text("SET session_replication_role = origin"))   # pooled connection: triggers back on for later sessions
        await db.commit()

    dup = ck()
    async with AsyncSessionLocal() as db:            # normal session: the mirror trigger fires
        stx = MpesaTransaction(so_id=so_id, phone_number="254700000102", amount=Decimal("1000"), mpesa_request_id=ck())
        link = L(phone_number="254700000101", amount=Decimal("500"), merchant_reference=f"PL-POVU-{s}", checkout_request_id=dup,
                 status=MpesaTxStatus.PENDING)
        db.add_all([stx, link])
        await db.flush()
        vok = VanMpesaPayment(txn_id=vtxn_id, phone_number="254700000103", amount=Decimal("250"), status="PENDING",
                              checkout_request_id=ck(), request_time=datetime.utcnow())
        vdup = VanMpesaPayment(txn_id=vtxn_id, phone_number="254700000104", amount=Decimal("250"), status="PENDING",
                               checkout_request_id=dup, request_time=datetime.utcnow())   # same checkout id as the payment link
        db.add_all([vok, vdup])
        await db.commit()                            # a duplicate id never blocks the payment
        ids = dict(stx=stx.id, sck=stx.mpesa_request_id, vok=vok.id, vck=vok.checkout_request_id, vdup=vdup.id, link=link.id)

    async with AsyncSessionLocal() as db:            # sales callback for the pushed amount settles; the ledger follows
        await ms.handle_callback(db, ids["sck"], 0, "ok", "QPOVU0101", Decimal("1000"))
        await db.commit()
    async with AsyncSessionLocal() as db:
        await db.execute(text("UPDATE van_mpesa_payments SET status = 'SUCCESS', mpesa_receipt_no = 'QPOVU0103' WHERE id = :i"),
                         {"i": ids["vok"]})      # any writer (here plain SQL) is mirrored
        await db.commit()

    async with AsyncSessionLocal() as db:
        rows = {(r.channel, r.source_id): r for r in (await db.execute(select(L).where(L.source_id.in_(
            [ids["stx"], ids["vok"], ids["vdup"]])))).scalars()}
        sales, van, vdup = rows[("sales_order", ids["stx"])], rows[("van_sales", ids["vok"])], rows[("van_sales", ids["vdup"])]
        assert sales.status == MpesaTxStatus.SUCCESS and sales.mpesa_receipt_number == "QPOVU0101"
        assert sales.merchant_reference == f"SO-POVU-{s}" and sales.related_entity_id == so_id and sales.amount == Decimal("1000")
        assert van.status == MpesaTxStatus.SUCCESS and van.mpesa_receipt_number == "QPOVU0103" and van.merchant_reference == f"VS-POVU-{s}"
        assert vdup.checkout_request_id is None and vdup.error_message.startswith("duplicate_checkout_id")
        assert (await db.get(L, ids["link"])).channel == "integration"
        # stale pending + an open amount-mismatch item for the payment link
        await db.execute(text("UPDATE integration_mpesa_transactions SET created_at = now() - interval '1 hour' WHERE id = :i"),
                         {"i": ids["link"]})
        db.add(M52DeadLetter(source="mpesa_callback", kind="UNKNOWN_OUTCOME", status="OPEN", provider="mpesa", mode="LOCAL_SIMULATED",
                             idempotency_key=f"mpesa-amount:{dup}", error_code="amount_mismatch"))
        await db.commit()
        mirrored = sales.id

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            app.dependency_overrides[get_current_user] = lambda: _viewer("integrations.view")
            assert (await c.get("/api/v1/integrations/mpesa/ledger")).status_code == 403
            app.dependency_overrides[get_current_user] = lambda: _viewer("mpesa.view_transactions", "integrations.view")
            r = await c.get("/api/v1/integrations/mpesa/ledger")
            assert r.status_code == 200, r.text
            body = r.json()
            assert {x["channel"] for x in body["summary"]} >= {"integration", "sales_order", "van_sales"}
            by_id = {x["id"]: x for x in body["items"]}
            assert by_id[str(ids["link"])]["attention"] == ["stale_pending", "amount_mismatch_open"]
            assert by_id[str(vdup.id)]["attention"] == ["duplicate_checkout_id"]
            assert by_id[str(mirrored)]["attention"] == [] and by_id[str(mirrored)]["phone"] == "***102"
            flagged = (await c.get("/api/v1/integrations/mpesa/ledger", params={"attention": "true"})).json()["items"]
            assert {x["id"] for x in flagged} == {str(ids["link"]), str(vdup.id)}
            only_van = (await c.get("/api/v1/integrations/mpesa/ledger", params={"channel": "van_sales"})).json()["items"]
            assert {x["channel"] for x in only_van} == {"van_sales"}
            # the integration paths never act on mirrored rows
            assert (await c.get(f"/api/v1/integrations/mpesa/transactions/{mirrored}")).status_code == 404
            listed = {x["id"] for x in (await c.get("/api/v1/integrations/mpesa/transactions")).json()}
            assert str(ids["link"]) in listed and str(mirrored) not in listed
    finally:
        app.dependency_overrides.pop(get_current_user, None)
