"""M54.S02.T001 supplier business events in POVU CONNECT, disposable PostgreSQL + in-memory Synapse fake: a purchase order sent to the
supplier (ORDERED), the supplier's answer with a new delivery date and a cancellation are posted once each (after-flush hook), in the
supplier account's language, to that supplier's business room (scope supplier_account); a draft posts nothing; a supplier without a
room gets no_room; a replay posts nothing twice."""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import date, timedelta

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
async def test_supplier_events_reach_the_supplier_room_once(monkeypatch):
    from sqlalchemy import select
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.ecosystem_identity import ConnectRoom
    from app.models.master import Supplier
    from app.models.notifications import ConnectPartnerEvent
    from app.models.procurement import POStatus, PurchaseOrder
    from app.models.supplier_portal import SPAccount, SPAccountStatus, SPPOResponse, SPPOResponseStatus, SPUser, SPUserRole
    from app.services import connect_directory as cd, connect_partner_events as pe

    s = uuid.uuid4().hex[:8]
    fake = FakeSynapse({})
    monkeypatch.setattr(cd, "_admin", fake)
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://synapse.invalid")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "fake")
    monkeypatch.setattr(settings, "PUBLIC_APP_URL", "https://erp.povu-demo.example.com")
    pe.install_hook()
    room = f"!pack-{s}:connect.povu-demo.test"
    texts = lambda: [b for (rid, b, _) in fake.events.values() if rid == room]  # noqa: E731

    async with AsyncSessionLocal() as db:
        cid = (await db.execute(select(Company.id).order_by(Company.created_at).limit(1))).scalar_one()
        pack, resin = Supplier(code=f"SUP-P-{s}", name=f"POVU Packaging {s}"), Supplier(code=f"SUP-R-{s}", name=f"POVU Resins {s}")
        db.add_all([pack, resin])
        await db.flush()
        acc = SPAccount(supplier_id=pack.id, portal_status=SPAccountStatus.ACTIVE, preferred_language="sw")
        db.add(acc)
        await db.flush()
        juma = SPUser(account_id=acc.id, full_name=f"Juma Supplier {s}", email=f"juma-{s}@povu-demo.example.com", role_type=SPUserRole.SALES)
        db.add_all([juma, ConnectRoom(company_id=cid, scope_type="supplier_account", scope_id=str(acc.id), room_id=room)])
        po = PurchaseOrder(po_no=f"PO-{s}", supplier_id=pack.id, order_date=date.today(),
                           expected_delivery_date=date.today() + timedelta(days=7), currency="KES")
        other = PurchaseOrder(po_no=f"PO-R-{s}", supplier_id=resin.id, order_date=date.today(),
                              expected_delivery_date=date.today() + timedelta(days=7), currency="KES")
        db.add_all([po, other])
        await db.commit()
        await asyncio.sleep(0.3)
        assert texts() == []                                                    # a draft is not sent to the supplier

        po.status = other.status = POStatus.ORDERED
        await db.commit()
        await asyncio.sleep(0.3)
        due = (date.today() + timedelta(days=7)).isoformat()
        assert texts() == [f"Oda ya ununuzi PO-{s} imetumwa kwako, inatarajiwa kufika {due}.\n"
                           "Maelezo: https://erp.povu-demo.example.com/supplier"]
        row = await db.get(ConnectPartnerEvent, f"po:{other.id}:ORDERED", populate_existing=True)
        assert row.status == "no_room"                                          # supplier without a CONNECT room

        eta = date.today() + timedelta(days=10)
        resp = SPPOResponse(account_id=acc.id, po_id=po.id, responded_by_user=juma.id, proposed_eta=eta,
                            response_status=SPPOResponseStatus.ACCEPTED_REVISED_ETA)
        db.add(resp)
        await db.commit()
        await asyncio.sleep(0.3)
        assert texts()[-1].startswith(f"Juma Supplier {s} amekubali oda ya ununuzi PO-{s} kwa tarehe mpya ya kufika {eta.isoformat()}.")

        po.status = POStatus.CANCELLED
        await db.commit()
        await asyncio.sleep(0.3)
        assert texts()[-1].startswith(f"Oda ya ununuzi PO-{s} imeghairiwa.") and len(texts()) == 3

        keys = [f"po:{po.id}:ORDERED", f"spr:{resp.id}:ACCEPTED_REVISED_ETA", f"po:{po.id}:CANCELLED"]
        assert (await pe.deliver(db, keys))["sent"] == 0 and len(texts()) == 3   # never twice
        for k in keys:
            r = await db.get(ConnectPartnerEvent, k, populate_existing=True)
            assert r.status == "sent" and r.room_id == room
