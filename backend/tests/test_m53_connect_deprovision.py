"""M53.S01.T003 CONNECT offboarding reconciler against a fake Synapse admin API (needs ECO_DB=1, a disposable PostgreSQL).
Synthetic POVU data only."""
import os
from urllib.parse import unquote
from uuid import uuid4

import httpx
import pytest

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
ISS = "http://localhost:8180/realms/povu"


def _fake_synapse(accounts: dict, calls: list, fail: bool = False):
    def handle(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path, req.headers.get("authorization")))
        if fail:
            return httpx.Response(500, json={"errcode": "M_UNKNOWN"})
        parts = req.url.path.split("/")
        if req.method == "GET" and "/auth_providers/oidc-povu/users/" in req.url.path:
            sub = unquote(parts[-1])
            return httpx.Response(200, json={"user_id": accounts[sub]}) if sub in accounts else httpx.Response(404, json={"errcode": "M_NOT_FOUND"})
        if req.method == "POST" and "/_synapse/admin/v1/deactivate/" in req.url.path:
            return httpx.Response(200, json={"id_server_unbind_result": "success"})
        return httpx.Response(400)
    return httpx.MockTransport(handle)


@pytest.fixture
def connect(monkeypatch):
    from app.core import provider_http
    from app.core.config import settings
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://127.0.0.1:8009")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "test-admin-token")
    yield lambda t: provider_http.set_test_transport(t)
    provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_deactivated_erp_users_lose_connect_once_and_active_users_keep_it(connect):
    from app.db.session import AsyncSessionLocal, engine
    from app.models.ecosystem_identity import IdentityLink
    from app.models.user import User
    from app.services.connect_directory import deprovision_pending, matrix_id

    s = uuid4().hex[:8]
    subs = {k: f"{k}-{uuid4()}" for k in ("active", "left", "never")}
    accounts = {subs["active"]: f"@povu-depot-{s}:connect.povu-demo.test", subs["left"]: f"@povu-sales-{s}:connect.povu-demo.test"}
    try:
        async with AsyncSessionLocal() as db:
            for k, active in (("active", True), ("left", False), ("never", False)):
                u = User(email=f"{k}-{s}@povu-demo.example.com", username=f"{k}{s}", full_name=f"POVU {k}", hashed_password="x", is_active=active)
                db.add(u)
                await db.flush()
                db.add(IdentityLink(user_id=u.id, issuer=ISS, subject=subs[k]))
            await db.commit()

        calls = []
        connect(_fake_synapse(accounts, calls))
        assert await matrix_id(subs["active"]) == accounts[subs["active"]]
        assert await matrix_id("nobody") is None

        # Synapse down: nothing is marked, so the next pass tries again
        connect(_fake_synapse(accounts, [], fail=True))
        async with AsyncSessionLocal() as db:
            with pytest.raises(httpx.HTTPStatusError):
                await deprovision_pending(db)
            await db.rollback()

        calls.clear()
        connect(_fake_synapse(accounts, calls))
        async with AsyncSessionLocal() as db:
            done = await deprovision_pending(db)
            await db.commit()
        mine = [d for d in done if s in d]
        assert mine == [accounts[subs["left"]]]                       # only the deactivated user with a CONNECT account
        posts = [c for c in calls if c[0] == "POST"]
        assert [unquote(p[1].rsplit("/", 1)[-1]) for p in posts if s in unquote(p[1])] == [accounts[subs["left"]]]
        assert all(c[2] == "Bearer test-admin-token" for c in calls)
        async with AsyncSessionLocal() as db:
            from sqlalchemy import select
            marks = {k.subject: k.connect_deprovisioned_at for k in (await db.execute(
                select(IdentityLink).where(IdentityLink.subject.in_(list(subs.values()))))).scalars()}
        assert marks[subs["active"]] is None and marks[subs["left"]] and marks[subs["never"]]

        calls.clear()
        async with AsyncSessionLocal() as db:                         # second pass: nothing left for these users
            done = await deprovision_pending(db)
            await db.commit()
        assert not [d for d in done if s in d] and not [c for c in calls if s in unquote(c[1])]
    finally:
        await engine.dispose()


def test_not_configured_means_the_loop_stays_idle(monkeypatch):
    from app.core.config import settings
    from app.services import connect_directory
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "")
    assert connect_directory.configured() is False


