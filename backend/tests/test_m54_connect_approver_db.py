"""M54.S02.T001 approver cell on a disposable PostgreSQL + in-memory Synapse fake: a sales rep's order with a line discount above the
company limit waits (confirm refused), the approval notifier tells the approver - not the rep - and that ERP notice reaches the
approver's POVU CONNECT alerts chat with the order number; the rep may not approve their own discount; the approver's decision is
told to the rep in CONNECT, after which the order confirms. All on the real ERP services (crud.create_so, discount_approval_service,
approval_inbox_service.notify_new, sales_service.confirm_so, connect_notify.deliver)."""
from __future__ import annotations

import os
import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException

from tests.test_m54_connect_notices_db import FakeSynapse

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_discount_approval_reaches_approver_in_connect(monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    from app.core.config import settings
    from app.crud import sales as crud
    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_identity import IdentityLink
    from app.models.master import Product, ProductCategory, UnitOfMeasure
    from app.models.notifications import ConnectNotice, Notification
    from app.models.role import Permission, Role
    from app.models.sales import Customer, CustomerChannel, SOStatus
    from app.models.user import User, user_role
    from app.services import approval_inbox_service as inbox, connect_directory as cd, connect_notify as cn
    from app.services import discount_approval_service as disc, sales_service as svc

    s = uuid.uuid4().hex[:8]
    mx = {"rep": "@rep-%s:connect.povu-demo.test" % s, "boss": "@boss-%s:connect.povu-demo.test" % s}
    fake = FakeSynapse({f"sub-{k}-{s}": v for k, v in mx.items()})
    monkeypatch.setattr(cd, "_admin", fake)
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://synapse.invalid")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "fake")

    async with AsyncSessionLocal() as db:
        perm = (await db.execute(select(Permission).where(Permission.code == "sales.approve_all"))).scalar_one_or_none()
        if perm is None:
            perm = Permission(code="sales.approve_all", name="Approve all sales", module="sales", action="approve_all")
        role = Role(name=f"Sales approver {s}", permissions=[perm])
        db.add(role)
        ids = {}
        for k in mx:
            u = User(email=f"{k}-{s}@povu-demo.example.com", username=f"{k}{s}", full_name=f"{k.title()} {s}", hashed_password="x")
            db.add(u)
            await db.flush()
            db.add(IdentityLink(user_id=u.id, issuer="http://localhost:8180/realms/povu", subject=f"sub-{k}-{s}"))
            await db.execute(user_role.insert().values(user_id=u.id, role_id=role.id))   # both could approve, only not their own
            ids[k] = u.id
        cust = Customer(code=f"DUKA-{s}", name=f"Duka Bora {s}", channel=CustomerChannel.RETAIL, currency="KES")
        safi = Product(sku=f"POVU-SAFI-500-{s}", name=f"POVU Safi dish liquid 500 ml {s}", category=ProductCategory.HOUSEHOLD,
                       uom=UnitOfMeasure.PCS, selling_price=Decimal("150"), standard_cost=Decimal("90"))
        db.add_all([cust, safi])
        await db.flush()
        so = await crud.create_so(db, {"order_no": f"SO-APR-{s}", "customer_id": cust.id, "order_date": date.today(), "requested_delivery_date": date.today(), "currency": "KES",
                                       "lines": [{"line_no": 1, "product_id": safi.id, "ordered_quantity": Decimal("40"), "unit": "PCS",
                                                  "unit_price": Decimal("150"), "discount_pct": Decimal("0.15")}]}, ids["rep"])
        await db.commit()
        so_id = so.id

    async def load(db, key):
        return (await db.execute(select(User).where(User.id == ids[key]).options(
            selectinload(User.roles).selectinload(Role.permissions), selectinload(User.access_scopes)))).scalar_one()

    async def notes(db, key, ref_type):
        return (await db.execute(select(Notification).where(Notification.user_id == str(ids[key]),
                                                            Notification.reference_type.like(ref_type)))).scalars().all()

    sent = lambda who: [b for (rid, b, _) in fake.events.values() if fake.members.get((rid, mx[who]))]  # noqa: E731
    async with AsyncSessionLocal() as db:
        so = await crud.get_so(db, so_id)
        assert so.approval_status == disc.PENDING and so.discount_approval_required
        with pytest.raises(HTTPException) as e:
            await svc.confirm_so(db, so, ids["rep"])
        assert e.value.status_code == 409 and "waiting for approval" in e.value.detail
        await db.rollback()

        # the approval notifier: the approver is asked, the rep who set the discount is not
        assert await inbox.notify_new(db) >= 1
        boss_n, rep_n = await notes(db, "boss", "approval:so_discount"), await notes(db, "rep", "approval:so_discount")
        assert len(boss_n) == 1 and rep_n == [] and f"SO-APR-{s}" in boss_n[0].title
        await inbox.notify_new(db)
        assert len(await notes(db, "boss", "approval:so_discount")) == 1   # never asked twice for the same state
        await cn.deliver(db, [boss_n[0].notification_id])   # (the after-commit hook may already have sent it: once either way)
        assert (await db.get(ConnectNotice, boss_n[0].notification_id)).status == "sent"
        assert any(f"Waiting for your approval: Sales order discount SO-APR-{s}" in b for b in sent("boss")) and sent("rep") == []

        # the rep may not approve their own discount; the approver does, and the rep is told in CONNECT
        so = await crud.get_so(db, so_id)
        with pytest.raises(HTTPException) as e:
            await disc.decide(db, so, await load(db, "rep"), True, None, "/x")
        assert e.value.status_code == 403
        await disc.decide(db, so, await load(db, "boss"), True, None, f"/dashboard/sales/orders/{so_id}")
        await db.commit()
        told, = await notes(db, "rep", "discount_decision")
        assert told.title == f"Discount on SO-APR-{s} approved."
        await cn.deliver(db, [told.notification_id])
        assert any(f"Discount on SO-APR-{s} approved." in b for b in sent("rep"))
        assert (await db.get(ConnectNotice, told.notification_id)).status == "sent"

        so = await crud.get_so(db, so_id)
        await svc.confirm_so(db, so, ids["rep"])
        await db.commit()
        assert (await crud.get_so(db, so_id)).status == SOStatus.CONFIRMED and so.discount_approved_by_id == ids["boss"]
