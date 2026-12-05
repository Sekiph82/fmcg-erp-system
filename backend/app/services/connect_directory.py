"""M53.S01.T003: ERP accounts and POVU CONNECT (Matrix) accounts without duplicate identities.

One person, one identity: the company identity provider's subject (`sub`). The ERP links it to an ERP user (IdentityLink), and
Synapse keys the CONNECT account to the same subject (OIDC provider CONNECT_IDP_ID, user_external_ids). So the mapping ERP user ->
Matrix ID is looked up, never copied: `matrix_id(sub)` asks Synapse's admin API.

Offboarding: an ERP user who is deactivated (any path: users API, portal, imports) loses CONNECT too. The reconciler finds inactive
users whose links are not yet done, deactivates the CONNECT account (Synapse logs out every device, removes the account from its
rooms, keeps messages; erase=false), and marks the link. It runs on every pass until Synapse confirms, so a Synapse outage delays
offboarding but never skips it. Disabling the person at the identity provider stays with the IdP administrator.
"""
from __future__ import annotations

import asyncio
import logging

import httpx
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote

from sqlalchemy import select

from app.core.config import settings

log = logging.getLogger(__name__)


def configured() -> bool:
    return bool(settings.CONNECT_ADMIN_URL and settings.CONNECT_ADMIN_TOKEN)


async def _admin(method: str, path: str, body: Optional[dict] = None):
    from app.core.provider_http import provider_client
    base = settings.CONNECT_ADMIN_URL.rstrip("/")
    async with provider_client(timeout=15, allow_endpoint=base, allow_plain_http=True) as c:
        return await c.request(method, base + path, json=body, headers={"Authorization": f"Bearer {settings.CONNECT_ADMIN_TOKEN}"})


async def matrix_id(subject: str) -> Optional[str]:
    """The CONNECT (Matrix) account of an identity-provider subject, or None if that person never signed in to CONNECT."""
    r = await _admin("GET", f"/_synapse/admin/v1/auth_providers/{quote(settings.CONNECT_IDP_ID, safe='')}/users/{quote(subject, safe='')}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()["user_id"]


async def deprovision_pending(db) -> list[str]:
    """Deactivate the CONNECT accounts of deactivated ERP users; returns the Matrix IDs done in this pass."""
    from app.models.ecosystem_identity import IdentityLink
    from app.models.user import User
    links = (await db.execute(select(IdentityLink).join(User, User.id == IdentityLink.user_id).where(
        User.is_active.is_(False), IdentityLink.connect_deprovisioned_at.is_(None))
        .with_for_update(of=IdentityLink, skip_locked=True))).scalars().all()   # several workers: each link claimed by one
    done = []
    for link in links:
        mxid = await matrix_id(link.subject)
        if mxid:
            await _set_deactivated(mxid, True)
            done.append(mxid)
        link.connect_deprovisioned_at = datetime.now(timezone.utc)   # also when there was no CONNECT account to close
        await db.flush()
    return done


async def _set_deactivated(mx: str, deactivated: bool) -> None:
    if deactivated:
        r = await _admin("POST", f"/_synapse/admin/v1/deactivate/{quote(mx, safe='')}", {"erase": False})
    else:   # Synapse keeps the IdP / JWT link on deactivation, so the person signs in as before; rooms re-invite on the next pass
        r = await _admin("PUT", f"/_synapse/admin/v2/users/{quote(mx, safe='')}", {"deactivated": False})
    r.raise_for_status()


async def end_partner_sessions(portal_user_id) -> int:
    """Sign a partner (portal user) out of every CONNECT device, e.g. after staff changed their phone number; returns devices ended."""
    from app.api.v1.endpoints.portal_self import connect_localpart
    domain = (await _client("GET", "/account/whoami"))["user_id"].split(":", 1)[1]
    base = f"/_synapse/admin/v2/users/{quote(f'@{connect_localpart(portal_user_id)}:{domain}', safe='')}"
    r = await _admin("GET", base + "/devices")
    if r.status_code == 404:   # never signed in to CONNECT
        return 0
    r.raise_for_status()
    ids = [d["device_id"] for d in r.json().get("devices", [])]
    if ids:
        (await _admin("POST", base + "/delete_devices", {"devices": ids})).raise_for_status()
    return len(ids)


async def reprovision_pending(db) -> list[str]:
    """Reactivate the CONNECT accounts of ERP users who are active again; returns the Matrix IDs done in this pass."""
    from app.models.ecosystem_identity import IdentityLink
    from app.models.user import User
    links = (await db.execute(select(IdentityLink).join(User, User.id == IdentityLink.user_id).where(
        User.is_active.is_(True), IdentityLink.connect_deprovisioned_at.is_not(None))
        .with_for_update(of=IdentityLink, skip_locked=True))).scalars().all()
    done = []
    for link in links:
        mxid = await matrix_id(link.subject)
        if mxid:
            await _set_deactivated(mxid, False)
            done.append(mxid)
        link.connect_deprovisioned_at = None
        await db.flush()
    return done


async def _sync_partner_accounts_here(domain: str) -> dict:
    """Partners (portal users) of the current company: CONNECT closed while the person or their account is not active, reopened after."""
    from sqlalchemy import literal_column
    from app.api.v1.endpoints.portal_self import connect_localpart
    from app.core.tenant_context import current_company_id
    from app.db.session import AsyncSessionLocal
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalUser
    cid, n = current_company_id.get(), {"closed": 0, "reopened": 0}
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(PortalUser, PortalAccount.portal_status).join(PortalAccount, PortalAccount.id == PortalUser.portal_account_id)
                                 .where(literal_column("portal_users.company_id") == cid)
                                 .with_for_update(of=PortalUser, skip_locked=True))).all()
        for user, status in rows:
            live = bool(user.is_active) and status == PortalAccountStatus.ACTIVE
            if live == (user.connect_deprovisioned_at is None):
                continue
            mx = f"@{connect_localpart(user.id)}:{domain}"
            r = await _admin("GET", f"/_synapse/admin/v2/users/{quote(mx, safe='')}")
            if r.status_code not in (200, 404):
                r.raise_for_status()
            if r.status_code == 200 and bool(r.json().get("deactivated")) == live:
                await _set_deactivated(mx, not live)
                n["reopened" if live else "closed"] += 1
            user.connect_deprovisioned_at = None if live else datetime.now(timezone.utc)
            await db.flush()
        await db.commit()
        await _sync_supplier_accounts(db, cid, domain, n)
    return n


