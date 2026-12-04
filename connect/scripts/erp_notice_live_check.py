"""Live M54.S01.T001 check: an ERP notification reaches the person in the running POVU CONNECT Synapse as a notice from the ERP
connector in a private "POVU ERP alerts" chat; a second delivery posts nothing. Needs CONNECT_ADMIN_URL/TOKEN and DATABASE_URL of a
disposable ERP database; synthetic POVU data, prints no secret. The test room is purged and the test session logged out at the end."""
import asyncio
import os
import uuid
from urllib.parse import quote

import httpx

STAFF = "@povu-test-buyer:connect.povu-demo.test"
ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


async def call(c, token, method, path, body=None):
    r = await c.request(method, os.environ["CONNECT_ADMIN_URL"] + path, json=body, headers={"Authorization": "Bearer " + token})
    r.raise_for_status()
    return r.json()


async def main():
    from app.db.session import AsyncSessionLocal, engine
    from app.models.ecosystem_identity import IdentityLink
    from app.models.notifications import ConnectNotice, Notification, NotificationType
    from app.models.user import User
    from app.services import connect_notify as cn

    s = uuid.uuid4().hex[:8]
    admin = os.environ["CONNECT_ADMIN_TOKEN"]
    rid = token = None
    async with httpx.AsyncClient(timeout=20) as c:
        try:
            ext = (await call(c, admin, "GET", "/_synapse/admin/v2/users/" + quote(STAFF, safe="")))["external_ids"]
            sub = next(e["external_id"] for e in ext if e["auth_provider"] == "oidc-povu")
            async with AsyncSessionLocal() as db:
                u = User(email=f"notice-{s}@povu-demo.example.com", username=f"notice{s}", full_name="POVU Test Buyer", hashed_password="x")
                db.add(u)
                await db.flush()
                db.add(IdentityLink(user_id=u.id, issuer="http://localhost:8180/realms/povu", subject=sub))
                n = Notification(user_id=str(u.id), title=f"Order SYNTH-SO-{s} dispatched", message="POVU Safi dish liquid 500 ml, 40 cartons to Duka Bora",
                                 notification_type=list(NotificationType)[0])
                db.add(n)
                await db.commit()
                nid = n.notification_id
                first = await cn.deliver(db, [nid])
                again = await cn.deliver(db, [nid])
                row = await db.get(ConnectNotice, nid, populate_existing=True)
                rid = row.room_id
            check("ERP notification sent to the person's CONNECT account", first["sent"] == 1 and row.status == "sent" and row.event_id)
            check("a second delivery of the same notification posts nothing", again == {"sent": 0, "failed": 0, "no_account": 0})
            token = (await call(c, admin, "POST", f"/_synapse/admin/v1/users/{quote(STAFF, safe='')}/login", {}))["access_token"]
            sync = await call(c, token, "GET", "/_matrix/client/v3/sync?timeout=0")
            check("the person is invited to the private alerts chat", rid in sync.get("rooms", {}).get("invite", {})
                  or rid in sync.get("rooms", {}).get("join", {}))
            await call(c, token, "POST", f"/_matrix/client/v3/join/{quote(rid, safe='')}", {})
            msgs = (await call(c, token, "GET", f"/_matrix/client/v3/rooms/{quote(rid, safe='')}/messages?dir=b&limit=10"))["chunk"]
            notices = [m for m in msgs if m["type"] == "m.room.message" and m["content"].get("msgtype") == "m.notice"]
            check("the person reads exactly one ERP notice with the order and a link to the ERP",
                  len(notices) == 1 and f"SYNTH-SO-{s}" in notices[0]["content"]["body"] and "/dashboard/notification-center" in notices[0]["content"]["body"]
                  and notices[0]["sender"].startswith("@povu-erp-connector:"))
        finally:
            if rid:
                await c.request("DELETE", os.environ["CONNECT_ADMIN_URL"] + f"/_synapse/admin/v2/rooms/{quote(rid, safe='')}",
                                json={"purge": True}, headers={"Authorization": "Bearer " + admin})
            if token:
                await c.post(os.environ["CONNECT_ADMIN_URL"] + "/_matrix/client/v3/logout", headers={"Authorization": "Bearer " + token})
    await engine.dispose()
    print("ALL PASS" if ok else "SOME FAILED")


asyncio.run(main())
