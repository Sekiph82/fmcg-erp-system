"""M54.S01.T001 ERP notifications as POVU CONNECT notices, disposable PostgreSQL + an in-memory Synapse fake: exact recipient through the
identity-provider subject, one private alerts chat per person (reused, recreated after the person left), one notice per notification
(retries never post twice), no CONNECT account -> no_account, failures retried by the reconciler, and the after-commit hook path."""
from __future__ import annotations

import os
import uuid

import httpx
import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
ME = "@povu-erp-connector:connect.povu-demo.test"


class FakeSynapse:
    def __init__(self, accounts):
        self.accounts, self.direct, self.members, self.events, self.rooms, self.down = accounts, None, {}, {}, 0, False

    async def __call__(self, method, path, body=None):
        from urllib.parse import unquote
        p = unquote(path)
        r = lambda code, j=None: httpx.Response(code, json=j or {}, request=httpx.Request(method, "http://synapse" + path))  # noqa: E731
        if p.endswith("/account/whoami"):
            return r(200, {"user_id": ME})
        if "/auth_providers/" in p:
            sub = p.rsplit("/", 1)[1]
            return r(200, {"user_id": self.accounts[sub]}) if sub in self.accounts else r(404)
        if p.endswith("/account_data/m.direct"):
            if method == "PUT":
                self.direct = body
                return r(200)
            return r(200, self.direct) if self.direct is not None else r(404)
        if p.endswith("/createRoom"):
            self.rooms += 1
            rid = f"!alerts{self.rooms}:connect.povu-demo.test"
            for mx in body["invite"]:
                self.members[(rid, mx)] = "invite"
            assert body.get("is_direct", body.get("name") == "POVU Assistant") and body["preset"] == "trusted_private_chat"
            return r(200, {"room_id": rid})
        if "/state/m.room.member/" in p:
            rid, mx = p.split("/rooms/")[1].split("/state/m.room.member/")
            return r(200, {"membership": self.members[(rid, mx)]}) if (rid, mx) in self.members else r(404)
        if "/send/m.room.message/" in p:
            if self.down:
                return r(502)
            rid, txn = p.split("/rooms/")[1].split("/send/m.room.message/")
            ev = self.events.setdefault(txn, (rid, body["body"], f"$ev{len(self.events)}"))
            return r(200, {"event_id": ev[2]})
        raise AssertionError(f"unexpected {method} {p}")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_connect_notices_recipient_room_idempotency_retry_and_hook(monkeypatch):
    from sqlalchemy import select
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_identity import IdentityLink
    from app.models.notifications import ConnectNotice, Notification, NotificationType
    from app.models.user import User
    from app.services import connect_directory as cd, connect_notify as cn, web_push_service as wp

    s = uuid.uuid4().hex[:8]
    fake = FakeSynapse({f"sub-amina-{s}": "@amina:connect.povu-demo.test"})
    monkeypatch.setattr(cd, "_admin", fake)
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://synapse.invalid")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "fake")
    ntype = list(NotificationType)[0]

    async with AsyncSessionLocal() as db:
        users = {}
        for name, sub in (("amina", f"sub-amina-{s}"), ("juma", f"sub-juma-{s}"), ("neema", None)):
            u = User(email=f"{name}-{s}@povu.example", username=f"{name}{s}", full_name=name.title(), hashed_password="x")
            db.add(u)
            await db.flush()
            if sub:
                db.add(IdentityLink(user_id=u.id, issuer="http://localhost:8180/realms/povu", subject=sub))
            users[name] = u.id
        await db.commit()

        async def note(name, title):
            n = Notification(user_id=str(users[name]), title=title, message="POVU Safi dish liquid 500 ml, 40 cartons", notification_type=ntype)
            db.add(n)
            await db.commit()
            return n.notification_id

        # exact recipient: only the person with a CONNECT account gets a notice; the others are recorded as no_account
        ids = [await note("amina", f"Order SYNTH-SO-{s} dispatched"), await note("juma", "x"), await note("neema", "y")]
        assert await cn.deliver(db, ids) == {"sent": 1, "failed": 0, "no_account": 2}
        (txn, (rid, text, _)), = fake.events.items()
        assert txn == f"povu-erp-{ids[0]}" and f"SYNTH-SO-{s}" in text and "/dashboard/notification-center" in text
        assert fake.direct == {"@amina:connect.povu-demo.test": [rid]} and fake.members[(rid, "@amina:connect.povu-demo.test")] == "invite"
        rows = {r.notification_id: r for r in (await db.execute(select(ConnectNotice).where(ConnectNotice.notification_id.in_(ids)))).scalars()}
        assert rows[ids[0]].status == "sent" and rows[ids[0]].event_id and rows[ids[1]].status == rows[ids[2]].status == "no_account"

        # never twice for the same notification
        assert await cn.deliver(db, ids) == {"sent": 0, "failed": 0, "no_account": 0} and len(fake.events) == 1

        # the chat is reused while the person is in it, recreated after they left
        fake.members[(rid, "@amina:connect.povu-demo.test")] = "join"
        await cn.deliver(db, [await note("amina", "Invoice due")])
        assert fake.rooms == 1
        fake.members[(rid, "@amina:connect.povu-demo.test")] = "leave"
        await cn.deliver(db, [await note("amina", "Payment received")])
        assert fake.rooms == 2 and fake.direct["@amina:connect.povu-demo.test"][0] != rid

        # homeserver down: failed, then the reconciler sends it once it is back
        fake.down = True
        nid = await note("amina", "Approval waiting")
        assert (await cn.deliver(db, [nid]))["failed"] == 1
        fake.down = False
        assert (await cn.retry_pending(db))["sent"] == 1
        row = await db.get(ConnectNotice, nid, populate_existing=True)
        assert row.status == "sent" and row.attempts == 2 and len(fake.events) == 4

        # after-commit hook path (web push + CONNECT)
        nid = await note("amina", "Stock below minimum")
        await wp._deliver([{"user_id": str(users["amina"]), "title": "Stock below minimum", "body": "", "url": "/dashboard/notification-center",
                            "tag": str(nid), "critical": False}])
        assert (await db.get(ConnectNotice, nid, populate_existing=True)).status == "sent" and len(fake.events) == 5