async def _sync_supplier_accounts(db, cid, domain: str, n: dict) -> None:
    """Supplier contacts (M54.S02.T001, @s-<sp user id>): same rule as partners, against the supplier account's status."""
    from sqlalchemy import literal_column
    from app.api.v1.endpoints.supplier_self import connect_localpart as s_localpart
    from app.models.supplier_portal import SPAccount, SPAccountStatus, SPUser
    rows = (await db.execute(select(SPUser, SPAccount.portal_status).join(SPAccount, SPAccount.id == SPUser.account_id)
                             .where(literal_column("sp_users.company_id") == cid)
                             .with_for_update(of=SPUser, skip_locked=True))).all()
    for user, status in rows:
        live = bool(user.is_active) and status == SPAccountStatus.ACTIVE
        if live == (user.connect_deprovisioned_at is None):
            continue
        mx = f"@{s_localpart(user.id)}:{domain}"
        r = await _admin("GET", f"/_synapse/admin/v2/users/{quote(mx, safe='')}")
        if r.status_code not in (200, 404):
            r.raise_for_status()
        if r.status_code == 200 and bool(r.json().get("deactivated")) == live:
            await _set_deactivated(mx, not live)
            n["reopened" if live else "closed"] += 1
        user.connect_deprovisioned_at = None if live else datetime.now(timezone.utc)
        await db.flush()
    await db.commit()


async def sync_partner_accounts() -> dict:
    from app.core.tenant_context import for_each_company
    domain = (await _client("GET", "/account/whoami"))["user_id"].split(":", 1)[1]
    return await for_each_company(_sync_partner_accounts_here, domain)


async def run_connect_deprovision(interval: float = 60) -> None:
    """Background loop (app.worker): offboarding reconciler. Does nothing until CONNECT_ADMIN_URL/TOKEN are set."""
    from app.db.session import AsyncSessionLocal
    while True:
        if configured():
            try:
                async with AsyncSessionLocal() as db:
                    done = await deprovision_pending(db)
                    back = await reprovision_pending(db)
                    await db.commit()
                if done or back:
                    log.info("CONNECT accounts of ERP users: %d deactivated, %d reactivated", len(done), len(back))
                for cid, c in (await sync_partner_accounts()).items():
                    if isinstance(c, dict) and any(c.values()):
                        log.info("CONNECT partner accounts for company %s: %s", cid, c)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("CONNECT offboarding pass failed; retrying next pass")
        await asyncio.sleep(interval)


