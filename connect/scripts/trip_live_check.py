"""Live M54.S01.T004 check: trip rooms (dispatcher + driver per open delivery trip) against the running POVU CONNECT Synapse.
Needs CONNECT_ADMIN_URL/TOKEN (connect/scripts/connector.sh) and DATABASE_URL of a disposable ERP database; synthetic POVU data, prints no
secret. The driver is a temporary synthetic CONNECT account (linked like an SSO sign-in), erased at the end."""
import asyncio
import os
import uuid
from datetime import date
from urllib.parse import quote

import httpx

ISS = "http://localhost:8180/realms/povu"
DOM = "connect.povu-demo.test"
DISPATCHER = "@povu-test-buyer:" + DOM          # existing SSO-linked CONNECT account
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
    from app.models.delivery import DeliveryTrip, TripStatus
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.user import User
    from app.services import connect_directory as cd

    s = uuid.uuid4().hex[:8]
    driver, driver_sub = f"@povu-driver-{s}:{DOM}", f"povu-driver-{uuid.uuid4()}"
    rid = None
    async with httpx.AsyncClient(timeout=20) as c:
        try:
            ext = (await admin(c, "GET", "/_synapse/admin/v2/users/" + quote(DISPATCHER, safe="")))["external_ids"]
            disp_sub = next(e["external_id"] for e in ext if e["auth_provider"] == "oidc-povu")
            await admin(c, "PUT", "/_synapse/admin/v2/users/" + quote(driver, safe=""),
                        {"displayname": "POVU driver Juma", "external_ids": [{"auth_provider": "oidc-povu", "external_id": driver_sub}]})
            async with AsyncSessionLocal() as db:
                co = Company(name=f"POVU Live Trips {s}", short_code=f"LT{s[:6]}")
                db.add(co)
                await db.flush()
                ids = {}
                for k, sub in (("disp", disp_sub), ("drv", driver_sub)):
                    u = User(email=f"{k}-{s}@povu-demo.example.com", username=f"{k}{s}", full_name=f"POVU {k}", hashed_password="x", is_active=True)
                    db.add(u)
                    await db.flush()
                    db.add_all([IdentityLink(user_id=u.id, issuer=ISS, subject=sub), UserCompanyAccess(user_id=u.id, company_id=co.id)])
                    ids[k] = u.id
                await db.commit()
                cid = co.id
            with company_context(cid):
                async with AsyncSessionLocal() as db:
                    trip = DeliveryTrip(trip_no=f"TL-{s}", trip_date=date.today(), driver_user_id=ids["drv"], created_by_id=ids["disp"])
                    db.add(trip)
                    await db.commit()
                    trip_id = trip.id

            out = await cd.sync_trip_rooms()
            check(f"trip reconciler ran without errors ({out.get(cid)})", isinstance(out.get(cid), dict) and "failed" not in out[cid])
            async with AsyncSessionLocal() as db:
                rid = (await db.execute(select(ConnectRoom.room_id).where(ConnectRoom.company_id == cid,
                                                                          ConnectRoom.scope_type == cd.TRIP_ROOM))).scalar_one_or_none()
            check("trip room recorded", rid is not None)

            async def state():
                st = (await admin(c, "GET", f"/_synapse/admin/v1/rooms/{quote(rid, safe='')}/state"))["state"]
                return ({e["state_key"]: e["content"].get("membership") for e in st if e["type"] == "m.room.member"},
                        next(e["content"] for e in st if e["type"] == "m.room.power_levels"),
                        next((e["content"].get("name") for e in st if e["type"] == "m.room.name"), None))
            m, pl, name = await state()
            check("dispatcher and driver invited", m.get(DISPATCHER) in ("invite", "join") and m.get(driver) in ("invite", "join"))
            check("dispatcher moderates, driver does not", pl["users"].get(DISPATCHER) == 50 and driver not in pl["users"])
            check("room named after the trip", name == f"Trip TL-{s} · {date.today()}")
            again = await cd.sync_trip_rooms()
            check("second pass changes nothing", again.get(cid) == {"created": 0, "invited": 0, "removed": 0, "power": 0})

            with company_context(cid):
                async with AsyncSessionLocal() as db:
                    (await db.get(DeliveryTrip, trip_id)).status = TripStatus.COMPLETED
                    await db.commit()
            await cd.sync_trip_rooms()
            m, _, _ = await state()
            check("trip completed: both removed", m.get(DISPATCHER) in ("leave", None) and m.get(driver) in ("leave", None))
            async with AsyncSessionLocal() as db:
                gone = (await db.execute(select(ConnectRoom).where(ConnectRoom.room_id == rid))).scalar_one_or_none() is None
            check("room forgotten by the ERP", gone)
        finally:   # tidy the live stack
            if rid:
                await admin(c, "DELETE", f"/_synapse/admin/v2/rooms/{quote(rid, safe='')}", {"purge": True})
            await admin(c, "POST", "/_synapse/admin/v1/deactivate/" + quote(driver, safe=""), {"erase": True})
    await engine.dispose()
    print("ALL PASS" if ok else "SOME FAILED")


asyncio.run(main())
