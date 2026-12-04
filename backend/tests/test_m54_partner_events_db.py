"""M54.S01.T001 customer/distributor business events in the customer's CONNECT room, disposable PostgreSQL + in-memory Synapse fake:
order confirmed/prepared/dispatched, delivery on the way/new expected date/delivered, invoice issued/paid, payment received are posted once each (any
code path: after-flush hook), in the account's language, to the one customer room; a customer without a room gets no_room; a
rolled-back change posts nothing; a failed post is retried by the reconciler."""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio

from tests.test_m54_connect_notices_db import FakeSynapse

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_partner_events_reach_the_customer_room_once(monkeypatch):
    from sqlalchemy import select
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.ecosystem_identity import ConnectRoom
    from app.models.master import Warehouse, WarehouseType
    from app.models.notifications import ConnectPartnerEvent
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType
    from app.models.sales import (Customer, CustomerChannel, Invoice, InvoiceStatus, Payment, SalesOrder, Shipment, ShipmentStatus,
                                  SOStatus)
    from app.services import connect_directory as cd, connect_partner_events as pe

    s = uuid.uuid4().hex[:8]
    fake = FakeSynapse({})
    monkeypatch.setattr(cd, "_admin", fake)
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://synapse.invalid")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "fake")
    pe.install_hook()
    room = f"!duka-{s}:connect.povu-demo.test"

    async def settle():
        await asyncio.sleep(0.3)

    def texts():
        return [b for (rid, b, _) in fake.events.values() if rid == room]

    async with AsyncSessionLocal() as db:
        cid = (await db.execute(select(Company.id).order_by(Company.created_at).limit(1))).scalar_one()
        duka = Customer(code=f"DUKA-{s}", name=f"Duka Bora {s}", channel=CustomerChannel.RETAIL, currency="KES")
        lone = Customer(code=f"LONE-{s}", name=f"No Room {s}", channel=CustomerChannel.RETAIL, currency="KES")
        wh = Warehouse(code=f"WH-{s}", name="POVU Nairobi FG", warehouse_type=WarehouseType.FINISHED_GOODS)
        db.add_all([duka, lone, wh])
        await db.flush()
        acc = PortalAccount(account_code=f"PA-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(duka.id),
                            portal_status=PortalAccountStatus.ACTIVE, preferred_language="sw")
        db.add(acc)
        await db.flush()
        db.add(ConnectRoom(company_id=cid, scope_type="portal_account", scope_id=str(acc.id), room_id=room))
        await db.commit()
        wh_id, duka_id = wh.id, duka.id

        so = SalesOrder(order_no=f"SO-{s}", customer_id=duka.id, order_date=date(2026, 12, 4), requested_delivery_date=date(2026, 12, 5),
                        status=SOStatus.CONFIRMED, currency="KES")
        other = SalesOrder(order_no=f"SO-L-{s}", customer_id=lone.id, order_date=date(2026, 12, 4), requested_delivery_date=date(2026, 12, 5),
                           status=SOStatus.CONFIRMED, currency="KES")
        db.add_all([so, other])
        await db.commit()
        await settle()
        assert texts() == [f"Oda SO-{s} imethibitishwa.\nMaelezo: {settings.PUBLIC_APP_URL.rstrip('/')}/portal"]
        assert (await db.get(ConnectPartnerEvent, f"so:{other.id}:CONFIRMED")).status == "no_room"

        # untracked state: nothing; rolled back: nothing
        so_id = so.id
        so.status = SOStatus.ALLOCATED
        await db.commit()
        so.status = SOStatus.CANCELLED
        await db.flush()
        await db.rollback()
        await settle()
        assert len(texts()) == 1

        so = await db.get(SalesOrder, so_id)
        so.status = SOStatus.PICKING
        sh = Shipment(shipment_no=f"SH-{s}", so_id=so.id, warehouse_id=wh_id, status=ShipmentStatus.DISPATCHED, scheduled_date=date(2026, 12, 5))
        db.add(sh)
        await db.commit()
        await settle()
        sh.scheduled_date = date(2026, 12, 7)   # delivery date moved: new ETA notice
        await db.commit()
        await settle()
        sh.status = ShipmentStatus.DELIVERED
        inv = Invoice(invoice_no=f"INV-{s}", so_id=so.id, customer_id=duka_id, invoice_date=date(2026, 12, 5), due_date=date(2027, 1, 4),
                      status=InvoiceStatus.ISSUED, currency="KES", subtotal=Decimal("1000"), tax_amount=Decimal("160"), total_amount=Decimal("1160"))
        db.add(inv)
        await db.commit()
        await settle()
        fake.down = True   # homeserver down for the payment
        db.add(Payment(invoice_id=inv.id, payment_date=date(2026, 12, 6), amount=Decimal("1160"), method="mpesa"))
        inv.status = InvoiceStatus.PAID
        await db.commit()
        await settle()
        failed = (await db.execute(select(ConnectPartnerEvent).where(ConnectPartnerEvent.status == "failed"))).scalars().all()
        assert len(failed) == 2
        fake.down = False
        assert (await pe.retry_pending(db))["sent"] == 2

        got = texts()
        joined = "\n".join(got)
        for line in (f"Oda SO-{s} inaandaliwa.", f"Mzigo SH-{s} (SO-{s}) uko njiani.", f"Mzigo SH-{s} (SO-{s}) sasa unatarajiwa tarehe 2026-12-07.",
                     f"Mzigo SH-{s} (SO-{s}) umefikishwa.",
                     f"Ankara INV-{s} imetolewa, inalipwa 2027-01-04.", f"Malipo ya KES 1,160.00 yamepokelewa kwa ankara INV-{s}. Asante.",
                     f"Ankara INV-{s} imelipwa yote. Asante."):
            assert joined.count(line) == 1, line
        assert len(got) == 8

        # the same event key never posts twice
        assert (await pe.deliver(db, [f"so:{so.id}:CONFIRMED", f"inv:{inv.id}:PAID"]))["sent"] == 0 and len(texts()) == 8

        # CONNECT live: the notice links the order itself in the CONNECT app (the ERP checks access when it is opened)
        monkeypatch.setattr(settings, "CONNECT_PUBLIC_URL", "http://localhost:8448/")
        so2 = SalesOrder(order_no=f"SO2-{s}", customer_id=duka_id, order_date=date(2026, 12, 4), requested_delivery_date=date(2026, 12, 8),
                         status=SOStatus.CONFIRMED, currency="KES")
        db.add(so2)
        await db.commit()
        await settle()
        assert texts()[-1] == f"Oda SO2-{s} imethibitishwa.\nMaelezo: http://localhost:8448/?order={so2.id}"

        # M54.S02.T001 two workers, one event: the worker holding the event row sends it, the other skips it (never posted twice)
        so3 = SalesOrder(order_no=f"SO3-{s}", customer_id=duka_id, order_date=date(2026, 12, 4), requested_delivery_date=date(2026, 12, 8),
                         status=SOStatus.DRAFT, currency="KES")   # untracked state: no event of its own
        db.add(so3)
        await db.commit()
        await settle()
        key = f"so:{so3.id}:CONFIRMED"
        db.add(ConnectPartnerEvent(key=key))
        await db.commit()
        n = len(texts())
        async with AsyncSessionLocal() as busy:
            await busy.execute(select(ConnectPartnerEvent).where(ConnectPartnerEvent.key == key).with_for_update())
            assert (await pe.deliver(db, [key]))["sent"] == 0
            await db.commit()
            await busy.rollback()
        assert (await pe.deliver(db, [key]))["sent"] == 1 and len(texts()) == n + 1
        # out of order: a later step's event that arrives first is posted, the earlier one still after it; each notice names its own step
        assert (await pe.deliver(db, [f"so:{so3.id}:SHIPPED"]))["sent"] == 1
        assert (await pe.deliver(db, [f"so:{so3.id}:PICKING"]))["sent"] == 1
        last = texts()[-2:]
        assert len(texts()) == n + 3 and all(t.startswith(f"Oda SO3-{s} ") for t in last) and last[0] != last[1]
        assert last[1].startswith(f"Oda SO3-{s} inaandaliwa.")
        # M54 review: a row left queued by a worker that stopped mid-send is sent by the reconciler after 5 minutes; a fresh one is not touched
        stuck, fresh = f"so:{so3.id}:CANCELLED", f"so:{so2.id}:PICKING"
        db.add_all([ConnectPartnerEvent(key=stuck, created_at=datetime.now(timezone.utc) - timedelta(minutes=10)), ConnectPartnerEvent(key=fresh)])
        await db.commit()
        assert (await pe.retry_pending(db))["sent"] == 1
        assert (await db.get(ConnectPartnerEvent, stuck)).status == "sent" and (await db.get(ConnectPartnerEvent, fresh)).status == "queued"