# ── Team rooms: one CONNECT business room per ERP access scope per company ──────────────────────────────────────────────────────────────────
# The ERP is the authority. A person is in the room of a department / sales region / sales team / branch / warehouse while they are an
# active ERP user who holds that scope with can_view (own AccessScope row, or through an active role; an own row overrides the role's)
# and has access to that company; scopes with can_approve
# make them a moderator (power 50). The connector account (whose token is CONNECT_ADMIN_TOKEN) creates and owns the room (top power) and alone
# invites/removes, so company A's people never land in company B's room and a person who leaves the scope is removed on the next pass.
# Rooms are business rooms (not end-to-end encrypted; the company can read and keep them), invite-only, history visible to members only.
TEAM_SCOPES = ("department", "sales_region", "sales_team", "branch", "warehouse")
BUSINESS_TOPIC = "POVU business room: the company can read and keep these messages."
CALL_EVENTS = {"org.matrix.msc3401.call.member": 0}   # M55.S01.T001: every member may join a call (MatrixRTC membership)


async def _client(method: str, path: str, body: Optional[dict] = None) -> dict:
    r = await _admin(method, "/_matrix/client/v3" + path, body)
    if r.is_error:
        log.warning("CONNECT %s %s -> %s %s", method, path.split("/")[1], r.status_code, r.text[:300])
    r.raise_for_status()
    return r.json()


async def _holders(db, scope_types) -> dict:
    """{(company_id, scope_type, scope_id): {"name": str, "members": {subject: is_moderator}}}: the ERP users holding each scope."""
    from app.models.company import Company, UserCompanyAccess
    from app.models.ecosystem_identity import IdentityLink
    from app.models.role import AccessScope, Role
    from app.models.user import User, user_role

    def held(q):   # scope rows reaching active, IdP-linked users with access to an active company
        return (q.join(IdentityLink, IdentityLink.user_id == User.id)
                .join(UserCompanyAccess, UserCompanyAccess.user_id == User.id)
                .join(Company, Company.id == UserCompanyAccess.company_id)
                .where(AccessScope.is_active.is_(True), AccessScope.scope_type.in_(scope_types), AccessScope.scope_id != "ALL",
                       User.is_active.is_(True), Company.is_active.is_(True)))
    cols = (Company.id, Company.short_code, AccessScope.scope_type, AccessScope.scope_id, AccessScope.scope_name,
            IdentityLink.subject, AccessScope.can_view, AccessScope.can_approve)
    role_rows = (await db.execute(held(select(*cols).select_from(AccessScope)
                                       .join(Role, Role.id == AccessScope.role_id).join(user_role, user_role.c.role_id == Role.id)
                                       .join(User, User.id == user_role.c.user_id).where(Role.is_active.is_(True))))).all()
    user_rows = (await db.execute(held(select(*cols).select_from(AccessScope).join(User, User.id == AccessScope.user_id)))).all()
    # Same rule as core.access_control.get_effective_scopes: role scopes merge, an active user-level row for the same scope replaces them.
    eff, names = {}, {}
    for rows, override in ((role_rows, False), (user_rows, True)):
        for cid, code, stype, sid, sname, sub, view, mod in rows:
            k = (cid, stype, sid, sub)
            old = (False, False) if override or k not in eff else eff[k]
            eff[k] = (old[0] or bool(view), old[1] or bool(mod))
            names.setdefault((cid, stype, sid), f"{code} · {sname or sid}")
    want: dict = {}
    for (cid, stype, sid, sub), (view, mod) in eff.items():
        if view:
            want.setdefault((cid, stype, sid), {"name": names[(cid, stype, sid)], "members": {}})["members"][sub] = mod
    return want


async def _desired_team_rooms(db) -> dict:
    """{(company_id, scope_type, scope_id): {"name": str, "members": {subject: is_moderator}}} from the ERP."""
    from app.models.ecosystem_identity import ConnectRoom
    want = await _holders(db, TEAM_SCOPES)
    for r in (await db.execute(select(ConnectRoom).where(ConnectRoom.scope_type.in_(TEAM_SCOPES)))).scalars():   # emptied, not deleted
        want.setdefault((r.company_id, r.scope_type, r.scope_id), {"name": None, "members": {}})
    return want