class _FakeRooms:
    """Stateful fake of the Synapse client API calls the team-room reconciler makes, as the connector account."""
    ME = "@povu-erp-connector:connect.povu-demo.test"

    def __init__(self, accounts: dict):
        self.accounts, self.rooms, self.calls, self.partners, self.deactivated = accounts, {}, [], set(), set()

    def __call__(self, req: httpx.Request) -> httpx.Response:
        import json
        path, body = unquote(req.url.path), json.loads(req.content or b"{}")
        self.calls.append((req.method, path))
        if "/_synapse/admin/v1/deactivate/" in path:
            self.deactivated.add(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json={})
        if "/_synapse/admin/v2/users/" in path:                     # portal partners who signed in by phone (and reactivation)
            mx = path.rsplit("/", 1)[-1]
            if req.method == "PUT":
                if body.get("deactivated") is False:
                    self.deactivated.discard(mx)
                return httpx.Response(200, json={})
            known = mx in self.partners or mx in self.accounts.values()
            return httpx.Response(200, json={"deactivated": mx in self.deactivated}) if known else httpx.Response(404, json={})
        if "/auth_providers/oidc-povu/users/" in path:
            sub = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"user_id": self.accounts[sub]}) if sub in self.accounts else httpx.Response(404, json={})
        if path.endswith("/account/whoami"):
            return httpx.Response(200, json={"user_id": self.ME})
        if path.endswith("/createRoom"):
            if "users" in body["power_level_content_override"]:   # room version 12: the creator must not be listed
                return httpx.Response(400, json={"errcode": "M_UNKNOWN"})
            rid = f"!r{uuid4().hex[:12]}:connect.povu-demo.test"   # unique across tests sharing one DB
            self.rooms[rid] = {"spec": body, "members": {self.ME: "join"},
                               "pl": {"users_default": 0, **body["power_level_content_override"]}}
            return httpx.Response(200, json={"room_id": rid})
        rid = path.split("/rooms/")[1].split("/")[0]
        room = self.rooms.setdefault(rid, {"spec": {}, "members": {}, "pl": {"users_default": 0}})   # rooms of an earlier test
        if path.endswith("/members"):
            return httpx.Response(200, json={"chunk": [{"state_key": m, "content": {"membership": s}} for m, s in room["members"].items()]})
        if path.endswith("/invite"):
            room["members"][body["user_id"]] = "invite"
        elif path.endswith("/kick"):
            room["members"][body["user_id"]] = "leave"
        elif path.endswith("/state/m.room.power_levels"):
            if req.method == "GET":
                return httpx.Response(200, json=room["pl"])
            if self.ME in body.get("users", {}):
                return httpx.Response(400, json={"errcode": "M_UNKNOWN"})
            room["pl"] = body
        return httpx.Response(200, json={})

    def active(self, rid):
        return {m for m, s in self.rooms[rid]["members"].items() if s in ("join", "invite") and m != self.ME}


