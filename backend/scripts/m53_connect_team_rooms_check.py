"""M53.S01.T003 live check (run from backend/ with DATABASE_URL on a disposable DB; local CONNECT stack up): team-room reconciler against the local Synapse (client API via the proxy), disposable ERP DB. Prints no secret.
IdP-subject -> Matrix lookup is pointed at the existing synthetic trial accounts (they are password accounts, not OIDC-linked)."""
import asyncio, os, secrets, subprocess, sys, uuid
import httpx

sys.path.insert(0, os.getcwd())
BASE = "http://localhost:8448"
HS = "connect.povu-demo.test"
tag = uuid.uuid4().hex[:6]
user, pw = f"povu-rooms-check-{tag}", secrets.token_urlsafe(24)
subprocess.run(["docker", "exec", "povu-connect-synapse-1", "register_new_matrix_user", "-c", "/data/secrets.yaml",
                "-u", user, "-p", pw, "-a", "http://localhost:8008"], check=True, capture_output=True)
tok = httpx.post(f"{BASE}/_matrix/client/v3/login", json={"type": "m.login.password", "identifier": {"type": "m.id.user", "user": user}, "password": pw}).json()["access_token"]

from app.core.config import settings
settings.CONNECT_ADMIN_URL, settings.CONNECT_ADMIN_TOKEN = BASE, tok
from app.services import connect_directory as cd

ok = True
def check(name, cond):
    global ok
    ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name)

def get(path):
    return httpx.get(BASE + "/_matrix/client/v3" + path, headers={"Authorization": f"Bearer {tok}"}).json()

async def main():
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company, UserCompanyAccess
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    from app.models.role import AccessScope
    from app.models.user import User
    mapping = {}
    async def fake_matrix_id(sub):
        return mapping.get(sub)
    cd.matrix_id = fake_matrix_id
    dept, ids = f"DEPOT-{tag}", {}
    async with AsyncSessionLocal() as db:
        co = {}
        for k in "AB":
            c = Company(name=f"POVU Demo {k} {tag}", short_code=f"L{k}{tag}"); db.add(c); await db.flush(); co[k] = c.id
        for name, k, appr in (("neema", "A", True), ("juma", "A", False), ("zuri", "B", False)):
            u = User(email=f"{name}-{tag}@povu-demo.example.com", username=f"{name}{tag}", full_name=f"POVU {name}", hashed_password="x"); db.add(u); await db.flush()
            sub = f"{name}-{uuid.uuid4()}"; mapping[sub] = f"@trial-{name}:{HS}"; ids[name] = u.id
            db.add_all([IdentityLink(user_id=u.id, issuer="http://localhost:8180/realms/povu", subject=sub), UserCompanyAccess(user_id=u.id, company_id=co[k]),
                        AccessScope(user_id=u.id, scope_type="department", scope_id=dept, scope_name="Depot team", can_view=True, can_approve=appr)])
        await db.commit()
    async with AsyncSessionLocal() as db:
        n = await cd.sync_team_rooms(db); await db.commit()
    print("pass 1:", n)
    async with AsyncSessionLocal() as db:
        rooms = {r.company_id: r.room_id for r in (await db.execute(select(ConnectRoom).where(ConnectRoom.scope_id == dept))).scalars()}
    from urllib.parse import quote
    ra, rb = quote(rooms[co["A"]], safe=""), quote(rooms[co["B"]], safe="")
    mem = lambda r: {e["state_key"]: e["content"]["membership"] for e in get(f"/rooms/{r}/members")["chunk"]}
    me = f"@{user}:{HS}"
    check("company A room: Neema and Juma invited, connector joined", mem(ra) == {me: "join", f"@trial-neema:{HS}": "invite", f"@trial-juma:{HS}": "invite"})
    check("company B room: only Zuri (same department code, other company)", mem(rb) == {me: "join", f"@trial-zuri:{HS}": "invite"})
    pl = get(f"/rooms/{ra}/state/m.room.power_levels")
    print("room version:", get(f"/rooms/{ra}/state/m.room.create").get("room_version")); check("power: connector top, approver Neema 50; only connector invites/kicks", {u: p for u, p in pl["users"].items() if u != me} == {f"@trial-neema:{HS}": 50} and pl["users"].get(me, 100) == 100 and pl["invite"] == pl["kick"] == 100)
    check("invite-only join rule", get(f"/rooms/{ra}/state/m.room.join_rules")["join_rule"] == "invite")
    check("history visible to members only (shared)", get(f"/rooms/{ra}/state/m.room.history_visibility")["history_visibility"] == "shared")
    check("business room: not end-to-end encrypted", "errcode" in get(f"/rooms/{ra}/state/m.room.encryption"))
    check("business-room topic", get(f"/rooms/{ra}/state/m.room.topic")["topic"] == cd.BUSINESS_TOPIC)
    check("room name from company code + scope name", get(f"/rooms/{ra}/state/m.room.name")["name"] == f"LA{tag} · Depot team")
    async with AsyncSessionLocal() as db:
        for sc in (await db.execute(select(AccessScope).where(AccessScope.scope_id == dept))).scalars():
            if sc.user_id == ids["juma"]: sc.is_active = False
            if sc.user_id == ids["neema"]: sc.can_approve = False
        await db.commit()
    async with AsyncSessionLocal() as db:
        n = await cd.sync_team_rooms(db); await db.commit()
    print("pass 2:", n)
    check("Juma removed after leaving the team", mem(ra).get(f"@trial-juma:{HS}") == "leave")
    check("Neema no longer moderator", get(f"/rooms/{ra}/state/m.room.power_levels")["users"].get(f"@trial-neema:{HS}") is None)
    async with AsyncSessionLocal() as db:
        n = await cd.sync_team_rooms(db); await db.commit()
    check(f"third pass changes nothing ({n})", not any(n.values()))
    await engine.dispose()
    # cleanup on the CONNECT side: remove invites, connector leaves the test rooms, then the check account is deactivated
    h = {"Authorization": f"Bearer {tok}"}
    for r, people in ((ra, ["neema"]), (rb, ["zuri"])):
        for p in people:
            httpx.post(f"{BASE}/_matrix/client/v3/rooms/{r}/kick", headers=h, json={"user_id": f"@trial-{p}:{HS}"})
        httpx.post(f"{BASE}/_matrix/client/v3/rooms/{r}/leave", headers=h, json={})
    r = httpx.post(f"{BASE}/_matrix/client/v3/account/deactivate", headers=h, json={"auth": {"type": "m.login.password", "identifier": {"type": "m.id.user", "user": user}, "password": pw}, "erase": True})
    print("check account deactivated:", r.status_code == 200)

asyncio.run(main())
sys.exit(0 if ok else 1)