async def sync_team_rooms(db) -> dict:
    """One reconcile pass; returns counts. Serialised across workers by a transaction advisory lock."""
    from sqlalchemy import text
    from app.models.ecosystem_identity import ConnectRoom
    if not (await db.execute(text("SELECT pg_try_advisory_xact_lock(hashtext('connect-team-rooms'))"))).scalar():
        return {"skipped": 1}
    me = (await _client("GET", "/account/whoami"))["user_id"]
    rooms = {(r.company_id, r.scope_type, r.scope_id): r
             for r in (await db.execute(select(ConnectRoom).where(ConnectRoom.scope_type.in_(TEAM_SCOPES)))).scalars()}
    mxids: dict = {}
    n = {"created": 0, "invited": 0, "removed": 0, "power": 0}
    for key, spec in (await _desired_team_rooms(db)).items():
        try:
            await _sync_room(db, key, spec, rooms.get(key), me, mxids, n)
        except httpx.HTTPError:   # one room's failure must not roll back rooms already created this pass (they would be created twice)
            log.exception("CONNECT team room %s failed; retrying next pass", key[1:])
            n["failed"] = n.get("failed", 0) + 1
    return n


async def _sync_room(db, key, spec, room, me, mxids, n) -> None:
    from app.models.ecosystem_identity import ConnectRoom
    want = {}
    for sub, mod in spec["members"].items():
        if sub.startswith("@"):   # already a Matrix ID (portal partners)
            want[sub] = mod
            continue
        if sub not in mxids:
            mxids[sub] = await matrix_id(sub)
        if mxids[sub]:
            want[mxids[sub]] = mod
    if room is None:
        if not want:
            return
        rid = (await _client("POST", "/createRoom", {
            "preset": "private_chat", "visibility": "private", "name": spec["name"], "topic": spec.get("topic", BUSINESS_TOPIC),
            "initial_state": [{"type": "m.room.history_visibility", "state_key": "", "content": {"history_visibility": "shared"}},
                              {"type": "m.room.guest_access", "state_key": "", "content": {"guest_access": "forbidden"}}],
            # no "users": Synapse ranks the creator (the connector) itself; room version 12 makes the creator all-powerful and refuses it here
            "power_level_content_override": {"invite": 100, "kick": 100, "ban": 100, "redact": 50,
                                             "state_default": 100, "events_default": 0, "events": CALL_EVENTS},
        }))["room_id"]
        room = ConnectRoom(company_id=key[0], scope_type=key[1], scope_id=key[2], room_id=rid)
        db.add(room)
        await db.flush()
        n["created"] += 1
    rq = quote(room.room_id, safe="")
    have = {e["state_key"] for e in (await _client("GET", f"/rooms/{rq}/members"))["chunk"]
            if e["content"].get("membership") in ("join", "invite") and e["state_key"] != me}
    for mx in sorted(set(want) - have):
        await _client("POST", f"/rooms/{rq}/invite", {"user_id": mx})
        n["invited"] += 1
    for mx in sorted(have - set(want)):
        await _client("POST", f"/rooms/{rq}/kick", {"user_id": mx, "reason": spec.get("leave_reason", "No longer in this ERP team")})
        n["removed"] += 1
    pl = await _client("GET", f"/rooms/{rq}/state/m.room.power_levels")
    users = {**{u: p for u, p in pl.get("users", {}).items() if u == me}, **{mx: 50 for mx, mod in want.items() if mod}}
    events = {**pl.get("events", {}), **CALL_EVENTS}   # M55.S01.T001: members may join calls (rooms made before calls too)
    if pl.get("users", {}) != users or pl.get("events", {}) != events:
        await _client("PUT", f"/rooms/{rq}/state/m.room.power_levels", {**pl, "users": users, "events": events})
        n["power"] += 1


# ── Customer / distributor rooms: one business room per active portal account linked to a customer ─────────────────────────────────────
# Staff = the ERP users holding the customer's sales team scope (else its sales region), moderators those with can_approve, exactly as in
# team rooms; partners = active portal users of that account who signed in to CONNECT by phone (Matrix ID @p-<portal user id>, never a
# moderator). Created only once both sides exist; a suspended account, an inactive person or a staff member leaving the scope is removed
# on the next pass. Portal tables are per company, so the pass runs once per company (tenant_context.for_each_company).
PORTAL_ROOM = "portal_account"


