"""Live M53.S01.T003 check: ERP reconcilers (team rooms, customer rooms, partner close/reopen) against the running POVU CONNECT Synapse.
Needs CONNECT_ADMIN_URL/TOKEN (connect/scripts/connector.sh) and DATABASE_URL of a disposable ERP database; synthetic POVU data, prints no secret."""
import asyncio
import json
import os
import uuid
from urllib.parse import quote

import httpx

ISS = "http://localhost:8180/realms/povu"
DOM = "connect.povu-demo.test"
PARTNER = uuid.UUID("4ea31844-c45d-480a-9cba-d39fdbe7962f")      # existing CONNECT partner account @p-<hex>
STAFF = "@povu-test-buyer:" + DOM
ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


async def admin(c, method, path, body=None):
    r = await c.request(method, os.environ["CONNECT_ADMIN_URL"] + path, json=body,
                        headers={"Authorization": "Bearer " + os.environ["CONNECT_ADMIN_TOKEN"]})
    r.raise_for_status()
    return r.json()


async def main():
    from sqlalchemy import select
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company, UserCompanyAccess
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.role import AccessScope
    from app.models.sales import Customer, CustomerChannel
    from app.models.user import User
    from app.services import connect_directory as cd

    s = uuid.uuid4().hex[:8]
    team = f"TEAM-LIVE-{s}"
    async with httpx.AsyncClient(timeout=20) as c:
        ext = (await admin(c, "GET", "/_synapse/admin/v2/users/" + quote(STAFF, safe="")))["external_ids"]
        sub = next(e["external_id"] for e in ext if e["auth_provider"] == "oidc-povu")
        async with AsyncSessionLocal() as db:
            co = Company(name=f"POVU Live {s}", short_code=f"PL{s[:6]}")
            db.add(co)
            await db.flush()
            u = User(email=f"live-{s}@povu-demo.example.com", username=f"live{s}", full_name="POVU Test Buyer", hashed_password="x", is_active=True)
            db.add(u)
            await db.flush()
            db.add_all([IdentityLink(user_id=u.id, issuer=ISS, subject=sub), UserCompanyAccess(user_id=u.id, company_id=co.id),
                        AccessScope(user_id=u.id, scope_type="sales_team", scope_id=team, can_view=True, can_approve=True)])
            await db.commit()
            cid, uid = co.id, u.id
        with company_context(cid):
            async with AsyncSessionLocal() as db:
                cu = Customer(code=f"DUKA-{s}", name=f"Duka Safi {s}", channel=CustomerChannel.RETAIL, currency="KES", sales_team_id=team)
                db.add(cu)
                await db.flush()
                acc = PortalAccount(account_code=f"PA-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(cu.id),
                                    portal_status=PortalAccountStatus.ACTIVE)
                db.add(acc)
                await db.flush()
                db.add(PortalUser(id=PARTNER, portal_account_id=acc.id, full_name="POVU partner Neema", email=f"neema-{s}@povu-demo.example.com",
                                  role_type=PortalUserRole.BUYER, is_active=True))
                await db.commit()
                acc_id = acc.id
        partner = f"@p-{PARTNER.hex}:{DOM}"

        async with AsyncSessionLocal() as db:
            n = await cd.sync_team_rooms(db)
            await db.commit()
        out = await cd.sync_customer_rooms()
        check(f"reconcilers ran without errors (team {n}, customer {out.get(cid)})",
              "failed" not in n and not isinstance(out.get(cid), Exception))
        async with AsyncSessionLocal() as db:
            rooms = {r.scope_type: r.room_id for r in (await db.execute(select(ConnectRoom).where(
                ConnectRoom.company_id == cid))).scalars()}
        check("team room and customer room recorded", set(rooms) == {"sales_team", cd.PORTAL_ROOM})

        async def members(rid):
            st = (await admin(c, "GET", f"/_synapse/admin/v1/rooms/{quote(rid, safe='')}/state"))["state"]
            return {e["state_key"]: e["content"].get("membership") for e in st if e["type"] == "m.room.member"}, \
                next(e["content"] for e in st if e["type"] == "m.room.power_levels")

        m, pl = await members(rooms["sales_team"])
        check("team room: staff invited, approver is moderator", m.get(STAFF) in ("invite", "join") and pl["users"].get(STAFF) == 50)
        m, pl = await members(rooms[cd.PORTAL_ROOM])
        check("customer room: staff and partner invited", m.get(STAFF) in ("invite", "join") and m.get(partner) in ("invite", "join"))
        check("customer room: partner never moderates", partner not in pl.get("users", {}))

        with company_context(cid):                                   # partner leaves the account
            async with AsyncSessionLocal() as db:
                (await db.get(PortalUser, PARTNER)).is_active = False
                await db.commit()
        await cd.sync_partner_accounts()
        info = await admin(c, "GET", "/_synapse/admin/v2/users/" + quote(partner, safe=""))
        check("inactive partner: CONNECT account closed", info["deactivated"] is True)
        await cd.sync_customer_rooms()
        m, _ = await members(rooms[cd.PORTAL_ROOM])
        check("inactive partner removed from the customer room", m.get(partner) in ("leave", None))

        with company_context(cid):                                   # back again
            async with AsyncSessionLocal() as db:
                (await db.get(PortalUser, PARTNER)).is_active = True
                await db.commit()
        await cd.sync_partner_accounts()
        info = await admin(c, "GET", "/_synapse/admin/v2/users/" + quote(partner, safe=""))
        check("reactivated partner: CONNECT account reopened", info["deactivated"] is False)
        await cd.sync_customer_rooms()
        m, _ = await members(rooms[cd.PORTAL_ROOM])
        check("reactivated partner invited back", m.get(partner) in ("invite", "join"))

        for rid in rooms.values():                                   # tidy the live stack
            await admin(c, "DELETE", f"/_synapse/admin/v2/rooms/{quote(rid, safe='')}", {"purge": True})
    await engine.dispose()
    print("ALL PASS" if ok else "SOME FAILED")


asyncio.run(main())
