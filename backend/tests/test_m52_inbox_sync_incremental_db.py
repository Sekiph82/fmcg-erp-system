"""The inbox index sync reads only what changed (Kenya load target), on a disposable PostgreSQL (M52_DB=1).

Every inbox load synced the conversation index from all e-mail, WhatsApp, ticket, chat and channel messages under one lock.
Now each company keeps per source the row count and latest change time of its tables:
* nothing changed: no source is read (handed-over chats only: they have no change time);
* a new message: only that conversation is read;
* a message stamped before the last sync (a late Messenger webhook carrying the provider's time) or a deleted history:
  that source is read in full, so the conversation appears / the stale row goes;
* a ticket change (assignment): only that ticket;
* after FULL_EVERY every source is read in full again.
Synthetic POVU data only.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select, text, update

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_sync_reads_only_what_changed_and_falls_back_to_full():
    from app.db.session import AsyncSessionLocal
    from app.models.crm import CRMChannelMessage, CRMChatSession, CRMConversation, CRMInboxSyncState
    from app.models.helpdesk import HelpdeskTicket
    from app.models.user import User
    from app.models.whatsapp import WAMessageDirection, WhatsAppConfig, WhatsAppMessage
    from app.services import crm_inbox_service as inbox

    s = uuid.uuid4().hex[:6]
    IN = WAMessageDirection.INBOUND
    async with AsyncSessionLocal() as db:
        agent = User(email=f"agent-{s}@example.com", username=f"m52inc{s}", full_name="Grace Achieng", hashed_password="x")
        wa = WhatsAppConfig(display_name=f"POVU WA {s}")
        db.add_all([agent, wa])
        await db.flush()
        db.add_all([WhatsAppMessage(config_id=wa.id, direction=IN, phone=f"+2547{s}{i:03d}", contact_name=f"Duka {i:03d}",
                                    body="2 cartons POVU AllClean 1L please") for i in range(50)])
        tkt = HelpdeskTicket(ticket_no=f"TKT-INC-{s}", subject="POVU LemonBright 1L leaking cap", description="Cap leaks")
        db.add(tkt)
        await db.commit()
        ids = dict(wa=wa.id, agent=agent.id, tkt=tkt.id)
        # set up "earlier": outside the re-read overlap of the next syncs
        earlier = datetime.now(timezone.utc) - inbox.OVERLAP - timedelta(minutes=5)
        await db.execute(update(WhatsAppMessage).where(WhatsAppMessage.config_id == wa.id).values(updated_at=earlier))
        await db.execute(update(HelpdeskTicket).where(HelpdeskTicket.id == tkt.id).values(updated_at=earlier))
        await db.commit()

    async def chats(db):
        return (await db.execute(select(func.count()).select_from(CRMChatSession).where(CRMChatSession.status != "BOT"))).scalar_one()

    async def conv(db, channel, ref):
        return (await db.execute(select(CRMConversation).where(CRMConversation.channel == channel,
                                                               CRMConversation.source_ref == ref)
                                 .execution_options(populate_existing=True))).scalar_one_or_none()

    async with AsyncSessionLocal() as db:   # first load: everything (full)
        first = await inbox.sync(db)
        await db.commit()
        assert first >= 51
        state = (await db.execute(select(CRMInboxSyncState))).scalars().all()
        assert len(state) == 1 and set(state[0].marks) == {"EMAIL", "WHATSAPP", "TICKET", "CHANNEL"}

    async with AsyncSessionLocal() as db:   # nothing changed: no source read
        assert await inbox.sync(db) == await chats(db)
        await db.commit()

    async with AsyncSessionLocal() as db:   # one new WhatsApp message: only that conversation
        db.add(WhatsAppMessage(config_id=ids["wa"], direction=IN, phone=f"+2547{s}007", contact_name="Duka 007",
                               body="Also 1 carton POVU FloorFresh 1L"))
        await db.commit()
        assert await inbox.sync(db) == await chats(db) + 1
        await db.commit()

    async with AsyncSessionLocal() as db:   # ticket assigned: only that ticket, assignee follows
        await db.execute(update(HelpdeskTicket).where(HelpdeskTicket.id == ids["tkt"]).values(assigned_to_id=ids["agent"]))
        await db.commit()
        assert await inbox.sync(db) == await chats(db) + 1
        await db.commit()
        assert (await conv(db, "TICKET", str(ids["tkt"]))).assignee_id == ids["agent"]

    async with AsyncSessionLocal() as db:   # a fresh message on another thread, synced: within the re-read overlap next time
        db.add(CRMChannelMessage(channel="MESSENGER", account_id=f"page{s}", thread_id=f"now{s}", direction="IN",
                                 sender="Duka Mbili", body="Need POVU FloraSoft 1L"))
        await db.commit()
        await inbox.sync(db)
        await db.commit()

    async with AsyncSessionLocal() as db:   # late Messenger webhook: stamped two days ago -> channel source read in full
        late = datetime.now(timezone.utc) - timedelta(days=2)
        db.add(CRMChannelMessage(channel="MESSENGER", account_id=f"page{s}", thread_id=f"now{s}", direction="OUT",
                                 sender=None, body="Sent today", created_at=datetime.now(timezone.utc)))
        db.add(CRMChannelMessage(channel="MESSENGER", account_id=f"page{s}", thread_id=f"psid{s}", direction="IN",
                                 sender="Duka Moja", body="Need POVU SoftBaby 1L", created_at=late))
        await db.commit()
        await inbox.sync(db)
        await db.commit()
        c = await conv(db, "MESSENGER", f"page{s}:psid{s}")
        assert c is not None and c.last_inbound_at == late

    async with AsyncSessionLocal() as db:   # a deleted history: WhatsApp read in full, the stale conversation goes
        gone = f"+2547{s}003"
        assert await conv(db, "WHATSAPP", f"{ids['wa']}:{gone}") is not None
        await db.execute(delete(WhatsAppMessage).where(WhatsAppMessage.config_id == ids["wa"], WhatsAppMessage.phone == gone))
        await db.commit()
        await inbox.sync(db)
        await db.commit()
        assert await conv(db, "WHATSAPP", f"{ids['wa']}:{gone}") is None

    async with AsyncSessionLocal() as db:   # after FULL_EVERY: full rebuild again
        await db.execute(update(CRMInboxSyncState).where(text("company_id = app_default_company_id()"))
                         .values(full_at=func.now() - inbox.FULL_EVERY - timedelta(seconds=1)))
        await db.commit()
        assert await inbox.sync(db) >= 50
        await db.commit()
        st = (await db.execute(select(CRMInboxSyncState))).scalar_one()
        assert datetime.now(timezone.utc) - st.full_at < timedelta(minutes=1)