async def _partner_exists(mx: str, seen: dict) -> bool:
    if mx not in seen:
        r = await _admin("GET", f"/_synapse/admin/v2/users/{quote(mx, safe='')}")
        if r.status_code not in (200, 404):
            r.raise_for_status()
        seen[mx] = r.status_code == 200 and not r.json().get("deactivated")
    return seen[mx]


async def _sync_customer_rooms_here(me: str, seen: dict) -> dict:
    from sqlalchemy import String, cast, literal_column, text
    from app.api.v1.endpoints.portal_self import connect_localpart
    from app.core.tenant_context import current_company_id
    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_identity import ConnectRoom
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalUser
    from app.models.sales import Customer
    cid, domain = current_company_id.get(), me.split(":", 1)[1]
    n = {"created": 0, "invited": 0, "removed": 0, "power": 0}
    async with AsyncSessionLocal() as db:
        if not (await db.execute(text("SELECT pg_try_advisory_xact_lock(hashtext('connect-customer-rooms:' || :c))"), {"c": str(cid)})).scalar():
            return {"skipped": 1}
        staff = await _holders(db, ("sales_team", "sales_region"))
        accounts = (await db.execute(select(PortalAccount.id, Customer.name, Customer.sales_team_id, Customer.sales_region_id)
                                     .join(Customer, cast(Customer.id, String) == PortalAccount.linked_customer_id)
                                     .where(PortalAccount.portal_status == PortalAccountStatus.ACTIVE,
                                            literal_column("portal_accounts.company_id") == cid))).all()   # also without RLS (superuser)
        people: dict = {}
        for uid, acc in (await db.execute(select(PortalUser.id, PortalUser.portal_account_id).where(
                PortalUser.is_active.is_(True), literal_column("portal_users.company_id") == cid))).all():
            mx = f"@{connect_localpart(uid)}:{domain}"
            if await _partner_exists(mx, seen):
                people.setdefault(acc, {})[mx] = False
        rooms = {r.scope_id: r for r in (await db.execute(select(ConnectRoom).where(
            ConnectRoom.company_id == cid, ConnectRoom.scope_type == PORTAL_ROOM))).scalars()}
        want: dict = {}
        for acc, name, team, region in accounts:
            holders = (staff.get((cid, "sales_team", team or "")) or staff.get((cid, "sales_region", region or "")) or {}).get("members", {})
            partners = people.get(acc, {})
            if str(acc) in rooms or (holders and partners):
                want[str(acc)] = {"name": f"{name} · POVU", "members": {**holders, **partners},
                                  "topic": f"POVU business room with {name}: the company can read and keep these messages.",
                                  "leave_reason": "No longer on this customer account"}
        for sid in rooms.keys() - want.keys():   # account suspended or unlinked: emptied, history kept
            want[sid] = {"name": None, "members": {}, "leave_reason": "No longer on this customer account"}
        for sid, spec in want.items():
            try:
                await _sync_room(db, (cid, PORTAL_ROOM, sid), spec, rooms.get(sid), me, {}, n)
            except httpx.HTTPError:
                log.exception("CONNECT customer room %s failed; retrying next pass", sid)
                n["failed"] = n.get("failed", 0) + 1
        await db.commit()
    return n


async def sync_customer_rooms() -> dict:
    """One pass over every active company; {company_id: counts or the exception}."""
    from app.core.tenant_context import for_each_company
    me = (await _client("GET", "/account/whoami"))["user_id"]
    return await for_each_company(_sync_customer_rooms_here, me, {})


# ── Supplier rooms (M54.S02.T001): one business room per active supplier portal account ───────────────────────────────────────────────────
# Staff = active, IdP-linked ERP users of the company holding procurement.edit or procurement.approve (or their _all forms) through an
# active role; approvers moderate. Supplier side = active contacts of that account who signed in to CONNECT by phone (@s-<id>), never
# moderators. Created once both sides exist; a suspended account / inactive contact / staff losing the right is removed on the next pass.
SUPPLIER_ROOM = "supplier_account"
PROCUREMENT_VIEW, PROCUREMENT_MOD = ("procurement.edit", "procurement.edit_all"), ("procurement.approve", "procurement.approve_all")