@DB
@pytest.mark.asyncio
async def test_team_rooms_follow_erp_scopes_per_company(connect):
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company, UserCompanyAccess
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.role import AccessScope
    from app.models.user import User
    from app.services.connect_directory import BUSINESS_TOPIC, sync_team_rooms

    s = uuid4().hex[:8]
    dept = f"DEPOT-{s}"
    people = {"amina": ("A", True, True), "baraka": ("A", True, False), "neema": ("B", True, False),
              "juma": ("A", False, False), "zuri": ("A", True, False)}        # juma: deactivated; zuri: never opened CONNECT
    accounts, ids = {}, {}
    try:
        async with AsyncSessionLocal() as db:
            co = {}
            for k in ("A", "B"):
                c = Company(name=f"POVU Demo {k} {s}", short_code=f"P{k}{s[:6]}")
                db.add(c)
                await db.flush()
                co[k] = c.id
            for name, (k, active, approver) in people.items():
                u = User(email=f"{name}-{s}@povu-demo.example.com", username=f"{name}{s}", full_name=f"POVU {name}", hashed_password="x", is_active=active)
                db.add(u)
                await db.flush()
                sub = f"{name}-{uuid4()}"
                db.add(IdentityLink(user_id=u.id, issuer=ISS, subject=sub))
                db.add(UserCompanyAccess(user_id=u.id, company_id=co[k]))
                db.add(AccessScope(user_id=u.id, scope_type="department", scope_id=dept, scope_name="Depot team", can_view=True, can_approve=approver))
                ids[name] = u.id
                if name != "zuri":
                    accounts[sub] = f"@{name}-{s}:connect.povu-demo.test"
            await db.commit()
        mx = {n: f"@{n}-{s}:connect.povu-demo.test" for n in people}

        fake = _FakeRooms(accounts)
        connect(httpx.MockTransport(fake))
        async with AsyncSessionLocal() as db:
            await sync_team_rooms(db)
            await db.commit()
        async with AsyncSessionLocal() as db:
            mine = {r.company_id: r.room_id for r in (await db.execute(select(ConnectRoom).where(ConnectRoom.scope_id == dept))).scalars()}
        assert set(mine) == {co["A"], co["B"]}                                  # same department code, one room per company
        ra, rb = mine[co["A"]], mine[co["B"]]
        assert fake.active(ra) == {mx["amina"], mx["baraka"]}                     # not the deactivated user, not company B
        assert fake.active(rb) == {mx["neema"]}
        spec = fake.rooms[ra]["spec"]
        assert spec["name"].endswith("Depot team") and spec["topic"] == BUSINESS_TOPIC and "m.room.encryption" not in str(spec)
        assert spec["visibility"] == "private" and spec["power_level_content_override"]["invite"] == 100
        assert fake.rooms[ra]["pl"]["users"] == {mx["amina"]: 50}
        assert fake.rooms[ra]["pl"]["events"]["org.matrix.msc3401.call.member"] == 0   # M55: every member may join a call

        async with AsyncSessionLocal() as db:                                   # Baraka leaves the team; Amina is no longer an approver
            for sc in (await db.execute(select(AccessScope).where(AccessScope.scope_id == dept))).scalars():
                if sc.user_id == ids["baraka"]:
                    sc.is_active = False
                if sc.user_id == ids["amina"]:
                    sc.can_approve = False
            await db.commit()
        async with AsyncSessionLocal() as db:
            await sync_team_rooms(db)
            await db.commit()
        assert fake.active(ra) == {mx["amina"]} and fake.rooms[ra]["members"][mx["baraka"]] == "leave"
        assert fake.rooms[ra]["pl"]["users"] == {}

        fake.calls.clear()                                                       # nothing changed: no writes, no new rooms
        async with AsyncSessionLocal() as db:
            await sync_team_rooms(db)
            await db.commit()
        assert not [c for c in fake.calls if c[0] in ("POST", "PUT") and ("createRoom" in c[1] or ra in c[1] or rb in c[1])]
        async with AsyncSessionLocal() as db:
            assert len((await db.execute(select(ConnectRoom).where(ConnectRoom.scope_id == dept))).scalars().all()) == 2
    finally:
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_team_rooms_take_role_level_scopes_and_own_rows_override_them(connect):
    from sqlalchemy import insert, select
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company, UserCompanyAccess
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.role import AccessScope, Role
    from app.models.user import User, user_role
    from app.services.connect_directory import sync_team_rooms

    s = uuid4().hex[:8]
    dept, accounts, mx = f"LINE-{s}", {}, {}
    try:
        async with AsyncSessionLocal() as db:
            c = Company(name=f"POVU Demo R {s}", short_code=f"PR{s[:6]}")
            team, leads = Role(name=f"line_team_{s}", is_active=True), Role(name=f"line_leads_{s}", is_active=True)
            db.add_all([c, team, leads])
            await db.flush()
            db.add(AccessScope(role_id=team.id, scope_type="department", scope_id=dept, scope_name="Line 2", can_view=True))
            db.add(AccessScope(role_id=leads.id, scope_type="department", scope_id=dept, scope_name="Line 2", can_view=True, can_approve=True))
            db.add(AccessScope(role_id=team.id, scope_type="department", scope_id="ALL", can_view=True))   # wildcard: never a room
            for name, roles in {"rose": [team], "kito": [team], "lela": [team, leads]}.items():
                u = User(email=f"{name}-{s}@povu-demo.example.com", username=f"{name}{s}", full_name=f"POVU {name}", hashed_password="x", is_active=True)
                db.add(u)
                await db.flush()
                sub = f"{name}-{uuid4()}"
                db.add(IdentityLink(user_id=u.id, issuer=ISS, subject=sub))
                db.add(UserCompanyAccess(user_id=u.id, company_id=c.id))
                await db.execute(insert(user_role), [{"user_id": u.id, "role_id": r.id} for r in roles])
                if name == "kito":   # own row without can_view replaces what the role gives
                    db.add(AccessScope(user_id=u.id, scope_type="department", scope_id=dept, can_view=False))
                accounts[sub] = mx[name] = f"@{name}-{s}:connect.povu-demo.test"
            await db.commit()
            team_id = team.id

        fake = _FakeRooms(accounts)
        connect(httpx.MockTransport(fake))
        async with AsyncSessionLocal() as db:
            await sync_team_rooms(db)
            await db.commit()
        async with AsyncSessionLocal() as db:
            rooms = {r.scope_id: r.room_id for r in (await db.execute(select(ConnectRoom).where(ConnectRoom.company_id == c.id))).scalars()}
        assert set(rooms) == {dept}
        rid = rooms[dept]
        assert fake.active(rid) == {mx["rose"], mx["lela"]}                    # through roles; kito's own row overrides
        assert fake.rooms[rid]["pl"]["users"] == {mx["lela"]: 50}               # approver through the leads role

        async with AsyncSessionLocal() as db:                                   # the team role is switched off
            (await db.get(Role, team_id)).is_active = False
            await db.commit()
        async with AsyncSessionLocal() as db:
            await sync_team_rooms(db)
            await db.commit()
        assert fake.active(rid) == {mx["lela"]} and fake.rooms[rid]["members"][mx["rose"]] == "leave"
    finally:
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_customer_rooms_join_the_sales_team_and_the_partners_who_signed_in(connect):
    from sqlalchemy import select
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company, UserCompanyAccess
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.role import AccessScope
    from app.models.sales import Customer, CustomerChannel
    from app.models.user import User
    from app.services.connect_directory import PORTAL_ROOM, sync_customer_rooms

    s = uuid4().hex[:8]
    team, accounts, staff = f"TEAM-{s}", {}, {}
    dom = "connect.povu-demo.test"
    try:
        async with AsyncSessionLocal() as db:
            c = Company(name=f"POVU Demo C {s}", short_code=f"PC{s[:6]}")
            db.add(c)
            await db.flush()
            for name, approver in (("rehema", False), ("musa", True)):
                u = User(email=f"{name}-{s}@povu-demo.example.com", username=f"{name}{s}", full_name=f"POVU {name}", hashed_password="x", is_active=True)
                db.add(u)
                await db.flush()
                sub = f"{name}-{uuid4()}"
                db.add_all([IdentityLink(user_id=u.id, issuer=ISS, subject=sub), UserCompanyAccess(user_id=u.id, company_id=c.id),
                            AccessScope(user_id=u.id, scope_type="sales_team", scope_id=team, can_view=True, can_approve=approver)])
                accounts[sub] = staff[name] = f"@{name}-{s}:{dom}"
            await db.commit()
            cid = c.id
        with company_context(cid):
            async with AsyncSessionLocal() as db:
                duka = Customer(code=f"DUKA-{s}", name=f"Duka Bora {s}", channel=CustomerChannel.RETAIL, currency="KES", sales_team_id=team)
                lone = Customer(code=f"LONE-{s}", name=f"No Team {s}", channel=CustomerChannel.RETAIL, currency="KES")
                db.add_all([duka, lone])
                await db.flush()
                acc = {k: PortalAccount(account_code=f"PA-{k}-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(cu.id),
                                        portal_status=PortalAccountStatus.ACTIVE) for k, cu in (("duka", duka), ("lone", lone))}
                db.add_all(acc.values())
                await db.flush()
                ppl = {}
                for name, a, active in (("wanjiru", "duka", True), ("kamau", "duka", True), ("otieno", "duka", False), ("halima", "lone", True)):
                    u = PortalUser(portal_account_id=acc[a].id, full_name=f"POVU partner {name}", email=f"{name}-{s}@povu-demo.example.com",
                                   role_type=PortalUserRole.BUYER, is_active=active)
                    db.add(u)
                    await db.flush()
                    ppl[name] = f"@p-{u.id.hex}:{dom}"
                await db.commit()
                duka_acc = acc["duka"].id

        fake = _FakeRooms(accounts)
        fake.partners = {ppl["wanjiru"], ppl["otieno"], ppl["halima"]}       # kamau never signed in to CONNECT
        connect(httpx.MockTransport(fake))
        out = await sync_customer_rooms()
        assert not [v for v in out.values() if isinstance(v, Exception)], out
        async with AsyncSessionLocal() as db:
            mine = {r.scope_id: r.room_id for r in (await db.execute(select(ConnectRoom).where(
                ConnectRoom.company_id == cid, ConnectRoom.scope_type == PORTAL_ROOM))).scalars()}
        assert set(mine) == {str(duka_acc)}                                      # no staff for the other customer: no room
        rid = mine[str(duka_acc)]
        assert fake.active(rid) == {staff["rehema"], staff["musa"], ppl["wanjiru"]}   # not the inactive or never-signed-in partner
        assert fake.rooms[rid]["pl"]["users"] == {staff["musa"]: 50}             # partners never moderate
        assert f"Duka Bora {s}" in fake.rooms[rid]["spec"]["topic"] and "can read and keep" in fake.rooms[rid]["spec"]["topic"]

        with company_context(cid):                                               # the account is suspended
            async with AsyncSessionLocal() as db:
                (await db.get(PortalAccount, duka_acc)).portal_status = PortalAccountStatus.SUSPENDED
                await db.commit()
        await sync_customer_rooms()
        assert fake.active(rid) == set() and fake.rooms[rid]["members"][ppl["wanjiru"]] == "leave"
    finally:
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_connect_accounts_close_and_reopen_with_the_erp(connect):
    from datetime import datetime, timezone
    from sqlalchemy import select
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company
    from app.models.ecosystem_identity import IdentityLink
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.user import User
    from app.services.connect_directory import reprovision_pending, sync_partner_accounts

    s, dom = uuid4().hex[:8], "connect.povu-demo.test"
    try:
        async with AsyncSessionLocal() as db:
            c = Company(name=f"POVU Demo P {s}", short_code=f"PP{s[:6]}")
            back = User(email=f"back-{s}@povu-demo.example.com", username=f"back{s}", full_name="POVU back", hashed_password="x", is_active=True)
            db.add_all([c, back])
            await db.flush()
            sub = f"back-{uuid4()}"
            db.add(IdentityLink(user_id=back.id, issuer=ISS, subject=sub, connect_deprovisioned_at=datetime.now(timezone.utc)))
            await db.commit()
            cid, back_mx = c.id, f"@back-{s}:{dom}"
        with company_context(cid):
            async with AsyncSessionLocal() as db:
                acc = PortalAccount(account_code=f"PA-P-{s}", account_type=PortalAccountType.DISTRIBUTOR, portal_status=PortalAccountStatus.ACTIVE)
                db.add(acc)
                await db.flush()
                ids = {}
                for name in ("wanjiru", "kamau"):   # kamau never signed in to CONNECT
                    u = PortalUser(portal_account_id=acc.id, full_name=f"POVU partner {name}", email=f"{name}-{s}@povu-demo.example.com",
                                   role_type=PortalUserRole.BUYER, is_active=True)
                    db.add(u)
                    await db.flush()
                    ids[name] = u.id
                await db.commit()
                acc_id = acc.id
        wan = f"@p-{ids['wanjiru'].hex}:{dom}"
        fake = _FakeRooms({sub: back_mx})
        fake.partners, fake.deactivated = {wan}, {back_mx}
        connect(httpx.MockTransport(fake))

        async with AsyncSessionLocal() as db:                                    # ERP user active again -> CONNECT reopened
            assert await reprovision_pending(db) == [back_mx]
            await db.commit()
            assert (await db.execute(select(IdentityLink).where(IdentityLink.subject == sub))).scalar_one().connect_deprovisioned_at is None
        assert back_mx not in fake.deactivated

        async def flip(**kw):
            with company_context(cid):
                async with AsyncSessionLocal() as db:
                    for k, v in kw.items():
                        obj = await db.get(PortalAccount, acc_id) if k == "portal_status" else None
                        if obj is not None:
                            obj.portal_status = v
                        else:
                            for u in (await db.execute(select(PortalUser).where(PortalUser.portal_account_id == acc_id))).scalars():
                                u.is_active = v
                    await db.commit()

        async def state():
            with company_context(cid):
                async with AsyncSessionLocal() as db:
                    return {u.id: u.connect_deprovisioned_at is not None
                            for u in (await db.execute(select(PortalUser).where(PortalUser.portal_account_id == acc_id))).scalars()}

        assert (await sync_partner_accounts())[cid] == {"closed": 0, "reopened": 0}   # all active: nothing to do
        await flip(is_active=False)
        assert (await sync_partner_accounts())[cid] == {"closed": 1, "reopened": 0}   # only wanjiru has a CONNECT account
        assert wan in fake.deactivated and all((await state()).values())
        await flip(is_active=True)
        assert (await sync_partner_accounts())[cid] == {"closed": 0, "reopened": 1}
        assert wan not in fake.deactivated and not any((await state()).values())
        await flip(portal_status=PortalAccountStatus.SUSPENDED)                  # a suspended account closes its people too
        assert (await sync_partner_accounts())[cid]["closed"] == 1 and wan in fake.deactivated
    finally:
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_trip_rooms_join_dispatcher_and_driver_while_the_trip_is_open(connect):
    """M54.S01.T004: one CONNECT room per open delivery trip with its dispatcher (moderator) and driver; emptied and forgotten when done."""
    from datetime import date
    from sqlalchemy import select
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company, UserCompanyAccess
    from app.models.delivery import DeliveryTrip, TripStatus
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.user import User
    from app.services.connect_directory import TRIP_ROOM, sync_trip_rooms

    s = uuid4().hex[:8]
    dom, accounts, mx, uid = "connect.povu-demo.test", {}, {}, {}
    try:
        async with AsyncSessionLocal() as db:
            c = Company(name=f"POVU Demo T {s}", short_code=f"PT{s[:6]}")
            db.add(c)
            await db.flush()
            for name, linked in (("neema", True), ("juma", True), ("kibet", False)):
                u = User(email=f"{name}-{s}@povu-demo.example.com", username=f"{name}{s}", full_name=f"POVU {name}", hashed_password="x", is_active=True)
                db.add(u)
                await db.flush()
                db.add(UserCompanyAccess(user_id=u.id, company_id=c.id))
                if linked:
                    sub = f"{name}-{uuid4()}"
                    db.add(IdentityLink(user_id=u.id, issuer=ISS, subject=sub))
                    accounts[sub] = mx[name] = f"@{name}-{s}:{dom}"
                uid[name] = u.id
            await db.commit()
            cid = c.id
        with company_context(cid):
            async with AsyncSessionLocal() as db:
                trip = DeliveryTrip(trip_no=f"TR-{s}", trip_date=date.today(), driver_user_id=uid["juma"], created_by_id=uid["neema"])
                unlinked = DeliveryTrip(trip_no=f"TU-{s}", trip_date=date.today(), driver_user_id=uid["kibet"], created_by_id=uid["neema"])
                db.add_all([trip, unlinked])
                await db.commit()
                trip_id = trip.id

        fake = _FakeRooms(accounts)
        connect(httpx.MockTransport(fake))
        out = await sync_trip_rooms()
        assert not [v for v in out.values() if isinstance(v, Exception)], out
        async with AsyncSessionLocal() as db:
            mine = {r.scope_id: r.room_id for r in (await db.execute(select(ConnectRoom).where(
                ConnectRoom.company_id == cid, ConnectRoom.scope_type == TRIP_ROOM))).scalars()}
        assert set(mine) == {str(trip_id)}                                       # the driver without CONNECT gets no room
        rid = mine[str(trip_id)]
        assert fake.active(rid) == {mx["neema"], mx["juma"]}
        assert fake.rooms[rid]["pl"]["users"] == {mx["neema"]: 50}               # the dispatcher moderates, the driver does not
        assert fake.rooms[rid]["spec"]["name"] == f"Trip TR-{s} · {date.today()}" and "can read and keep" in fake.rooms[rid]["spec"]["topic"]
        await sync_trip_rooms()
        assert sum(1 for m, p in fake.calls if m == "POST" and p.endswith("/createRoom")) == 1   # second pass: nothing new

        with company_context(cid):                                               # trip done: people out, room forgotten
            async with AsyncSessionLocal() as db:
                (await db.get(DeliveryTrip, trip_id)).status = TripStatus.COMPLETED
                await db.commit()
        await sync_trip_rooms()
        assert fake.active(rid) == set()
        async with AsyncSessionLocal() as db:
            assert (await db.execute(select(ConnectRoom).where(ConnectRoom.room_id == rid))).scalar_one_or_none() is None
    finally:
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_supplier_rooms_join_procurement_staff_and_signed_in_contacts(connect):   # M54.S02.T001
    from sqlalchemy import select
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company, UserCompanyAccess
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.master import Supplier
    from app.models.role import Permission, Role
    from app.models.supplier_portal import SPAccount, SPAccountStatus, SPUser, SPUserRole
    from app.models.user import User
    from app.services.connect_directory import SUPPLIER_ROOM, sync_partner_accounts, sync_supplier_rooms

    s, dom = uuid4().hex[:8], "connect.povu-demo.test"
    accounts, staff = {}, {}
    try:
        async with AsyncSessionLocal() as db:
            async def perm(code):
                p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
                return p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".")[1])
            roles = {k: Role(name=f"{k} {s}", permissions=[await perm(code)])
                     for k, code in (("buyer", "procurement.edit"), ("boss", "procurement.approve"), ("seller", "sales.edit"))}
            c = Company(name=f"POVU Demo S {s}", short_code=f"PS{s[:6]}")
            db.add_all([c, *roles.values()])
            await db.flush()
            for name in roles:
                u = User(email=f"{name}-{s}@povu-demo.example.com", username=f"{name}{s}", full_name=f"POVU {name}", hashed_password="x",
                         is_active=True, roles=[roles[name]])
                db.add(u)
                await db.flush()
                sub = f"{name}-{uuid4()}"
                db.add_all([IdentityLink(user_id=u.id, issuer=ISS, subject=sub), UserCompanyAccess(user_id=u.id, company_id=c.id)])
                accounts[sub] = staff[name] = f"@{name}-{s}:{dom}"
            await db.commit()
            cid = c.id
        with company_context(cid):
            async with AsyncSessionLocal() as db:
                sup = Supplier(code=f"SUP-{s}", name=f"POVU Packaging {s}")
                db.add(sup)
                await db.flush()
                acc = SPAccount(supplier_id=sup.id, portal_status=SPAccountStatus.ACTIVE)
                db.add(acc)
                await db.flush()
                ppl = {}
                for name, active in (("juma", True), ("neema", True), ("old", False)):
                    u = SPUser(account_id=acc.id, full_name=f"POVU supplier {name}", email=f"{name}-{s}@povu-demo.example.com",
                               role_type=SPUserRole.SALES, is_active=active)
                    db.add(u)
                    await db.flush()
                    ppl[name] = f"@s-{u.id.hex}:{dom}"
                await db.commit()
                acc_id = acc.id

        fake = _FakeRooms(accounts)
        fake.partners = {ppl["juma"], ppl["old"]}                                # neema never signed in to CONNECT
        connect(httpx.MockTransport(fake))
        out = await sync_supplier_rooms()
        assert not [v for v in out.values() if isinstance(v, Exception)], out
        async with AsyncSessionLocal() as db:
            mine = {r.scope_id: r.room_id for r in (await db.execute(select(ConnectRoom).where(
                ConnectRoom.company_id == cid, ConnectRoom.scope_type == SUPPLIER_ROOM))).scalars()}
        rid = mine[str(acc_id)]
        assert fake.active(rid) == {staff["buyer"], staff["boss"], ppl["juma"]}  # no sales-only staff, no inactive / unsigned contact
        assert fake.rooms[rid]["pl"]["users"] == {staff["boss"]: 50}             # approvers moderate, suppliers never
        assert f"POVU Packaging {s}" in fake.rooms[rid]["spec"]["name"] and "can read and keep" in fake.rooms[rid]["spec"]["topic"]

        with company_context(cid):                                               # supplier account suspended
            async with AsyncSessionLocal() as db:
                (await db.get(SPAccount, acc_id)).portal_status = SPAccountStatus.SUSPENDED
                await db.commit()
        await sync_supplier_rooms()
        assert fake.active(rid) == set() and fake.rooms[rid]["members"][ppl["juma"]] == "leave"
        assert (await sync_partner_accounts())[cid]["closed"] == 2                  # CONNECT closed too: juma (account suspended)
        assert {ppl["juma"], ppl["old"]} <= fake.deactivated                     # and the inactive contact; neema has no account
    finally:
        await engine.dispose()
