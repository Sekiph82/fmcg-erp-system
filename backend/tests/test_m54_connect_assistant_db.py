"""M54.S01.T003 POVU Assistant in POVU CONNECT on a disposable PostgreSQL + in-memory Synapse fake: the partner's assistant chat is made
once (welcome in the account language), the worker's /sync pass answers only the person's own text messages through the existing
grounded service agent (own WEB- order status, another shop's order not found, ticket only after "ndiyo", refund refused), a replayed
pass answers nothing twice, a second worker never runs the same pass, "person" hands the chat to the CRM inbox and the staff reply
comes back into the room; the first run starts at "now" (no history)."""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta

import httpx
import pytest
import pytest_asyncio

from tests.test_m54_connect_notices_db import FakeSynapse

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
API = "/api/v1/portal-self"


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_connect_assistant(monkeypatch, tmp_path):
    from sqlalchemy import func, select
    from app.api.v1.endpoints import connect_push_public as cp
    from app.core.config import settings
    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.crm import CRMChatSession
    from app.models.helpdesk import HelpdeskTicket, TicketAttachment
    from app.models.notifications import ConnectAssistantRoom, ConnectSyncState
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.sales import Customer, CustomerChannel, SalesOrder, SOStatus
    from app.services import connect_assistant as ca, connect_directory as cd, crm_chat_service as chat

    s = uuid.uuid4().hex[:8].upper()
    fake = FakeSynapse({})
    media = {}

    async def admin(method, path, body=None):   # the fake homeserver also serves the person's uploaded pictures
        if "/media/download/" in path:
            key = path.split("/media/download/")[1]
            return httpx.Response(200, content=media[key]) if key in media else httpx.Response(404)
        return await fake(method, path, body)
    monkeypatch.setattr(cd, "_admin", admin)
    monkeypatch.setattr(settings, "DOCUMENT_STORAGE_PATH", str(tmp_path))
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://synapse.invalid")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "fake")
    async with AsyncSessionLocal() as db:
        await db.execute(ConnectSyncState.__table__.delete())   # this test owns the worker position and the assistant chats
        await db.execute(ConnectAssistantRoom.__table__.delete())
        from app.models.field_sales import SalesRep, SalesRoute
        from app.models.user import User
        rep_user = User(email=f"baraka-{s}@povu.example", username=f"baraka{s}", full_name="Baraka Mwangi", hashed_password="x")
        db.add(rep_user)
        await db.flush()
        rep = SalesRep(code=f"REP-{s}", name="Baraka Mwangi", user_id=rep_user.id)
        db.add(rep)
        await db.flush()
        route = SalesRoute(code=f"RT-{s}", name=f"Kibera {s}", assigned_rep_id=rep.id)
        db.add(route)
        await db.flush()
        duka = Customer(code=f"DUKA-{s}", name=f"Duka Bora {s}", channel=CustomerChannel.RETAIL, currency="KES", route_id=route.id)
        other = Customer(code=f"MAMA-{s}", name=f"Mama Mboga {s}", channel=CustomerChannel.RETAIL, currency="KES")
        db.add_all([duka, other])
        await db.flush()
        acc = PortalAccount(account_code=f"PA-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(duka.id),
                            portal_status=PortalAccountStatus.ACTIVE, preferred_language="sw")
        db.add(acc)
        await db.flush()
        user = PortalUser(portal_account_id=acc.id, full_name="Amina Achieng", email=f"amina-{s}@example.com",
                          password_hash=hash_password("unused-" + s), role_type=PortalUserRole.BUYER, is_active=True)
        db.add_all([user, SalesOrder(order_no=f"WEB-{s}", customer_id=duka.id, order_date=date.today(), currency="KES",
                                     requested_delivery_date=date.today() + timedelta(days=1), status=SOStatus.CONFIRMED),
                    SalesOrder(order_no=f"WEB-X{s}", customer_id=other.id, order_date=date.today(), currency="KES",
                               requested_delivery_date=date.today() + timedelta(days=1), status=SOStatus.CONFIRMED)])
        await db.commit()
        uid, duka_id, rep_uid = user.id, duka.id, rep_user.id
    mx = f"@p-{uid.hex}:connect.povu-demo.test"

    async def who(authorization):
        return mx
    monkeypatch.setattr(cp, "_matrix_user", who)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r1 = await c.post(f"{API}/assistant", headers={"Authorization": "Bearer t"})
        assert r1.status_code == 200, r1.text
        fake.members[(r1.json()["room_id"], mx)] = "join"
        r2 = await c.post(f"{API}/assistant", headers={"Authorization": "Bearer t"})
    room = r1.json()["room_id"]
    assert r1.status_code == 200 and r2.json()["room_id"] == room and fake.rooms == 1   # one chat per person
    said = lambda: [b for (rid, b, _) in fake.events.values() if rid == room]   # noqa: E731
    assert said() == [ca.WELCOME["sw"].format(name="Amina", example="WEB-261204-1A2B3C4D5E")]

    # the worker: first pass starts at now; later passes answer the person's messages only
    batches = []

    async def sync(since, timeout_ms):
        if since is None:
            return {"next_batch": "b0", "rooms": {"join": {room: {"timeline": {"events": [
                {"type": "m.room.message", "sender": mx, "event_id": "$old", "content": {"msgtype": "m.text", "body": "old history"}}]}}}}}
        return batches.pop(0) if batches else {"next_batch": since}
    monkeypatch.setattr(ca, "_sync", sync)

    def batch(nb, *msgs):
        return {"next_batch": nb, "rooms": {"join": {room: {"timeline": {"events": [
            {"type": "m.room.message", "sender": snd, "event_id": eid, "content": {"msgtype": "m.text", "body": body}}
            for snd, eid, body in msgs]}}}}}
    assert await ca.sync_once() == 0 and len(said()) == 1   # history not answered

    batches.append(batch("b1", (mx, "$e1", f"hali ya oda WEB-{s} tafadhali"), (ca.cd and "@povu-erp-connector:connect.povu-demo.test", "$bot", "echo"),
                         (mx, "$e2", f"na WEB-X{s} je?")))
    assert await ca.sync_once() == 2
    got = said()[1:]
    assert got[0].startswith(f"Oda WEB-{s}: confirmed.") and f"WEB-X{s}" in got[1] and "WEB-X" not in got[0]
    assert len(got) == 2
    # replay of the same batch (crash before the position was saved): nothing new in the room
    async with AsyncSessionLocal() as db:
        (await db.get(ConnectSyncState, "assistant")).next_batch = "b0"
        await db.commit()
    batches.append(batch("b1", (mx, "$e1", f"hali ya oda WEB-{s} tafadhali")))
    await ca.sync_once()
    assert len(said()) == 3

    # a second worker while this one holds the position does nothing
    async with AsyncSessionLocal() as db:
        await db.execute(select(ConnectSyncState).where(ConnectSyncState.name == "assistant").with_for_update())
        assert await ca.sync_once() is None
        await db.rollback()

    # M54 review: a message that fails inside the ERP is logged and skipped; the worker moves on and answers the next one
    real = chat.visitor_says

    async def boom(db, sess, text, **kw):
        if text == "boom":
            raise RuntimeError("synthetic failure")
        return await real(db, sess, text, **kw)
    monkeypatch.setattr(chat, "visitor_says", boom)
    before = len(said())
    batches.append(batch("b1x", (mx, "$bad", "boom"), (mx, "$e3", f"hali ya oda WEB-{s} tena")))
    assert await ca.sync_once() == 1 and len(said()) == before + 1
    async with AsyncSessionLocal() as db:
        assert (await db.get(ConnectSyncState, "assistant")).next_batch == "b1x"   # position moved past the bad message
    monkeypatch.setattr(chat, "visitor_says", real)

    # a complaint photo with a caption: a ticket proposal carrying the photo; the ticket (with the photo) only after the person confirms
    from io import BytesIO
    from PIL import Image
    png = BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 30)).save(png, format="PNG")
    media["connect.povu-demo.test/leak1"] = media["connect.povu-demo.test/leak2"] = png.getvalue()

    def image(eid, mxc, mime="image/png", caption=None):
        c = {"msgtype": "m.image", "body": caption or "IMG_0001.png", "url": f"mxc://connect.povu-demo.test/{mxc}", "info": {"mimetype": mime}}
        if caption:
            c["filename"] = "IMG_0001.png"
        return {"next_batch": f"b-{eid}", "rooms": {"join": {room: {"timeline": {"events": [
            {"type": "m.room.message", "sender": mx, "event_id": eid, "content": c}]}}}}}

    async def files():
        async with AsyncSessionLocal() as db:
            tks = (await db.execute(select(HelpdeskTicket).where(HelpdeskTicket.customer_id == duka_id))).scalars().all()
            return tks, (await db.execute(select(TicketAttachment).where(TicketAttachment.ticket_id.in_([t.id for t in tks])))).scalars().all()
    batches.append(image("$p1", "leak1", caption="POVU Safi bottle cap leaking"))
    await ca.sync_once()
    assert said()[-1].startswith('Naweza kufungua tiketi ya msaada kwa ajili yako: "POVU Safi bottle cap leaking"')
    assert (await files()) == ([], []) and len(list(tmp_path.iterdir())) == 1   # stored and scanned, no ticket yet
    batches.append(batch("b3", (mx, "$e5", "ndiyo")))
    await ca.sync_once()
    tks, atts = await files()
    assert len(tks) == 1 and tks[0].subject == "POVU Safi bottle cap leaking" and len(atts) == 1
    assert atts[0].from_customer and atts[0].mime_type == "image/png" and atts[0].scan_status == "NOT_SCANNED"   # quarantined until scanned
    # a later photo goes onto that ticket; a type the ERP does not take is refused and nothing is stored
    batches.append(image("$p2", "leak2"))
    await ca.sync_once()
    assert said()[-1] == f"Asante, picha yako imeongezwa kwenye tiketi {tks[0].ticket_no}." and len((await files())[1]) == 2
    batches.append(image("$p3", "leak3", mime="image/gif"))
    await ca.sync_once()
    assert said()[-1].startswith("Sikuweza kupokea picha hiyo") and len((await files())[1]) == 2 and len(list(tmp_path.iterdir())) == 2

    # money requests are refused and the chat goes to a person (CRM inbox); the staff reply comes back into the room
    batches.append(batch("b4", (mx, "$e6", "nataka refund ya pesa yangu")))
    await ca.sync_once()
    async with AsyncSessionLocal() as db:
        row = await db.get(ConnectAssistantRoom, room)
        sess = await db.get(CRMChatSession, row.crm_session_id)
        assert sess.status == "WAITING" and sess.portal_account_id is not None
        # handed to the customer's route sales rep, who is told in the ERP
        from app.models.notifications import Notification
        assert sess.assignee_id == rep_uid
        note = (await db.execute(select(Notification).where(Notification.user_id == str(rep_uid)))).scalar_one()
        assert note.reference_id == str(sess.id) and f"Duka Bora {s}" in note.title
        msg = await chat.agent_says(db, sess, "Habari Amina, nitakusaidia sasa.", None)
        await db.commit()
        await ca.forward_agent_reply(db, sess, msg, "Baraka Mwangi")
    assert said()[-1] == "Baraka Mwangi (POVU): Habari Amina, nitakusaidia sasa."
    n = len(said())
    batches.append(batch("b5", (mx, "$e7", "asante")))   # waiting for a person: the bot stays quiet, the message is in the CRM chat
    await ca.sync_once()
    assert len(said()) == n

    # worker health on /health: ok after a recent pass, stale when the worker stopped (no data, no secrets in the answer)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        h = (await c.get("/health")).json()["connect_assistant"]
        assert h["status"] == "ok" and h["last_pass_age_s"] <= ca.HEALTHY_AGE_S
        async with AsyncSessionLocal() as db:
            (await db.get(ConnectSyncState, "assistant")).updated_at -= timedelta(minutes=10)
            await db.commit()
        assert (await c.get("/health")).json()["connect_assistant"]["status"] == "stale"
