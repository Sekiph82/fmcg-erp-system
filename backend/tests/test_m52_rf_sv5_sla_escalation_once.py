"""M52 review finding SV-5: the SLA breach/escalation fires exactly once, also across a scheduler restart (DB part needs M52_DB=1).

The scheduled job hub_tick._sla runs service_desk_service.tick and commits. A ticket whose first-response and resolution
timers have passed is marked breached and the assignee gets ONE notification. After a simulated restart (the engine and its
connections are disposed, every session is new) further ticks, and ticks that race, add nothing. A resolved ticket and a
paused timer never breach. Synthetic POVU data only.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_sla_breach_notifies_once_across_restart_and_racing_ticks():
    from app.db.session import AsyncSessionLocal, engine
    from app.models.helpdesk import HelpdeskTicket, TicketStatus
    from app.models.notifications import Notification
    from app.models.sales import Customer, CustomerChannel
    from app.models.service_desk import TicketSLA
    from app.models.user import User
    from app.services import hub_tick

    s = uuid4().hex[:8]
    past = datetime.now(timezone.utc) - timedelta(hours=3)
    async with AsyncSessionLocal() as db:
        agent = User(email=f"sv5-{s}@povu.example", username=f"sv5{s}", full_name="POVU service agent", hashed_password="x")
        cust = Customer(code=f"SV5-{s}", name="POVU Shop", channel=CustomerChannel.RETAIL, currency="KES")
        db.add_all([agent, cust])
        await db.flush()
        ids = {}
        for name, status, paused in (("late", TicketStatus.OPEN, None), ("resolved", TicketStatus.RESOLVED, None),
                                     ("paused", TicketStatus.OPEN, past)):
            t = HelpdeskTicket(ticket_no=f"TKT-SV5-{name[:3].upper()}-{s}", subject=f"POVU AllClean 1 L {name}", customer_id=cust.id,
                               status=status, assigned_to_id=agent.id)
            db.add(t)
            await db.flush()
            db.add(TicketSLA(ticket_id=t.id, first_response_due=past, resolution_due=past + timedelta(hours=1), paused_at=paused))
            ids[name] = t.id
        await db.commit()
        agent_id = agent.id

    async def notices(db, tid):
        return (await db.execute(select(func.count()).select_from(Notification).where(
            Notification.reference_type == "ticket", Notification.reference_id == str(tid)))).scalar_one()

    async def sla(db, tid):
        db.expire_all()
        return await db.get(TicketSLA, tid)

    async def run_job():
        async with AsyncSessionLocal() as db:
            await hub_tick._sla(db)                       # the scheduled entry point: tick + commit

    await run_job()
    async with AsyncSessionLocal() as db:
        s1 = await sla(db, ids["late"])
        assert s1.breached_first and s1.breached_resolution
        assert await notices(db, ids["late"]) == 1
        row = (await db.execute(select(Notification).where(Notification.reference_id == str(ids["late"])))).scalar_one()
        assert row.user_id == str(agent_id) and "SLA breached" in row.title
        for quiet in ("resolved", "paused"):               # resolved tickets and paused timers never breach
            q = await sla(db, ids[quiet])
            assert not q.breached_first and not q.breached_resolution and await notices(db, ids[quiet]) == 0

    await engine.dispose()                                  # restart: no connection, no cached state survives
    await run_job()
    await asyncio.gather(run_job(), run_job())              # two workers ticking together (rows are claimed with SKIP LOCKED)
    await engine.dispose()                                  # and another restart
    await run_job()
    async with AsyncSessionLocal() as db:
        assert await notices(db, ids["late"]) == 1          # still exactly one escalation notice
        s2 = await sla(db, ids["late"])
        assert s2.breached_first and s2.breached_resolution
        assert await notices(db, ids["resolved"]) == 0 and await notices(db, ids["paused"]) == 0
