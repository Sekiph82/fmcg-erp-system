"""Live M54.S02.T001 marketing check against the running POVU CONNECT Synapse: a shop partner opts in to offers in their POVU Assistant chat
(the ERP assistant worker's own /sync pass answers), a segment campaign marked for CONNECT is expanded by the ERP and the offer arrives in the
shop's business room with the opt-out line (read with the partner's own token); a shop of another segment gets nothing; after 'stop offers'
the next campaign is not posted (no_consent). Quiet hours (20:00-08:00 Nairobi) are switched off for this run so it can run at any time;
the quiet-hours path is covered by tests/test_m54_connect_offers_db.py. Needs CONNECT_ADMIN_URL/TOKEN (connect/.local/.env) and DATABASE_URL
of a disposable ERP database; synthetic POVU data; prints no secret. Rooms purged and the test accounts erased afterwards."""
import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx

DOM = "connect.povu-demo.test"
ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


async def main():
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    from app.core.security import hash_password
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company, UserCompanyAccess
    from app.models.crm import CRMEmailCampaign
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.marketing import CRMProfile, CustomerSegment, SegmentType
    from app.models.notifications import ConnectPartnerEvent
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.role import AccessScope
    from app.models.sales import Customer, CustomerChannel
    from app.models.user import User
    from app.services import connect_assistant as ca, connect_directory as cd, connect_partner_events as pe, crm_campaign_service as camps

    base, tok = os.environ["CONNECT_ADMIN_URL"].rstrip("/"), os.environ["CONNECT_ADMIN_TOKEN"]
    pe._quiet = lambda now: False
    pe.install_hook()
    s = uuid.uuid4().hex[:8]
    team = f"TEAM-OF-{s}"
    rooms, mxs = [], []
    async with httpx.AsyncClient(timeout=30) as c:
        async def call(method, path, body=None, token=tok):
            r = await c.request(method, base + path, json=body, headers={"Authorization": "Bearer " + token})
            r.raise_for_status()
            return r.json()

        async def texts(room, token):
            msgs = await call("GET", f"/_matrix/client/v3/rooms/{quote(room, safe='')}/messages?dir=b&limit=30", token=token)
            return [e["content"].get("body", "") for e in msgs.get("chunk", []) if e.get("type") == "m.room.message"]

        try:
            async with AsyncSessionLocal() as db:
                co = (await db.execute(select(Company).order_by(Company.is_default.desc(), Company.created_at).limit(1))).scalar_one()
                seg = CustomerSegment(segment_name=f"Kawangware dukas {s}", segment_type=SegmentType.RETAIL)
                other_seg = CustomerSegment(segment_name=f"Supermarkets {s}", segment_type=SegmentType.SUPERMARKET)
                db.add_all([seg, other_seg])
                await db.flush()
                users = {}
                for n, segment, name in (("duka", seg, "Amina Achieng"), ("super", other_seg, "Baraka Otieno")):
                    cust = Customer(code=f"{n.upper()}-{s}", name=f"POVU {n.title()} {s}", channel=CustomerChannel.RETAIL, currency="KES",
                                    sales_team_id=team, company_id=co.id)
                    db.add(cust)
                    await db.flush()
                    acc = PortalAccount(account_code=f"PA-{n}-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(cust.id),
                                        portal_status=PortalAccountStatus.ACTIVE, preferred_language="en")
                    db.add_all([acc, CRMProfile(customer_id=cust.id, segment_id=segment.id)])
                    await db.flush()
                    u = PortalUser(portal_account_id=acc.id, full_name=name, email=f"{n}-{s}@povu-demo.example.com",
                                   password_hash=hash_password(uuid.uuid4().hex), role_type=PortalUserRole.BUYER, is_active=True)
                    db.add(u)
                    await db.flush()
                    users[n] = (u.id, acc.id, cust.id)
                holder = User(email=f"ofteam-{s}@povu-demo.example.com", username=f"ofteam{s}", full_name="Rehema Sales Team",
                              hashed_password=hash_password(uuid.uuid4().hex), is_active=True)
                db.add(holder)
                await db.flush()
                db.add_all([UserCompanyAccess(user_id=holder.id, company_id=co.id),
                            IdentityLink(user_id=holder.id, issuer="http://localhost:8180/realms/povu", subject=f"ofteam-{uuid.uuid4()}"),
                            AccessScope(user_id=holder.id, scope_type="sales_team", scope_id=team, scope_name="Offers team", can_view=True)])
                await db.commit()   # offers off by default: consent comes from the partner only

            tokens = {}
            for n, (uid, _, _) in users.items():   # the partners' CONNECT accounts (@p-<portal user>)
                mx = f"@p-{uid.hex}:{DOM}"
                await call("PUT", f"/_synapse/admin/v2/users/{quote(mx, safe='')}", {"displayname": n})
                tokens[n] = (await call("POST", f"/_synapse/admin/v1/users/{quote(mx, safe='')}/login", {}))["access_token"]
                mxs.append(mx)
            await cd.sync_customer_rooms()
            async with AsyncSessionLocal() as db:
                biz = {n: (await db.execute(select(ConnectRoom.room_id).where(ConnectRoom.scope_type == "portal_account",
                                                                             ConnectRoom.scope_id == str(users[n][1])))).scalar_one_or_none()
                       for n in users}
            rooms += [r for r in biz.values() if r]
            check("ERP made each shop's business room", all(biz.values()))
            for n in users:
                await call("POST", f"/_matrix/client/v3/join/{quote(biz[n], safe='')}", {}, token=tokens[n])

            await ca.sync_once(0)   # the assistant worker's sync position starts now
            with company_context(co.id):   # as in the ERP request that opens the chat
                async with AsyncSessionLocal() as db:
                    u = await db.get(PortalUser, users["duka"][0], options=[selectinload(PortalUser.account)])
                    aroom = await ca.ensure_room(db, u)
            rooms.append(aroom)
            await call("POST", f"/_matrix/client/v3/join/{quote(aroom, safe='')}", {}, token=tokens["duka"])

            async def say(text):
                await call("PUT", f"/_matrix/client/v3/rooms/{quote(aroom, safe='')}/send/m.room.message/of{uuid.uuid4().hex}",
                           {"msgtype": "m.text", "body": text}, token=tokens["duka"])
                for _ in range(10):   # the worker's own /sync pass answers
                    if await ca.sync_once(2000):
                        break
                async with AsyncSessionLocal() as db:
                    return (await db.get(PortalAccount, users["duka"][1], populate_existing=True)).connect_offers

            consent = await say("Please send me offers")
            replies = await texts(aroom, tokens["duka"])
            check("partner opted in in the assistant chat (account consent on, reply in the chat)",
                  consent is True and any(b.startswith("Done: your account will receive") for b in replies))

            async def campaign(name, body):
                async with AsyncSessionLocal() as db:
                    camp = CRMEmailCampaign(name=f"{name} {s}", subject=name, body=body, segment_id=seg.id, company_id=co.id, status="SCHEDULED",
                                            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1), connect=True)
                    db.add(camp)
                    await db.commit()
                    await camps.expand_due(db)
                    await asyncio.sleep(2.0)
                    return camp.id

            c1 = await campaign("POVU Safi week", "Habari {company_name}: POVU Safi 5L, 10% off this week.")
            duka = await texts(biz["duka"], tokens["duka"])
            check("offer posted to the shop's business room, read with the partner's own token, opt-out line included",
                  any(b.startswith(f"Habari POVU Duka {s}: POVU Safi 5L, 10% off this week.") and "'stop offers'" in b for b in duka))
            check("shop of another segment gets nothing", not any("POVU Safi 5L" in b for b in await texts(biz["super"], tokens["super"])))

            consent = await say("stop offers")
            check("partner opted out in the assistant chat", consent is False)
            c2 = await campaign("POVU Fresh", "POVU Fresh 1L is back.")
            check("after opting out the next campaign is not posted",
                  not any("POVU Fresh 1L" in b for b in await texts(biz["duka"], tokens["duka"])))
            async with AsyncSessionLocal() as db:
                st = [(await db.get(ConnectPartnerEvent, f"promo:{cid}:{users['duka'][2]}")).status for cid in (c1, c2)]
            check(f"outbox: first offer sent, second no_consent ({st})", st == ["sent", "no_consent"])
        finally:
            for rid in rooms:
                await c.request("DELETE", base + f"/_synapse/admin/v2/rooms/{quote(rid, safe='')}", json={"purge": True},
                                headers={"Authorization": "Bearer " + tok})
            for mx in mxs:
                await c.post(base + f"/_synapse/admin/v1/deactivate/{quote(mx, safe='')}", json={"erase": True},
                             headers={"Authorization": "Bearer " + tok})
    await engine.dispose()
    print("ALL PASS" if ok else "SOME FAILED")


asyncio.run(main())