async def _procurement_staff(db, cid) -> dict:
    from app.models.company import UserCompanyAccess
    from app.models.ecosystem_identity import IdentityLink
    from app.models.role import Permission, Role, role_permission
    from app.models.user import User, user_role
    rows = (await db.execute(select(IdentityLink.subject, Permission.code).select_from(User)
                             .join(IdentityLink, IdentityLink.user_id == User.id)
                             .join(UserCompanyAccess, UserCompanyAccess.user_id == User.id)
                             .join(user_role, user_role.c.user_id == User.id).join(Role, Role.id == user_role.c.role_id)
                             .join(role_permission, role_permission.c.role_id == Role.id)
                             .join(Permission, Permission.id == role_permission.c.permission_id)
                             .where(User.is_active.is_(True), Role.is_active.is_(True), Permission.is_active.is_(True),
                                    UserCompanyAccess.company_id == cid,
                                    Permission.code.in_(PROCUREMENT_VIEW + PROCUREMENT_MOD)))).all()
    out: dict = {}
    for sub, code in rows:
        out[sub] = out.get(sub, False) or code in PROCUREMENT_MOD
    return out


async def _sync_supplier_rooms_here(me: str, seen: dict) -> dict:
    from sqlalchemy import literal_column, text
    from app.api.v1.endpoints.supplier_self import connect_localpart as s_localpart
    from app.core.tenant_context import current_company_id
    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_identity import ConnectRoom
    from app.models.master import Supplier
    from app.models.supplier_portal import SPAccount, SPAccountStatus, SPUser
    cid, domain = current_company_id.get(), me.split(":", 1)[1]
    n = {"created": 0, "invited": 0, "removed": 0, "power": 0}
    async with AsyncSessionLocal() as db:
        if not (await db.execute(text("SELECT pg_try_advisory_xact_lock(hashtext('connect-supplier-rooms:' || :c))"), {"c": str(cid)})).scalar():
            return {"skipped": 1}
        staff = await _procurement_staff(db, cid)
        accounts = (await db.execute(select(SPAccount.id, Supplier.name).join(Supplier, Supplier.id == SPAccount.supplier_id)
                                     .where(SPAccount.portal_status == SPAccountStatus.ACTIVE,
                                            literal_column("sp_accounts.company_id") == cid))).all()
        people: dict = {}
        for uid, acc in (await db.execute(select(SPUser.id, SPUser.account_id).where(
                SPUser.is_active.is_(True), literal_column("sp_users.company_id") == cid))).all():
            mx = f"@{s_localpart(uid)}:{domain}"
            if await _partner_exists(mx, seen):
                people.setdefault(acc, {})[mx] = False
        rooms = {r.scope_id: r for r in (await db.execute(select(ConnectRoom).where(
            ConnectRoom.company_id == cid, ConnectRoom.scope_type == SUPPLIER_ROOM))).scalars()}
        want: dict = {}
        for acc, name in accounts:
            contacts = people.get(acc, {})
            if str(acc) in rooms or (staff and contacts):
                want[str(acc)] = {"name": f"{name} · POVU procurement", "members": {**staff, **contacts},
                                  "topic": f"POVU business room with supplier {name}: the company can read and keep these messages.",
                                  "leave_reason": "No longer on this supplier account"}
        for sid in rooms.keys() - want.keys():
            want[sid] = {"name": None, "members": {}, "leave_reason": "No longer on this supplier account"}
        for sid, spec in want.items():
            try:
                await _sync_room(db, (cid, SUPPLIER_ROOM, sid), spec, rooms.get(sid), me, {}, n)
            except httpx.HTTPError:
                log.exception("CONNECT supplier room %s failed; retrying next pass", sid)
                n["failed"] = n.get("failed", 0) + 1
        await db.commit()
    return n


async def sync_supplier_rooms() -> dict:
    from app.core.tenant_context import for_each_company
    me = (await _client("GET", "/account/whoami"))["user_id"]
    return await for_each_company(_sync_supplier_rooms_here, me, {})


# ── Trip rooms (M54.S01.T004): one room per open delivery trip with its dispatcher (moderator) and driver ─────────────────────────────────
# Open = planned/loading/in transit, dated from yesterday on, with a driver login and a dispatcher who both signed in to CONNECT. When the
# trip is finished or cancelled (or loses its driver) the people are removed and the room is forgotten (history stays on the homeserver).
TRIP_ROOM = "delivery_trip"


