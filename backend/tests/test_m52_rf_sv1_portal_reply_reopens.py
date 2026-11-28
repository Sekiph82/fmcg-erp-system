"""M52 review finding SV-1: a portal reply re-opens a RESOLVED ticket (DB part needs M52_DB=1).

portal_self.reply: RESOLVED + customer reply -> IN_PROGRESS and the reply is stored as a customer comment (no staff author);
OPEN stays OPEN; CLOSED answers 409 and stores nothing; another customer cannot reply (404). Synthetic POVU data only.
"""
import os

import pytest
import pytest_asyncio
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import selectinload

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_portal_reply_reopens_resolved_and_closed_stays_closed():
    from app.api.v1.endpoints import portal_self as portal_api
    from app.db.session import AsyncSessionLocal
    from app.models.helpdesk import HelpdeskTicket, TicketComment, TicketStatus
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalUser
    from app.models.sales import Customer, CustomerChannel

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        users = {}
        custs = {}
        for key in ("a", "b"):
            c = Customer(code=f"RF{key.upper()}-{s}", name=f"POVU Shop {key}", channel=CustomerChannel.RETAIL, currency="KES")
            db.add(c)
            await db.flush()
            acc = PortalAccount(account_code=f"PRF{key.upper()}-{s}", linked_customer_id=str(c.id), portal_status=PortalAccountStatus.ACTIVE)
            db.add(acc)
            await db.flush()
            pu = PortalUser(portal_account_id=acc.id, full_name=f"Buyer {key}", email=f"rf-{key}-{s}@shops.example")
            db.add(pu)
            await db.flush()
            users[key], custs[key] = pu.id, c.id
        tickets = {}
        for name, status in (("resolved", TicketStatus.RESOLVED), ("open", TicketStatus.OPEN), ("closed", TicketStatus.CLOSED)):
            t = HelpdeskTicket(ticket_no=f"TKT-RF-{name[:3].upper()}-{s}", subject=f"POVU AllClean 1 L cap {name}",
                               customer_id=custs["a"], status=status)
            db.add(t)
            await db.flush()
            tickets[name] = t.id
        await db.commit()

    async def portal_user(db, key):
        return (await db.execute(select(PortalUser).options(selectinload(PortalUser.account))
                                 .where(PortalUser.id == users[key]))).scalar_one()

    async def status_of(db, tid):
        t = await db.get(HelpdeskTicket, tid)
        await db.refresh(t)                       # refresh only the ticket: the portal user objects stay loaded
        return t.status

    async def comments_of(db, tid):
        return (await db.execute(select(TicketComment).where(TicketComment.ticket_id == tid))).scalars().all()

    body = portal_api.ReplyIn(body="The cap is still leaking, please look again.")
    async with AsyncSessionLocal() as db:
        ua, ub = await portal_user(db, "a"), await portal_user(db, "b")

        out = await portal_api.reply(tickets["resolved"], body, ua, db)             # RESOLVED -> re-opened
        assert out == {"status": "IN_PROGRESS"}
        assert await status_of(db, tickets["resolved"]) == TicketStatus.IN_PROGRESS
        rows = await comments_of(db, tickets["resolved"])
        assert len(rows) == 1 and rows[0].created_by_id is None and rows[0].is_internal is False   # a customer message
        assert "still leaking" in rows[0].body and "Buyer a" in rows[0].body

        out = await portal_api.reply(tickets["open"], body, ua, db)                 # OPEN stays OPEN
        assert out == {"status": "OPEN"}

        with pytest.raises(HTTPException) as e:                                     # CLOSED: new ticket needed
            await portal_api.reply(tickets["closed"], body, ua, db)
        assert e.value.status_code == 409
        await db.rollback()
        assert await comments_of(db, tickets["closed"]) == []
        assert await status_of(db, tickets["closed"]) == TicketStatus.CLOSED

        ub = await portal_user(db, "b")
        with pytest.raises(HTTPException) as e:                                     # another customer's ticket
            await portal_api.reply(tickets["resolved"], body, ub, db)
        assert e.value.status_code == 404
        await db.rollback()
        assert len(await comments_of(db, tickets["resolved"])) == 1
