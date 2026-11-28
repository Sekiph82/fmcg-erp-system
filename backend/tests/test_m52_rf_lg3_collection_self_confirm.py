"""M52 review finding LG-3: a collector who holds finance.approve still cannot confirm their OWN collection (DB part needs M52_DB=1).

Through the real app (get_current_user overridden with a synthetic user carrying permissions): the user records a CASH collection
(allowed: sales.create) and holds finance.approve, so the permission gate lets them in, but confirm answers 403 "You recorded this
collection" and the row stays PENDING with no payment posted. Another finance.approve user confirms it (CONFIRMED, confirmed_by is
that user, one payment posting). A user with finance.edit only is refused by the permission gate. The ledger posting itself is
stubbed (sales_service.record_payment) because this test is about WHO may confirm, not about the GL. Synthetic POVU data only.
"""
import os
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _as(user, *codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=user.id, username=user.username, email=user.email, full_name=user.full_name, is_superuser=False,
                           is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])


@DB
@pytest.mark.asyncio
async def test_collector_with_finance_approve_cannot_confirm_own_collection_but_another_approver_can(monkeypatch):
    from sqlalchemy import select
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.field_ops import CashCollection
    from app.models.sales import Customer, CustomerChannel, Invoice, InvoiceStatus, SalesOrder, SOStatus
    from app.models.user import User
    from app.services import sales_service

    posted = []

    async def fake_record_payment(db, inv, **kw):
        posted.append((inv.id, kw["amount"], kw["user_id"]))
        return SimpleNamespace(id=None)

    monkeypatch.setattr(sales_service, "record_payment", fake_record_payment)
    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        users = {k: User(email=f"{k}-{s}@povu.example", username=f"{k}{s}", full_name=f"POVU {k}", hashed_password="x")
                 for k in ("col", "fin2", "edit")}
        cust = Customer(code=f"LG3-{s}", name=f"POVU Duka {s}", channel=CustomerChannel.RETAIL, currency="KES", phone="0712345678")
        db.add_all([*users.values(), cust])
        await db.flush()
        so = SalesOrder(order_no=f"SO-LG3-{s}", customer_id=cust.id, order_date=date.today(), requested_delivery_date=date.today(),
                        currency="KES", status=SOStatus.CONFIRMED)
        db.add(so)
        await db.flush()
        inv = Invoice(invoice_no=f"INV-LG3-{s}", so_id=so.id, customer_id=cust.id, invoice_date=date.today(),
                      due_date=date.today() + timedelta(days=7), status=InvoiceStatus.ISSUED, currency="KES",
                      total_amount=Decimal("1000"), subtotal=Decimal("1000"))
        db.add(inv)
        await db.commit()
        ids = SimpleNamespace(cust=cust.id, inv=inv.id, col=users["col"].id, fin2=users["fin2"].id)
        U = {"col": _as(users["col"], "finance.approve", "sales.create", "sales.view"),
             "fin2": _as(users["fin2"], "finance.approve", "sales.view"),
             "edit": _as(users["edit"], "finance.edit", "sales.view")}

    def who(k):
        app.dependency_overrides[get_current_user] = lambda: U[k]

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            who("col")
            made = await c.post("/api/v1/collections/", json={"customer_id": str(ids.cust), "invoice_id": str(ids.inv),
                                                               "collection_date": date.today().isoformat(), "method": "CASH", "amount": "100"})
            assert made.status_code == 201, made.text
            cid = made.json()["id"]

            for _ in range(2):                                               # the approver permission is not enough for their own entry
                r = await c.post(f"/api/v1/collections/{cid}/confirm")
                assert r.status_code == 403 and "You recorded this collection" in r.json()["detail"]
            assert posted == []

            who("edit")                                                      # finance.edit alone: refused by the permission gate
            r = await c.post(f"/api/v1/collections/{cid}/confirm")
            assert r.status_code == 403 and "You recorded this collection" not in r.json().get("detail", "")

            async with AsyncSessionLocal() as db:
                row = await db.get(CashCollection, UUID(cid))
                assert row.status == "PENDING" and row.confirmed_by_id is None and row.collected_by_id == ids.col

            who("fin2")                                                      # a different approver confirms it
            ok = await c.post(f"/api/v1/collections/{cid}/confirm")
            assert ok.status_code == 200 and ok.json()["status"] == "CONFIRMED", ok.text
            assert len(posted) == 1 and posted[0][0] == ids.inv and posted[0][1] == Decimal("100.00") and posted[0][2] == ids.fin2

            async with AsyncSessionLocal() as db:
                row = (await db.execute(select(CashCollection).where(CashCollection.id == UUID(cid)))).scalar_one()
                assert row.status == "CONFIRMED" and row.confirmed_by_id == ids.fin2 and row.collected_by_id == ids.col

            again = await c.post(f"/api/v1/collections/{cid}/confirm")      # no second posting
            assert again.status_code == 409 and len(posted) == 1
    finally:
        app.dependency_overrides.pop(get_current_user, None)