async def _sync_trip_rooms_here(me: str) -> dict:
    from datetime import date, timedelta
    from sqlalchemy import literal_column, text
    from app.core.tenant_context import current_company_id
    from app.db.session import AsyncSessionLocal
    from app.models.delivery import DeliveryTrip, TripStatus
    from app.models.ecosystem_identity import ConnectRoom, IdentityLink
    cid = current_company_id.get()
    n = {"created": 0, "invited": 0, "removed": 0, "power": 0}
    async with AsyncSessionLocal() as db:
        if not (await db.execute(text("SELECT pg_try_advisory_xact_lock(hashtext('connect-trip-rooms:' || :c))"), {"c": str(cid)})).scalar():
            return {"skipped": 1}
        trips = (await db.execute(select(DeliveryTrip).where(
            DeliveryTrip.status.in_((TripStatus.PLANNED, TripStatus.LOADING, TripStatus.IN_TRANSIT)),
            DeliveryTrip.trip_date >= date.today() - timedelta(days=1), DeliveryTrip.driver_user_id.is_not(None),
            DeliveryTrip.created_by_id.is_not(None), literal_column("delivery_trips.company_id") == cid))).scalars().all()
        ids = {t.driver_user_id for t in trips} | {t.created_by_id for t in trips}
        subs = dict((await db.execute(select(IdentityLink.user_id, IdentityLink.subject).where(IdentityLink.user_id.in_(ids))))
                    .all()) if ids else {}
        rooms = {r.scope_id: r for r in (await db.execute(select(ConnectRoom).where(
            ConnectRoom.company_id == cid, ConnectRoom.scope_type == TRIP_ROOM))).scalars()}
        want: dict = {}
        for t in trips:
            members = {subs[t.created_by_id]: True} if t.created_by_id in subs else {}
            if t.driver_user_id in subs and t.driver_user_id != t.created_by_id:
                members[subs[t.driver_user_id]] = False
            if len(members) == 2 or str(t.id) in rooms:
                want[str(t.id)] = {"name": f"Trip {t.trip_no} · {t.trip_date}", "members": members, "leave_reason": "No longer on this trip",
                                   "topic": f"POVU delivery trip {t.trip_no} ({t.trip_date}): dispatcher and driver. The company can read and keep these messages."}
        done = rooms.keys() - want.keys()
        for sid in done:   # finished, cancelled or driver removed: emptied, then forgotten
            want[sid] = {"name": None, "members": {}, "leave_reason": "Trip finished"}
        for sid, spec in want.items():
            try:
                await _sync_room(db, (cid, TRIP_ROOM, sid), spec, rooms.get(sid), me, {}, n)
                if sid in done:
                    await db.delete(rooms[sid])
            except httpx.HTTPError:
                log.exception("CONNECT trip room %s failed; retrying next pass", sid)
                n["failed"] = n.get("failed", 0) + 1
        await db.commit()
    return n


async def sync_trip_rooms() -> dict:
    """One pass over every active company; {company_id: counts or the exception}."""
    from app.core.tenant_context import for_each_company
    me = (await _client("GET", "/account/whoami"))["user_id"]
    return await for_each_company(_sync_trip_rooms_here, me)


async def run_connect_team_rooms(interval: float = 300) -> None:
    """Background loop (app.worker): team and customer room membership and moderators follow the ERP. Idle until CONNECT is configured."""
    from app.db.session import AsyncSessionLocal
    while True:
        if configured():
            try:
                async with AsyncSessionLocal() as db:
                    n = await sync_team_rooms(db)
                    await db.commit()
                if any(n.values()) and "skipped" not in n:
                    log.info("CONNECT team rooms reconciled: %s", n)
                for cid, c in (await sync_customer_rooms()).items():
                    if isinstance(c, dict) and any(v for k, v in c.items() if k != "skipped"):
                        log.info("CONNECT customer rooms reconciled for company %s: %s", cid, c)
                for cid, c in (await sync_supplier_rooms()).items():
                    if isinstance(c, dict) and any(v for k, v in c.items() if k != "skipped"):
                        log.info("CONNECT supplier rooms reconciled for company %s: %s", cid, c)
                for cid, c in (await sync_trip_rooms()).items():
                    if isinstance(c, dict) and any(v for k, v in c.items() if k != "skipped"):
                        log.info("CONNECT trip rooms reconciled for company %s: %s", cid, c)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("CONNECT team room pass failed; retrying next pass")
        await asyncio.sleep(interval)
