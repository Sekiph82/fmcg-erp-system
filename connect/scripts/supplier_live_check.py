"""Live M54.S02.T001 supplier check against the running POVU CONNECT Synapse: a supplier contact signs in with the ERP's phone code (ERP
app in-process, SMS captured) and Synapse's JWT login (@s-<id>), the supplier room gets procurement staff (approver = moderator) and the
contact, a purchase order sent to the supplier arrives in that room and the contact reads it with their own token, suspending the
supplier account removes them and closes their CONNECT account. Needs CONNECT_ADMIN_URL/TOKEN and CONNECT_JWT_SECRET (connect/.local/.env)
and DATABASE_URL of a disposable ERP database; synthetic POVU data; prints no secret. Rooms purged and the test account erased afterwards."""
import asyncio
import os
import secrets
import uuid
from datetime import date, timedelta
from urllib.parse import quote

import httpx

ISS = "http://localhost:8180/realms/povu"
DOM = "connect.povu-demo.test"
STAFF = "@povu-test-buyer:" + DOM
ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


async def main():
    from sqlalchemy import select
    from app.core.config import settings
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal, engine
    from app.main import app
    from app.models.company import Company, UserCompanyAccess
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.master import Supplier
    from app.models.procurement import POStatus, PurchaseOrder
    from app.models.role import Permission, Role
    from app.models.supplier_portal import SPAccount, SPAccountStatus, SPUser, SPUserRole
    from app.models.user import User
    from app.services import connect_directory as cd, connect_partner_events as pe, sms_sender

    base, tok = os.environ["CONNECT_ADMIN_URL"].rstrip("/"), os.environ["CONNECT_ADMIN_TOKEN"]
    settings.CONNECT_JWT_SECRET = os.environ["CONNECT_JWT_SECRET"]
    sent = []

    async def fake_sms(to, code):
        sent.append(code)
    sms_sender.send_otp_sms = fake_sms
    pe.install_hook()
    s = uuid.uuid4().hex[:8]
    phone = "07" + "".join(str(secrets.randbelow(10)) for _ in range(8))
    rooms, mx = [], None
    async with httpx.AsyncClient(timeout=20) as c:
        async def call(method, path, body=None, token=tok):
            r = await c.request(method, base + path, json=body, headers={"Authorization": "Bearer " + token})
            r.raise_for_status()
            return r.json()
        try:
            ext = (await call("GET", "/_synapse/admin/v2/users/" + quote(STAFF, safe="")))["external_ids"]
            sub = next(e["external_id"] for e in ext if e["auth_provider"] == "oidc-povu")
            async with AsyncSessionLocal() as db:
                co = Company(name=f"POVU Live S {s}", short_code=f"LS{s[:6]}")
                p = (await db.execute(select(Permission).where(Permission.code == "procurement.approve"))).scalar_one_or_none() \
                    or Permission(code="procurement.approve", name="Approve procurement", module="procurement", action="approve")
                role = Role(name=f"Procurement approver {s}", permissions=[p])
                db.add_all([co, role])
                await db.flush()
                u = User(email=f"buyer-{s}@povu-demo.example.com", username=f"buyer{s}", full_name="POVU Test Buyer", hashed_password="x",
                         is_active=True, roles=[role])
                db.add(u)
                await db.flush()
                db.add_all([IdentityLink(user_id=u.id, issuer=ISS, subject=sub), UserCompanyAccess(user_id=u.id, company_id=co.id)])
                await db.commit()
                cid = co.id
            with company_context(cid):
                async with AsyncSessionLocal() as db:
                    sup = Supplier(code=f"SUP-LIVE-{s}", name=f"POVU Packaging Live {s}")
                    db.add(sup)
                    await db.flush()
                    acc = SPAccount(supplier_id=sup.id, portal_status=SPAccountStatus.ACTIVE, preferred_language="en")
                    db.add(acc)
                    await db.flush()
                    contact = SPUser(account_id=acc.id, full_name=f"Juma Packaging {s}", email=f"juma-{s}@povu-demo.example.com",
                                     phone=phone, role_type=SPUserRole.SALES)
                    db.add(contact)
                    await db.commit()
                    acc_id, sup_id, contact_id = acc.id, sup.id, contact.id

            # phone sign-in: ERP code -> ERP-signed JWT -> Synapse JWT login as @s-<id>
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp") as erp:
                r = await erp.post("/api/v1/supplier-self/connect/otp/start", json={"phone": phone})
                check("supplier code requested (202) and sent to the number on record", r.status_code == 202 and len(sent) == 1)
                r = await erp.post("/api/v1/supplier-self/connect/otp/verify", json={"phone": phone, "code": sent[0]})
                check("right code gives a CONNECT login", r.status_code == 200 and r.json().get("login_token"))
            login = (await c.post(base + "/_matrix/client/v3/login", json={"type": "org.matrix.login.jwt", "token": r.json()["login_token"]})).json()
            mx, stok = login.get("user_id"), login.get("access_token")
            check("Synapse accepts the ERP login as the supplier contact", mx == f"@s-{contact_id.hex}:{DOM}")

            out = await cd.sync_supplier_rooms()
            check(f"supplier room reconciler ran ({out.get(cid)})", isinstance(out.get(cid), dict) and not out[cid].get("failed"))
            async with AsyncSessionLocal() as db:
                rid = (await db.execute(select(ConnectRoom.room_id).where(ConnectRoom.company_id == cid,
                                                                          ConnectRoom.scope_type == cd.SUPPLIER_ROOM))).scalar_one()
            rooms.append(rid)
            st = (await call("GET", f"/_synapse/admin/v1/rooms/{quote(rid, safe='')}/state"))["state"]
            mem = {e["state_key"]: e["content"].get("membership") for e in st if e["type"] == "m.room.member"}
            pl = next(e["content"] for e in st if e["type"] == "m.room.power_levels")
            check("supplier room: procurement approver invited as moderator", mem.get(STAFF) in ("invite", "join") and pl["users"].get(STAFF) == 50)
            check("supplier room: contact invited, never moderator", mem.get(mx) in ("invite", "join") and mx not in pl.get("users", {}))
            await call("POST", f"/_matrix/client/v3/join/{quote(rid, safe='')}", {}, token=stok)

            with company_context(cid):                               # a purchase order goes out to the supplier
                async with AsyncSessionLocal() as db:
                    po = PurchaseOrder(po_no=f"PO-LIVE-{s}", supplier_id=sup_id, order_date=date.today(),
                                       expected_delivery_date=date.today() + timedelta(days=7), currency="KES")
                    db.add(po)
                    await db.commit()
                    po.status = POStatus.ORDERED
                    await db.commit()
                    await asyncio.sleep(1.0)
            msgs = await call("GET", f"/_matrix/client/v3/rooms/{quote(rid, safe='')}/messages?dir=b&limit=20", token=stok)
            bodies = [e["content"].get("body", "") for e in msgs.get("chunk", []) if e.get("type") == "m.room.message"]
            check("the contact reads the PO notice in the room with their own token",
                  any(b.startswith(f"Purchase order PO-LIVE-{s} is sent to you") for b in bodies))

            with company_context(cid):                               # supplier account suspended
                async with AsyncSessionLocal() as db:
                    (await db.get(SPAccount, acc_id)).portal_status = SPAccountStatus.SUSPENDED
                    await db.commit()
            await cd.sync_supplier_rooms()
            st = (await call("GET", f"/_synapse/admin/v1/rooms/{quote(rid, safe='')}/state"))["state"]
            mem = {e["state_key"]: e["content"].get("membership") for e in st if e["type"] == "m.room.member"}
            check("suspended supplier: contact removed from the room", mem.get(mx) == "leave")
            await cd.sync_partner_accounts()
            info = await call("GET", "/_synapse/admin/v2/users/" + quote(mx, safe=""))
            check("suspended supplier: CONNECT account closed", info.get("deactivated") is True)
        finally:
            for rid in rooms:
                await c.request("DELETE", base + f"/_synapse/admin/v2/rooms/{quote(rid, safe='')}", json={"purge": True},
                                headers={"Authorization": "Bearer " + tok})
            if mx:
                await c.post(base + f"/_synapse/admin/v1/deactivate/{quote(mx, safe='')}", json={"erase": True},
                             headers={"Authorization": "Bearer " + tok})
    await engine.dispose()
    print("ALL PASS" if ok else "SOME FAILED")


asyncio.run(main())
