#!/usr/bin/env python
"""M52.S02.T001/T002 - idempotent synthetic persona seed (one login per staff role and per external persona).

Environment (nothing is hard-coded, nothing secret is printed):
  DATABASE_URL            target database (postgresql[+asyncpg]://...). Use a disposable DB.
  M52_PERSONA_PASSWORD    password given to every persona (required, min 10 chars)
  M52_PERSONA_TOTP_SEED   base32 TOTP secret for staff personas that must use 2FA (owner, admin, finance roles).
                          Without it those logins hit the 2FA enrolment screen at first sign-in.

Staff logins:   username m52_<role>, e-mail <role>@povu-demo.example.com  (roles from backend/app/db/seed.py ROLE_DEFINITIONS)
External:       username m52_<persona key>, e-mail <key-with-dashes>@povu-demo.example.com
                (persona list: persona_matrix.EXTERNAL_PERSONAS; ids M52.S02.T045.Pnn)
Staff-linked personas get a role-less (or tiny custom-role) login plus the record that makes the screen appear:
sales rep + route, driver trip, collector case, employee, van, company access.  Portal/supplier personas get their own realm
account.  Public/token personas have no login: the walkthrough creates their link through the staff flow.

Safe to re-run: every row is looked up by its unique key; passwords and links are re-applied.
Refuses localhost:5432 (the dev database) unless M52_ALLOW_DEV_DB=1.
All data is synthetic POVU data (home care, personal care, cleaning); addresses are povu-demo.example.com / example.com.

    DATABASE_URL=postgresql://postgres:***@127.0.0.1:25432/m52_persona_x M52_PERSONA_PASSWORD=... python backend/scripts/seed_personas.py
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))   # backend/  (app package)
sys.path.insert(0, str(HERE))          # persona_matrix

PASSWORD = os.environ.get("M52_PERSONA_PASSWORD", "")
TOTP_SEED = os.environ.get("M52_PERSONA_TOTP_SEED", "")
RAW_URL = os.environ.get("DATABASE_URL", "")


def _fail(msg: str):
    print("ERROR:", msg, file=sys.stderr)
    sys.exit(2)


if not RAW_URL:
    _fail("DATABASE_URL is required")
if len(PASSWORD) < 10:
    _fail("M52_PERSONA_PASSWORD is required (10+ characters)")
_u = urlparse(RAW_URL.replace("postgresql+asyncpg://", "postgresql://", 1))
if (_u.hostname in ("localhost", "127.0.0.1", "::1")) and (_u.port or 5432) == 5432 and os.environ.get("M52_ALLOW_DEV_DB") != "1":
    _fail("refusing the dev database on port 5432; point DATABASE_URL at a disposable DB")
DB_URL = RAW_URL if "+asyncpg" in RAW_URL else RAW_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
os.environ["DATABASE_URL"] = DB_URL
os.environ.setdefault("SEED_INITIAL_ADMIN", "false")     # we create our own logins; no default admin

from sqlalchemy import delete, func, insert, select, text    # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

import persona_matrix as pm                                    # noqa: E402
from app.core.security import hash_password                    # noqa: E402
from app.core import tenant_context as _tc                      # noqa: E402
_tc.install_pin_listener()   # same ORM company defaults as the app (own engine here)
from app.db.seed import ROLE_DEFINITIONS, seed_admin            # noqa: E402
from app.models.company import Company, CompanyUserRole, UserCompanyAccess  # noqa: E402
from app.models.delivery import DeliveryTrip, TripStatus       # noqa: E402
from app.models.dunning import DunningCase                      # noqa: E402
from app.models.field_sales import RouteStop, SalesRep, SalesRoute, VehicleType  # noqa: E402
from app.models.fleet import FleetDriver                        # noqa: E402
from app.models.hr import Employee, EmployeeStatus              # noqa: E402
from app.models.master import Supplier, Warehouse, WarehouseType  # noqa: E402
from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalOrderMode, PortalUser, PortalUserRole  # noqa: E402
from app.models.role import AccessScope, Permission, Role, role_permission  # noqa: E402
from app.models.sales import Customer, CustomerChannel          # noqa: E402
from app.models.supplier_portal import SPAccount, SPAccountStatus, SPUser, SPUserRole  # noqa: E402
from app.models.two_factor import TwoFAMethod, User2FASettings  # noqa: E402
from app.models.user import User, user_role                     # noqa: E402
from app.models.van_sales import Van                            # noqa: E402
from app.models.knowledge_base import KBArticle                # noqa: E402
from app.models.nps import NPSSurvey                           # noqa: E402
from app.services import customer_feedback_service as fb       # noqa: E402
import json                                                    # noqa: E402

PW_HASH = hash_password(PASSWORD)
TWOFA_ROLES = {"owner", "admin"}


def title(s: str) -> str:
    return s.replace("_", " ").title()


async def one(db: AsyncSession, model, **where):
    return (await db.execute(select(model).filter_by(**where))).scalars().first()


async def get_or_create(db: AsyncSession, model, keys: dict, values: dict):
    row = await one(db, model, **keys)
    if row is None:
        row = model(**keys, **values)
        db.add(row)
    else:
        for k, v in values.items():
            setattr(row, k, v)
    await db.flush()
    return row


async def upsert_user(db: AsyncSession, key: str, email: str, full_name: str, role_names: list[str]) -> User:
    u = await one(db, User, username=f"m52_{key}")
    if u is None:
        u = await one(db, User, email=email)
    if u is None:
        u = User(username=f"m52_{key}", email=email, full_name=full_name, hashed_password=PW_HASH)
        db.add(u)
    u.username, u.email, u.full_name = f"m52_{key}", email, full_name
    u.hashed_password, u.is_active, u.is_superuser, u.must_change_password = PW_HASH, True, False, False
    await db.flush()
    await db.execute(delete(user_role).where(user_role.c.user_id == u.id))
    if role_names:
        ids = (await db.execute(select(Role.id).where(Role.name.in_(role_names)))).scalars().all()
        if ids:
            # company_id NULL = the role applies in every company the persona can enter (otherwise the column default pins it to the
            # platform default company, and in the persona's own company POVU-KE it would hold no role at all)
            await db.execute(insert(user_role), [{"user_id": u.id, "role_id": rid, "company_id": None} for rid in ids])
    return u


async def set_2fa(db: AsyncSession, user: User):
    s = await one(db, User2FASettings, user_id=user.id)
    if s is None:
        s = User2FASettings(user_id=user.id, method=TwoFAMethod.TOTP)
        db.add(s)
    s.is_enabled, s.method, s.secret_key = True, TwoFAMethod.TOTP, TOTP_SEED
    await db.flush()


async def ensure_custom_role(db: AsyncSession, key: str, perms: list[str]) -> str | None:
    if not perms:
        return None
    name = f"m52_persona_{key}"
    role = await get_or_create(db, Role, {"name": name}, {"description": f"M52 synthetic least-privilege role for {key}", "is_system_role": False, "is_active": True})
    pids = (await db.execute(select(Permission.id).where(Permission.code.in_(perms)))).scalars().all()
    await db.execute(delete(role_permission).where(role_permission.c.role_id == role.id))
    if pids:
        await db.execute(insert(role_permission), [{"role_id": role.id, "permission_id": p} for p in pids])
    return name


async def fixtures(db: AsyncSession) -> dict:
    """shared POVU demo records the links point at"""
    company = await get_or_create(db, Company, {"short_code": "POVU-KE"}, {"name": "POVU Demo Kenya Ltd", "country": "Kenya", "base_currency": "KES", "is_active": True})
    global _PERSONA_COMPANY
    _PERSONA_COMPANY = company.id
    # The personas' company is NOT the default company (re-score 27, item 2): the installation's first company stays the default,
    # as in production. Seeds before 2026-12-21 made POVU-KE the default; this puts the default back once. POVU-KE is a normal
    # company: the walk backend (m52_walk_sims.py) gives every company's key overlay the simulator keys, as if typed in Provider keys.
    first = (await db.execute(text("SELECT id FROM companies ORDER BY created_at, id LIMIT 1"))).scalar()
    if first is not None and first != company.id:
        await db.execute(text("UPDATE companies SET is_default = (id = :f) WHERE is_default IS DISTINCT FROM (id = :f)"), {"f": first})
    wh = await get_or_create(db, Warehouse, {"code": "M52-WH-1"}, {"name": "POVU Demo Main Warehouse", "warehouse_type": WarehouseType.FINISHED_GOODS,
                                                                    "city": "Nairobi", "country": "Kenya", "company_id": company.id})
    shops = []
    for i, nm in enumerate(["Mama Njeri Duka", "Baraka Minimart", "Wanjiku Cleaning Supplies"], 1):
        shops.append(await get_or_create(db, Customer, {"code": f"M52-SHOP-{i:02d}"}, {
            "name": nm, "email": f"shop{i}@example.com", "phone": f"+2547000000{i:02d}", "city": "Nairobi", "country": "Kenya",
            "channel": CustomerChannel.RETAIL, "currency": "KES", "payment_terms_days": 14, "is_active": True, "company_id": company.id}))
    company_b = await get_or_create(db, Company, {"short_code": "POVU-TZ"}, {"name": "POVU Demo Tanzania Ltd", "country": "Tanzania", "base_currency": "TZS", "is_active": True})  # nobody is a member
    return {"company": company, "company_b": company_b, "warehouse": wh, "shops": shops}


SCOPES = {   # staff role -> user-level scope rows (scope_type, scope_id, name)
    "regional_sales_manager": [("sales_region", "NAIROBI-WEST", "Nairobi West sales region")],
    "scoped_finance_manager": [("company", "{company}", "POVU Demo Kenya Ltd")],
    "scoped_hr_manager": [("department", "SALES", "Sales department")],
    "shop_floor_operator": [("production_line", "M52-LINE-1", "Liquid detergent line 1")],
    "warehouse_manager": [("warehouse", "{warehouse}", "POVU Demo Main Warehouse")],
    "warehouse_operator": [("warehouse", "{warehouse}", "POVU Demo Main Warehouse")],
    "warehouse_picker": [("warehouse", "{warehouse}", "POVU Demo Main Warehouse")],
    "read_only_auditor": [("department", "M52-AUDIT", "Audit review department")],   # own_scope procurement view: a supplier shows on the dashboard only through a record in a scope the user holds (g33_audit_supplier)
    "owner": [("warehouse", "ALL", "All warehouses")],   # the inventory page shows Delete only with a warehouse scope row that has can_delete (AuthContext.canPerformInScope ignores the role's global scope); persona_matrix.py SCOPE_DELETE_GRANTED mirrors this
}
WAREHOUSE_DELETE_ROLES = {"owner"}   # every other warehouse-scoped role keeps can_delete off: flow VO-MV@warehouse_operator proves that refusal


async def seed_scopes(db: AsyncSession, user: User, role: str, fx: dict):
    await db.execute(delete(AccessScope).where(AccessScope.user_id == user.id))
    for st, sid, nm in SCOPES.get(role, []):
        sid = sid.format(company=fx["company"].id, warehouse=fx["warehouse"].id)
        db.add(AccessScope(user_id=user.id, scope_type=st, scope_id=sid, scope_name=nm, can_view=True, can_create=True, can_edit=True,
                           can_receive=st == "warehouse", can_dispatch=st == "warehouse", can_delete=st == "warehouse" and role in WAREHOUSE_DELETE_ROLES, is_active=True))
    await db.flush()


def trip_nos(key: str) -> list[str]:
    return [f"M52-TRIP-{key}"] + [f"M52-TRIP-{key}-{n}" for n in range(2, 13)]


async def link_staff(db: AsyncSession, ep: dict, user: User, fx: dict):
    login = ep["login"]
    kind, link = login.get("kind"), login.get("link")
    key = ep["key"]
    if kind == "staff_link" and link == "sales_rep":
        rep = await get_or_create(db, SalesRep, {"code": f"M52-REP-{key}"}, {"user_id": user.id, "name": user.full_name, "phone": "+254700100100",
                                  "region": "Nairobi", "vehicle_type": VehicleType[login["vehicle"]], "is_active": True})
        route = await get_or_create(db, SalesRoute, {"code": f"M52-RT-{key}"}, {"name": f"{title(key)} route", "region": "Nairobi", "assigned_rep_id": rep.id, "is_active": True})
        for seq, shop in enumerate(fx["shops"], 1):
            await get_or_create(db, RouteStop, {"route_id": route.id, "stop_sequence": seq}, {"customer_id": shop.id})
        if login["vehicle"] == "VAN" or ep["key"] == "field_van_seller":
            await get_or_create(db, Van, {"van_code": f"M52-VAN-{key}"}, {"plate_number": "KDD 052V", "driver_id": user.id, "route_id": route.id,
                                                                             "warehouse_id": fx["warehouse"].id, "capacity_kg": Decimal("800")})
    elif kind == "staff_link" and link == "driver_trip":
        for tno in trip_nos(key):   # one trip per matrix cell that starts one (start_trip, pod: 2 actions x 3 locales x 2 viewports)
            await get_or_create(db, DeliveryTrip, {"trip_no": tno}, {"trip_date": date.today(), "vehicle_plate": "KDD 052T", "vehicle_type": "3-TON TRUCK",
                                "driver_name": user.full_name, "driver_phone": "+254700200200", "warehouse_id": fx["warehouse"].id,
                                "driver_user_id": user.id, "status": TripStatus.PLANNED, "created_by_id": user.id})
        if login.get("fleet_record"):
            emp = await get_or_create(db, Employee, {"employee_code": f"M52-EMP-{key}"}, {"full_name": user.full_name, "department": "Logistics", "role": "Driver",
                                      "hire_date": date(2025, 1, 6), "status": EmployeeStatus.ACTIVE, "user_id": user.id, "company_id": fx["company"].id})
            await get_or_create(db, FleetDriver, {"driver_code": f"M52-DRV-{key}"}, {"full_name": user.full_name, "license_number": "M52-LIC-0001", "license_class": "CE",
                                "employee_id": emp.id})
    elif kind == "staff_link" and link == "dunning_collector":
        await get_or_create(db, DunningCase, {"case_no": f"M52-CASE-{key}"}, {"customer_id": fx["shops"][0].id, "total_overdue_amount": Decimal("12500.00"),
                            "assigned_collector_id": user.id, "next_action_date": date.today(), "collector_notes": "POVU dish-soap invoice 30 days overdue"})
    elif kind == "staff_link" and link == "employee":
        await get_or_create(db, Employee, {"employee_code": f"M52-EMP-{key}"}, {"full_name": user.full_name, "department": "Sales", "role": "Account Executive",
                            "email": user.email, "hire_date": date(2025, 3, 3), "status": EmployeeStatus.ACTIVE, "user_id": user.id, "company_id": fx["company"].id})
    elif kind == "company_access":
        r = CompanyUserRole[login["role"]]
        acc = await one(db, UserCompanyAccess, user_id=user.id, company_id=fx["company"].id)
        if acc is None:
            db.add(UserCompanyAccess(user_id=user.id, company_id=fx["company"].id, role=r, is_default=True))
        else:
            acc.role = r
    await db.flush()
    # These link tables are tenant tables whose models do not declare company_id, so the insert default pins the row to the
    # platform default company, where the persona (who works in POVU-KE) cannot see it: /auth/me then reports field_app=false and
    # the field app shows no route, trip or case. Move the rows into the persona's company.
    from sqlalchemy import text
    cid = fx["company"].id
    for tbl, col, val in (("sales_reps", "code", f"M52-REP-{key}"), ("sales_routes", "code", f"M52-RT-{key}"), ("vans", "van_code", f"M52-VAN-{key}"),
                          *(("delivery_trips", "trip_no", t) for t in trip_nos(key)), ("dunning_cases", "case_no", f"M52-CASE-{key}"),
                          ("fleet_drivers", "driver_code", f"M52-DRV-{key}")):
        await db.execute(text(f"UPDATE {tbl} SET company_id = :c WHERE {col} = :v"), {"c": cid, "v": val})
    await db.execute(text("UPDATE route_stops SET company_id = :c WHERE route_id IN (SELECT id FROM sales_routes WHERE code = :v)"), {"c": cid, "v": f"M52-RT-{key}"})
    await db.flush()


async def seed_portal(db: AsyncSession, ep: dict, fx: dict):
    login = ep["login"]
    at = PortalAccountType[login["account_type"]]
    cust = await get_or_create(db, Customer, {"code": f"M52-PC-{ep['key']}"[:50]}, {
        "name": f"POVU Demo {title(login['account_type'])} {title(login['role'])}", "email": ep["email"], "phone": "+254700300300", "city": "Nairobi", "country": "Kenya",
        "channel": CustomerChannel.DISTRIBUTOR if at == PortalAccountType.DISTRIBUTOR else CustomerChannel.RETAIL, "currency": "KES",
        "payment_terms_days": 14, "credit_limit": Decimal("500000"), "is_active": True, "company_id": fx["company"].id})
    acct = await get_or_create(db, PortalAccount, {"account_code": f"M52-{ep['key']}"[:50]}, {
        "account_type": at, "linked_customer_id": str(cust.id), "portal_status": PortalAccountStatus.ACTIVE, "default_currency": "KES",
        "preferred_language": "en", "order_mode": PortalOrderMode.DIRECT_SUBMIT, "primary_contact_name": ep["name"][:190],
        "primary_contact_email": ep["email"], "primary_contact_phone": "+254700300300", "can_view_prices": True,
        "can_view_promotions": at != PortalAccountType.RETAILER, "can_initiate_payment": True})
    await get_or_create(db, PortalUser, {"email": ep["email"]}, {"portal_account_id": acct.id, "full_name": ep["name"][:190], "login_identifier": ep["email"],
                        "password_hash": PW_HASH, "role_type": PortalUserRole[login["role"]], "is_active": True})
    # A portal request runs in the company of the portal_users row, and _customer() reads the linked Customer under that company's
    # row-level security. The portal rows default to the platform company while the Customer is in POVU-KE, so every call answered
    # 409 "not linked to an active customer". Put the account and its users in the Customer's company.
    from sqlalchemy import text
    await db.execute(text("UPDATE portal_accounts SET company_id = :c WHERE id = :a"), {"c": fx["company"].id, "a": acct.id})
    await db.execute(text("UPDATE portal_users SET company_id = :c WHERE portal_account_id = :a"), {"c": fx["company"].id, "a": acct.id})
    await db.flush()


async def seed_supplier(db: AsyncSession, ep: dict):
    login = ep["login"]
    sup = await get_or_create(db, Supplier, {"code": f"M52-SUP-{ep['key']}"[:50]}, {"name": f"POVU Demo Supplier ({login['role'].title()})", "email": ep["email"],
                              "phone": "+254700400400", "city": "Nairobi", "country": "Kenya", "supplier_category": "Packaging", "is_active": True})
    acct = await get_or_create(db, SPAccount, {"supplier_id": sup.id}, {"portal_status": SPAccountStatus.ACTIVE, "default_currency": "KES", "preferred_language": "en",
                               "primary_contact_name": ep["name"][:190], "primary_contact_email": ep["email"], "can_view_prices": True, "can_view_payment": True})
    await get_or_create(db, SPUser, {"email": ep["email"]}, {"account_id": acct.id, "full_name": ep["name"][:190], "login_identifier": ep["email"], "password_hash": PW_HASH,
                        "role_type": SPUserRole[login["role"]], "is_active": True})
    # Same as seed_portal: the supplier, its portal account and users live in POVU-KE with the POs the seed links to them
    # (tr_company_refs refuses a POVU-KE purchase order pointing at a platform-company supplier).
    from sqlalchemy import text
    for tbl, col, val in (("suppliers", "id", sup.id), ("sp_accounts", "id", acct.id), ("sp_users", "account_id", acct.id)):
        await db.execute(text(f"UPDATE {tbl} SET company_id = :c WHERE {col} = :v"), {"c": _PERSONA_COMPANY, "v": val})
    await db.flush()


async def seed_public(db: AsyncSession, fx: dict) -> dict:
    """public fixtures for the token/slug personas; returns {route pattern: concrete path} for the matrix driver"""
    art = await get_or_create(db, KBArticle, {"slug": "m52-povu-dish-soap-care"}, {
        "title": "Caring for POVU dish soap bottles", "summary": "Synthetic help-centre article", "content_md": "# POVU dish soap\n\nStore upright, away from heat.",
        "status": "PUBLISHED", "is_internal_only": False, "access_level": "all", "tags": ["povu", "home-care"]})
    sv = await get_or_create(db, NPSSurvey, {"title": "M52 POVU delivery survey"}, {"target_type": "CUSTOMER", "trigger": "MANUAL", "is_active": True,
                             "question_text": "How likely are you to recommend POVU cleaning products?"})
    token = await fb.create_link(db, sv.id, fx["shops"][0].id, None, None)   # one fresh single-use link per seed run
    return {"/kb/[slug]": f"/kb/{art.slug}", "/nps/[token]": f"/nps/{token}"}


# ---------------------------------------------------------------- M52 data fixtures: no dynamic route may have an empty parent list
def _all_models():
    import importlib, pkgutil
    import app.models as pkg
    for m in pkgutil.iter_modules(pkg.__path__):
        try:
            importlib.import_module("app.models." + m.name)
        except Exception:
            pass
    from app.db.base import Base
    return {mp.class_.__name__: mp.class_ for mp in Base.registry.mappers}


def _fill(model, given: dict) -> dict:
    """values for every NOT NULL column without a default that the caller did not give (first enum member, today, 1, 'M52 <col>')"""
    from datetime import datetime as _dt
    from sqlalchemy import Boolean, Date, DateTime, Enum as SAE, Integer, Numeric, String, Text
    out = {}
    for col in model.__table__.columns:
        if col.primary_key or col.name in given or col.nullable or col.default is not None or col.server_default is not None:
            continue
        t = col.type
        if isinstance(t, SAE):
            out[col.name] = list(t.enum_class)[0] if getattr(t, "enum_class", None) else list(t.enums)[0]
        elif isinstance(t, Integer):
            out[col.name] = 1
        elif isinstance(t, Numeric):
            out[col.name] = Decimal("1000.00")
        elif isinstance(t, DateTime):
            out[col.name] = _dt.now(timezone.utc)
        elif isinstance(t, Date):
            out[col.name] = date.today()
        elif isinstance(t, Boolean):
            out[col.name] = False
        elif isinstance(t, (String, Text)):
            out[col.name] = f"M52 {col.name}"[: getattr(t, "length", None) or 60]
        else:
            raise RuntimeError(f"{model.__name__}.{col.name}: give a value for {t}")
    return out


async def ensure(db: AsyncSession, model, marker: dict, values: dict | None = None):
    row = (await db.execute(select(model).filter_by(**marker).limit(1))).scalars().first()
    if row is None:
        v = {**marker, **(values or {})}
        if _PERSONA_COMPANY:   # insert straight into POVU-KE: tr_company_refs refuses a platform-company row pointing at a POVU-KE customer
            await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(_PERSONA_COMPANY)})   # before add: execute autoflushes
        row = model(**v, **_fill(model, v))
        db.add(row)
        await db.flush()
    # M52 gate: fixtures must live in the personas' company (POVU-KE). Tables whose ORM model has no company_id would otherwise take the
    # platform default company and row level security would hide them ("BOM not found").
    if _PERSONA_COMPANY and getattr(row, "id", None) is not None:
        tbl = model.__table__.name
        has = (await db.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = :t AND column_name = 'company_id'"), {"t": tbl})).first()
        if has:
            await db.execute(text(f'UPDATE "{tbl}" SET company_id = :c WHERE id = :i'), {"c": _PERSONA_COMPANY, "i": row.id})
    return row


_PERSONA_COMPANY = None   # set by fixtures()
ONLY = {x for x in os.environ.get("M52_SEED_ONLY", "").split(",") if x}
BOOKING_MANAGE_TOKEN = "m52-booking-manage-token-0001"   # synthetic, not a secret: the driver falls back to the same value


async def seed_saml(db: AsyncSession) -> str:
    """SSO config for the standalone M50 simulator IdP (python -m uvicorn tests.provider_sim.saml_idp_m50_app:app --port 9440).
    The simulator makes a new key at every start, so start it BEFORE seeding and re-seed after restarting it."""
    import json as _j, urllib.request as _u
    from app.models.m50_data_sso import SamlConfig
    from app.services import saml_service as saml
    base = os.environ.get("M52_SAML_IDP_URL", "http://localhost:9440").rstrip("/")
    try:
        meta = _j.load(_u.urlopen(base + "/metadata", timeout=5))
    except Exception as e:
        return f"skipped (IdP not reachable at {base}: {type(e).__name__})"
    # the name is what the login button shows ("Sign in with <name>"); a walk DB seeded before 2026-12-21 has the old name
    cfg = (await db.execute(select(SamlConfig).where(SamlConfig.name.in_(("POVU test SSO", "M52 simulator IdP"))))).scalars().first()
    if cfg is None:
        cfg = SamlConfig(name="POVU test SSO", idp_entity_id=meta["entity_id"], idp_sso_url=meta["sso_url"], idp_x509_cert=meta["x509_cert"],
                         sp_entity_id=saml.default_sp_entity_id())
        db.add(cfg)
    cfg.name = "POVU test SSO"
    cfg.idp_entity_id, cfg.idp_sso_url, cfg.idp_x509_cert = meta["entity_id"], meta["sso_url"], meta["x509_cert"]
    cfg.sp_entity_id, cfg.role_mapping, cfg.active = saml.default_sp_entity_id(), {"erp-crm": "crm_manager"}, True
    await db.flush()
    return "ok"


async def seed_data_fixtures(db: AsyncSession, fx: dict, users: dict) -> tuple[dict, dict, dict]:
    """returns (ids {route pattern: id}, tokens {public pattern: path}, report {fixture: ok|error})"""
    M = _all_models()
    ids, tokens, report = {}, {}, {}
    admin = users.get("owner")
    today = date.today()
    next_year = date(today.year + 1, today.month, 1)

    async def step(name, fn):
        if ONLY and name not in ONLY:   # M52_SEED_ONLY=g34_a,g34_b runs just those steps (no full reseed)
            return
        try:
            async with db.begin_nested():
                await fn()
            report[name] = "ok"
        except Exception as e:   # one fixture failing must not hide the others
            report[name] = f"ERROR {type(e).__name__}: {str(e)[:200]}"

    async def bom():
        r = await ensure(db, M["AdvancedBOM"], {"bom_code": "M52-BOM-DISHSOAP"}, {"bom_name": "POVU lemon dish soap 750 ml"})
        for sub in ("", "/compliance", "/costing", "/explode"):
            ids[f"/dashboard/bom/[id]{sub}"] = str(r.id)

    async def documents():
        from app.models.documents import DocumentCategory
        r = await ensure(db, M["Document"], {"title": "M52 POVU cleaning product safety sheet"}, {"category": list(DocumentCategory)[0]})
        ids["/dashboard/documents/[id]"] = str(r.id)

    async def npd():
        r = await ensure(db, M["NPDProject"], {"project_code": "M52-NPD-01"}, {"name": "POVU lavender floor cleaner"})
        ids["/dashboard/npd/[id]"] = str(r.id)

    async def payroll():
        r = await ensure(db, M["PayrollRun"], {"run_no": "M52-PR-2026-11"}, {"period_month": 11, "period_year": 2026, "period_start": date(2026, 11, 1), "period_end": date(2026, 11, 30)})
        ids["/dashboard/payroll/runs/[id]"] = str(r.id)

    async def marketing():
        cols = lambda n: M[n].__table__.columns
        note = lambda n, txt: {"notes": txt} if "notes" in cols(n) else ({"description": txt} if "description" in cols(n) else {})
        spec = [("Campaign", {"campaign_code": "M52-CMP-01"}, {"campaign_name": "POVU spring clean", "start_date": today, "end_date": next_year}, "/dashboard/marketing/campaigns/[id]"),
                ("MarketingPromotion", {"promotion_code": "M52-PRM-01"}, {"promotion_name": "POVU 2-for-1 dish soap", "start_date": today, "end_date": next_year}, "/dashboard/marketing/promotions/[id]"),   # mkt_promotions: the table /marketing/promotions reads
                ("CustomerSegment", {"segment_name": "M52 Nairobi duka owners"}, {}, "/dashboard/marketing/segments/[id]"),
                ("Influencer", {"influencer_name": "M52 Wanjiru Home Tips"}, {}, "/dashboard/marketing/influencers/[id]"),
                ("TradeSpend", note("TradeSpend", "M52 POVU shelf display"), {}, "/dashboard/marketing/trade-spend/[id]"),
                ("BrandSpend", note("BrandSpend", "M52 POVU radio spot"), {}, "/dashboard/marketing/brand-spend/[id]"),
                ("CustomerVisit", note("CustomerVisit", "M52 duka merchandising visit"), {}, "/dashboard/marketing/visits/[id]"),
                ("SocialMediaActivity", {}, {}, "/dashboard/marketing/social-media/[id]"),
                ("AdPerformance", {}, {}, "/dashboard/marketing/ads/[id]")]
        for model, marker, vals, route in spec:
            mdl = M[model]
            if not marker:   # no natural key: reuse any existing row, else create one
                row = (await db.execute(select(mdl).limit(1))).scalars().first()
                if row is None:
                    row = mdl(**vals, **_fill(mdl, vals)); db.add(row); await db.flush()
            else:
                row = await ensure(db, mdl, marker, vals)
            ids[route] = str(row.id)

    async def recipe():
        row = (await db.execute(select(M["Recipe"]).limit(1))).scalars().first()
        if row is None:
            prod = (await db.execute(select(M["Product"]).limit(1))).scalars().first()
            if prod is None:
                v = {"sku": "M52-DS-750", "name": "POVU lemon dish soap 750 ml", "category": "HOUSEHOLD"}
                prod = M["Product"](**v, **_fill(M["Product"], v)); db.add(prod); await db.flush()
            row = M["Recipe"](product_id=prod.id, version="1.0", name="POVU lemon dish soap base")
            db.add(row); await db.flush()
        ids["/dashboard/recipes/[id]"] = str(row.id)
        # MF-1 (work order creation) needs a product with an APPROVED recipe: the order form lists only approved recipes
        from app.models.recipe import RecipeStatus
        dish = await ensure(db, M["Product"], {"sku": "M52-DS-750"}, {"name": "POVU lemon dish soap 750 ml", "category": "HOUSEHOLD"})
        if not dish.selling_price:   # LG-2: the shop portal lists only products that have a price
            dish.selling_price = Decimal("250.00"); await db.flush()
        await ensure(db, M["Recipe"], {"product_id": dish.id, "version": "M52-A"}, {"name": "POVU lemon dish soap production recipe", "status": RecipeStatus.APPROVED})

    async def leave_type():   # HR-2: the self-service leave form lists the active leave types; none exist on a fresh database
        await ensure(db, M["ESSLeaveType"], {"type_code": "M52-ANNUAL"}, {"type_name": "Annual leave", "annual_entitlement_days": 21})

    async def lead_form():
        r = await ensure(db, M["CRMLeadForm"], {"slug": "m52-povu-newsletter"}, {"name": "M52 POVU newsletter", "title": "Get POVU cleaning tips", "active_flag": True})
        r.consent_text, r.require_consent = "I agree that POVU may contact me about home-care products (synthetic).", True
        await db.flush()
        tokens["/forms/[slug]"] = f"/forms/{r.slug}"

    async def booking():
        r = await ensure(db, M["BookingPage"], {"slug": "m52-povu-demo"}, {"title": "POVU distributor intro call", "host_ids": [str(admin.id)] if admin else [],
                                                                              "weekdays": [0, 1, 2, 3, 4], "min_notice_hours": 0, "max_days_ahead": 60, "is_active": True})
        tokens["/book/[slug]"] = f"/book/{r.slug}"

    async def cms():
        site = await ensure(db, M["CmsSite"], {"key": "m52povu"}, {"name": "POVU demo site", "default_locale": "en", "locales": ["en", "sw", "tr"], "require_approval": False,
                                                                         "domain": "localhost"})   # multi-company: public routes resolve the company by host
        page = (await db.execute(select(M["CmsPage"]).filter_by(site_id=site.id, path="/", locale="en"))).scalars().first()
        if page is None:
            v0 = {"site_id": site.id, "slug": "home", "path": "/", "title": "POVU home care", "locale": "en", "status": "PUBLISHED"}
            page = M["CmsPage"](**v0, **_fill(M["CmsPage"], v0)); db.add(page); await db.flush()
            vv = {"page_id": page.id, "title": "POVU home care", "content": {"blocks": [{"type": "text", "text": "POVU makes dish soap, laundry detergent and floor cleaner for Kenyan homes."}]}}
            ver = M["CmsPageVersion"](**vv, **_fill(M["CmsPageVersion"], vv)); db.add(ver); await db.flush()
            page.live_version_id, page.live_path = ver.id, "/"
            await db.flush()
        tokens["/site/[key]"] = "/site/m52povu"
        tokens["/site/[key]/[locale]"] = "/site/m52povu/en"
        tokens["/site/[key]/[locale]/blog"] = "/site/m52povu/en/blog"

    async def survey():
        import hashlib as _h, secrets as _s
        from app.models.service_desk import Survey as SD   # two classes are called Survey
        toks = []
        for _ in range(8):   # single-use links: one per locale/viewport run of the driver
            tok = _s.token_urlsafe(24)
            db.add(SD(kind="CSAT", subject_id=uuid.uuid4(), customer_id=fx["shops"][0].id, token_hash=_h.sha256(tok.encode()).hexdigest()))
            toks.append(f"/survey/{tok}")
        await db.flush()
        tokens["/survey/[token]"] = toks[0]
        tokens["survey:list"] = toks

    async def media():
        import tempfile
        from app.services import m51_storage as st
        png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
        d = Path(tempfile.mkdtemp()); f = d / "povu-dish-soap.png"; f.write_bytes(png)
        # a public CMS media item: the signed_media_url flow asks POST /public/media-files/member/{id} for a fresh 5-minute URL when
        # it runs, so its result no longer depends on running within the signing limit (900 s) of this seed
        cm = await ensure(db, M["CmsMedia"], {"title": "M52 POVU dish soap still"}, {"kind": "VIDEO", "mime": "image/png", "size": len(png),
                          "sha256": _hh.sha256(png).hexdigest(), "storage_path": "m52-still", "captions": {}, "public": True, "created_by": "m52_owner"})
        obj = await st.store_file(db, f, "povu-dish-soap.png", admin, owner_type="CMS_MEDIA", owner_id=str(cm.id))
        obj.approval, obj.scan_status, obj.status = "APPROVED", "CLEAN", "READY"
        await db.flush()
        tokens["media:public"] = str(cm.id)
        tokens["media:object"] = str(obj.id)

    import hashlib as _hh, secrets as _ss
    from datetime import datetime as _dt, timedelta as _td
    sha = lambda t: _hh.sha256(t.encode()).hexdigest()
    now = _dt.now(timezone.utc)

    async def quote_link():
        from app.services import crm_document_service as docs_svc
        q = await ensure(db, M["Quotation"], {"quote_no": "M52-Q-0001"}, {"customer_id": fx["shops"][0].id, "quote_date": today})
        # offered for signature: SENT, with one POVU line and totals (a DRAFT without lines cannot be signed on /d)
        await ensure(db, M["QuotationLine"], {"quote_id": q.id, "line_no": 1}, {"description": "POVU lemon dish soap 750 ml", "qty": Decimal("12"),
                                                                                 "unit_price": Decimal("280"), "line_total": Decimal("3360")})
        q.status, q.total_amount, q.tax_amount, q.grand_total, q.valid_until = M["Quotation"].status.type.enum_class.SENT, Decimal("3360"), Decimal("0"), Decimal("3360"), today + _td(days=30)
        tok = _ss.token_urlsafe(24)
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(_PERSONA_COMPANY)})   # POVU-KE, like the quotation/order it points at
        db.add(M["CRMDocumentLink"](quotation_id=q.id, token_hash=sha(tok), label="M52 walkthrough", created_at=now, expires_at=now + _td(days=14)))
        await db.flush()
        tokens["/d/[token]"] = f"/d/{tok}"
        tokens["quote_signer_email"] = fx["shops"][0].email   # signer codes go only to an address on file for the quoted customer
        for loc in ("en", "sw", "tr"):   # one SENT quote + link per locale x viewport for --flows (a decided quote cannot be signed again)
            for vp in ("desktop", "mobile"):
                qn = f"M52-Q-0001-{loc}-{vp[0]}"
                for n in range(2, 100):   # a decided quote stays decided (audit): a re-seed offers the next unsigned one
                    qq = await ensure(db, M["Quotation"], {"quote_no": qn}, {"customer_id": fx["shops"][0].id, "quote_date": today})
                    if not await docs_svc.decision_for(db, qq.id):
                        break
                    qn = f"M52-Q-0001-{loc}-{vp[0]}-r{n}"
                await ensure(db, M["QuotationLine"], {"quote_id": qq.id, "line_no": 1}, {"description": "POVU lemon dish soap 750 ml", "qty": Decimal("12"),
                                                                                          "unit_price": Decimal("280"), "line_total": Decimal("3360")})
                qq.status, qq.total_amount, qq.tax_amount, qq.grand_total, qq.valid_until = q.status, q.total_amount, q.tax_amount, q.grand_total, q.valid_until
                t2 = _ss.token_urlsafe(24)
                await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(_PERSONA_COMPANY)})
                db.add(M["CRMDocumentLink"](quotation_id=qq.id, token_hash=sha(t2), label=f"M52 flows {loc}.{vp}", created_at=now, expires_at=now + _td(days=14)))
                await db.flush()
                tokens[f"/d/[token]#{loc}.{vp}"] = f"/d/{t2}"
        # /docs/[token] is the sales-document share link (DocShareLink), not the quote link: an APPROVED customer-facing SALES_DOCUMENT
        from app.models.documents import DocumentCategory, DocumentStatus
        sd = await ensure(db, M["Document"], {"title": "M52 POVU product catalogue 2026"}, {"category": DocumentCategory.SALES_DOCUMENT})
        sd.category, sd.status, sd.confidentiality_level, sd.is_latest = DocumentCategory.SALES_DOCUMENT, DocumentStatus.APPROVED, "CUSTOMER", True
        dtok = _ss.token_urlsafe(32)
        await ensure(db, M["DocShareLink"], {"token_hash": sha(dtok)}, {"document_id": sd.id, "label": "M52 walkthrough", "expires_at": now + _td(days=14)})
        tokens["/docs/[token]"] = f"/docs/{dtok}"

    async def deal_plan():
        rec = await ensure(db, M["CRMRecord"], {"company_name": "M52 Baraka Supermarkets"})
        tok = _ss.token_urlsafe(24)
        plan = (await db.execute(select(M["CRMDealPlan"]).filter_by(crm_record_id=rec.id))).scalars().first()
        if plan is None:
            plan = M["CRMDealPlan"](crm_record_id=rec.id, title="POVU shelf listing plan", **_fill(M["CRMDealPlan"], {"crm_record_id": 1, "title": 1}))
            db.add(plan)
        plan.steps = [{"id": "s1", "title": "Confirm the shelf space", "owner": "customer", "due_date": None, "done": False},
                      {"id": "s2", "title": "Deliver the first POVU pallet", "owner": "us", "due_date": None, "done": False}]
        plan.shared, plan.share_token_hash = True, sha(tok)
        await db.flush()
        tokens["/plan/[token]"] = f"/plan/{tok}"

    async def landing_page():
        form = await ensure(db, M["CRMLeadForm"], {"slug": "m52-povu-newsletter"})
        page = await ensure(db, M["CRMLandingPage"], {"slug": "m52-povu-spring"}, {"name": "POVU spring clean", "lead_form_id": form.id, "status": "LIVE"})
        page.status = "LIVE"
        v = (await db.execute(select(M["CRMLandingVariant"]).filter_by(page_id=page.id))).scalars().first()
        if v is None:
            vv = {"page_id": page.id, "key": "A", "headline": "Cleaner homes with POVU"}
            v = M["CRMLandingVariant"](**vv, **_fill(M["CRMLandingVariant"], vv)); db.add(v)
        await db.flush()
        tokens["/lp/[slug]"] = f"/lp/{page.slug}"

    async def business_card():
        emp = (await db.execute(select(M["Employee"]).filter_by(employee_code="M52-EMP-ess_employee"))).scalars().first()
        card = (await db.execute(select(M["EmployeeBusinessCard"]).filter_by(employee_id=emp.id))).scalars().first()   # one card per employee; the slug never changes
        if card is None:
            card = await ensure(db, M["EmployeeBusinessCard"], {"slug": "m52-amina-mwangi"}, {"employee_id": emp.id})
        card.status = "PUBLISHED"
        await db.flush()
        tokens["/kartvizit/[slug]"] = f"/kartvizit/{card.slug}"

    async def pack_qr():
        qr = "m52-povu-pack-qr-0001"
        a = (await db.execute(select(M["BlockchainAnchor"]).filter_by(public_qr_token=qr))).scalars().first()
        if a is None:
            v = {"payload_hash": sha("m52 pack"), "public_qr_token": qr}
            a = M["BlockchainAnchor"](**v, **_fill(M["BlockchainAnchor"], v)); db.add(a); await db.flush()
        tokens["/verify/[token]"] = f"/verify/{qr}"

    async def pay_link():
        so = await ensure(db, M["SalesOrder"], {"order_no": "M52-SO-0001"}, {"customer_id": fx["shops"][0].id, "order_date": today, "requested_delivery_date": today})
        inv = await ensure(db, M["Invoice"], {"invoice_no": "M52-INV-0001"}, {"so_id": so.id, "customer_id": fx["shops"][0].id, "invoice_date": today, "due_date": today})
        inv.status, inv.subtotal, inv.total_amount, inv.paid_amount = M["Invoice"].status.type.enum_class.ISSUED, Decimal("3360"), Decimal("3360"), Decimal("0")   # an open balance to pay
        so.payment_method = M["SalesOrder"].payment_method.type.enum_class.MPESA   # the field app sends an M-Pesa request only for an M-Pesa order
        await db.execute(text("UPDATE cash_collections SET status = 'CANCELLED' WHERE invoice_id = :i AND status IN ('PENDING', 'DEPOSITED')"), {"i": inv.id})   # collections a walk recorded awaiting finance no longer use the balance up
        tok = _ss.token_urlsafe(24)
        v = {"token_hash": sha(tok), "invoice_id": inv.id, "currency": "KES", "expires_at": now + _td(days=14)}
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(_PERSONA_COMPANY)})   # POVU-KE, like the quotation/order it points at
        db.add(M["PaymentLink"](**v, **_fill(M["PaymentLink"], v))); await db.flush()
        tokens["/pay/[token]"] = f"/pay/{tok}"
        for combo in ("en.desktop", "en.mobile", "sw.desktop", "sw.mobile", "tr.desktop", "tr.mobile"):   # a link takes 5 attempts an hour: one link per --flows run
            t2 = _ss.token_urlsafe(24)
            v2 = {"token_hash": sha(t2), "invoice_id": inv.id, "currency": "KES", "expires_at": now + _td(days=14)}
            db.add(M["PaymentLink"](**v2, **_fill(M["PaymentLink"], v2))); await db.flush()
            tokens[f"/pay/[token]#{combo}"] = f"/pay/{t2}"


    # ---- M52 gate (closure items 5-6): data the action sweep, the --actions flows and the field/POD, portal and supplier rows need ----
    async def povu_products():
        for sku, nm, price in (("M52-DS-750", "POVU lemon dish soap 750 ml", "280"), ("M52-LD-1KG", "POVU laundry detergent 1 kg", "420"), ("M52-FC-2L", "POVU lavender floor cleaner 2 L", "560")):
            extra = {"barcode": "2005200000018"} if sku == "M52-LD-1KG" else {}   # LM-3 camera scan: synthetic EAN-13, GS1 restricted-circulation prefix 200
            await ensure(db, M["Product"], {"sku": sku}, {"name": nm, "category": "HOUSEHOLD", **extra, **({"unit_price": Decimal(price)} if "unit_price" in M["Product"].__table__.columns else {})})

    async def trip_stops():
        """one trip stop (shipment on the driver's trip) per driver login, so the field app has a stop to deliver and prove (POD)"""
        for key, tno in ((k, t) for k in ("delivery_driver", "fleet_driver") for t in trip_nos(k)):
            trip = (await db.execute(select(M["DeliveryTrip"]).filter_by(trip_no=tno))).scalars().first()
            if trip is None:
                continue
            sfx = tno.removeprefix(f"M52-TRIP-{key}")
            so = await ensure(db, M["SalesOrder"], {"order_no": f"M52-SO-TRIP-{key}{sfx}"}, {"customer_id": fx["shops"][0].id, "order_date": today, "requested_delivery_date": today})
            shp = await ensure(db, M["Shipment"], {"shipment_no": f"M52-SHP-{key}{sfx}"}, {"so_id": so.id, "warehouse_id": fx["warehouse"].id, "scheduled_date": today})
            to = await ensure(db, M["TripOrder"], {"trip_id": trip.id, "shipment_id": shp.id}, {"delivery_sequence": 1})
            # the driver walk consumes its stop (trip started, proof of delivery saved): put trip and stop back so the walk can be repeated
            from app.models.delivery import ProofOfDelivery, TripOrderStatus
            await db.execute(delete(ProofOfDelivery).where(ProofOfDelivery.trip_order_id == to.id))
            to.status, trip.status, trip.departed_at, trip.returned_at = TripOrderStatus.PENDING, TripStatus.PLANNED, None, None

    async def partner_orders():
        """an open invoice (portal: pay with M-Pesa, order again) and an ordered purchase order (supplier: acknowledge, propose a date) per partner login"""
        for pa in (await db.execute(select(M["PortalAccount"]).where(M["PortalAccount"].account_code.like("M52-%")))).scalars():
            cust = await db.get(M["Customer"], uuid.UUID(str(pa.linked_customer_id)))
            if cust is None:
                continue
            so = await ensure(db, M["SalesOrder"], {"order_no": f"M52-SO-{pa.account_code}"[:50]}, {"customer_id": cust.id, "order_date": today, "requested_delivery_date": today})
            await ensure(db, M["Invoice"], {"invoice_no": f"M52-INV-{pa.account_code}"[:50]}, {"so_id": so.id, "customer_id": cust.id, "invoice_date": today, "due_date": today})
            # "Pay with M-Pesa" shows on an M-Pesa order and needs something due: one order line (the invoice above stays a draft, so the order value counts)
            so.payment_method = M["SalesOrder"].payment_method.type.enum_class.MPESA
            so.order_date = today
            await db.execute(text("UPDATE sales_orders SET created_at = now() WHERE id = :s"), {"s": so.id})   # newest first: orders that earlier walks placed must not push it off the first page
            prod = (await db.execute(select(M["Product"]).filter_by(sku="M52-DS-750"))).scalars().first()
            if prod is not None:
                await ensure(db, M["SOLine"], {"so_id": so.id, "line_no": 1}, {"product_id": prod.id, "ordered_quantity": Decimal("12"), "unit": "PCS", "unit_price": Decimal("280")})
            await db.execute(text("UPDATE mpesa_transactions SET status = 'CANCELLED' WHERE so_id = :s"), {"s": so.id})   # requests an earlier walk sent no longer block or pay off the order
        for sup in (await db.execute(select(M["Supplier"]).where(M["Supplier"].code.like("M52-SUP-%")))).scalars():
            po = await ensure(db, M["PurchaseOrder"], {"po_no": f"M52-PO-{sup.code}"[:50]}, {"supplier_id": sup.id, "order_date": today, "expected_delivery_date": next_year, "currency": "KES"})
            from app.models.procurement import POStatus
            po.status = POStatus.ORDERED   # released: the supplier portal lists approved/ordered/received only
            await ensure(db, M["POLine"], {"po_id": po.id, "line_no": 1}, {"description": "POVU 750 ml HDPE bottle (synthetic)", "ordered_quantity": Decimal("5000"), "unit": "PCS", "unit_price": Decimal("12")})
        await db.flush()

    async def video_message():
        """/v/[token]: a one-to-one video link (the staff flow uploads a video; the file itself is not needed to load the page and record a view)"""
        from app.services import cms_media_service as _cms
        _vkey = _hh.md5(b"m52 povu intro").hexdigest()   # the media store serves 32-hex keys only
        (_cms.root() / _vkey).write_bytes(bytes.fromhex("000000186674797069736f6d0000020069736f6d69736f32") + bytes(1000))   # synthetic placeholder file, not a playable film
        tok = _ss.token_urlsafe(32)
        media = await ensure(db, M["CmsMedia"], {"title": "Video message: M52 POVU intro"}, {"kind": "VIDEO", "mime": "video/mp4", "size": 1024, "sha256": sha("m52 video"),
                                                                                         "storage_path": _vkey, "captions": {}, "public": False, "created_by": "m52_owner"})
        v = {"media_id": media.id, "title": "POVU intro", "contact_email": "buyer@example.com", "contact_name": "Amina Test", "token_hash": sha(tok), "expires_at": now + _td(days=14)}
        media.storage_path = _vkey   # rows an earlier seed made pointed at a path the store refuses
        await ensure(db, M["SalesVideoMessage"], {"token_hash": v.pop("token_hash")}, v)   # ensure: same company (POVU-KE) as its media
        tokens["/v/[token]"] = f"/v/{tok}"

    async def esign_ready_quote():
        """a SENT quotation for the e-signature and discount-approval flows"""
        q = await ensure(db, M["Quotation"], {"quote_no": "M52-Q-0002"}, {"customer_id": fx["shops"][1].id, "quote_date": today})
        tokens["quote:sent"] = str(q.id)

    # ---- G31: records the persona matrix needs to show guarded controls (each step isolated; see gate/rerun_blocked/README.md) ----
    async def g31_bom():
        bom = await ensure(db, M["AdvancedBOM"], {"bom_code": "M52-BOM-DISHSOAP"}, {"bom_name": "POVU lemon dish soap 750 ml"})
        mat = await ensure(db, M["Material"], {"code": "M52-MAT-SLES"}, {"name": "POVU SLES 70% surfactant", "material_type": M["Material"].material_type.type.enum_class.RAW})
        line = await ensure(db, M["AdvancedBOMLine"], {"bom_id": bom.id, "line_no": 10}, {"item_id": mat.id, "item_name": "POVU SLES 70% surfactant", "item_code": mat.code, "required_qty": Decimal("120")})
        await ensure(db, M["BOMAIRec"], {"bom_id": bom.id, "title": "M52 reduce SLES by 2% (synthetic)"}, {"agent_type": M["BOMAIRec"].agent_type.type.enum_class.FORMULA_ANALYZER})
        await ensure(db, M["BOMConversionProfile"], {"profile_code": "M52-CP-750"}, {"profile_name": "POVU 750 ml bottle fill"})
        grp = await ensure(db, M["BOMSubstituteGroup"], {"group_code": "M52-SG-SURF"}, {"group_name": "POVU surfactants"})
        alt = await ensure(db, M["Material"], {"code": "M52-MAT-LABSA"}, {"name": "POVU LABSA 96% surfactant", "material_type": M["Material"].material_type.type.enum_class.RAW})
        sub = await ensure(db, M["BOMSubstitute"], {"group_id": grp.id, "material_id": alt.id} if "material_id" in M["BOMSubstitute"].__table__.columns else {"group_id": grp.id}, {"is_active": True})
        pol = M["BOMSubstitutionRequest"].policy.type
        policy = getattr(getattr(pol, "enum_class", None), "BOTH_REQUIRED", "BOTH_REQUIRED")
        await ensure(db, M["BOMSubstitutionRequest"], {"context_reference": "M52-SUBREQ-01"}, {"bom_id": bom.id, "bom_line_id": line.id, "substitute_id": sub.id, "policy": policy, "status": "PENDING",
                     "target_qty": Decimal("120"), "substitute_qty": Decimal("118"), "reason": "M52 SLES shortage (synthetic)", "requester_email": "planner@povu-demo.example.com", "requester_name": "M52 Planner"})

    async def g31_recipe_draft():   # a fixed DRAFT recipe with an item and a step: approve, edit, add/remove item and step, obsolete, delete all show on it
        dish = await ensure(db, M["Product"], {"sku": "M52-DS-750"}, {"name": "POVU lemon dish soap 750 ml", "category": "HOUSEHOLD"})
        mat = await ensure(db, M["Material"], {"code": "M52-MAT-SLES"}, {"name": "POVU SLES 70% surfactant", "material_type": M["Material"].material_type.type.enum_class.RAW})
        from app.models.recipe import RecipeStatus
        r = await ensure(db, M["Recipe"], {"product_id": dish.id, "version": "M52-DRAFT"}, {"name": "POVU lemon dish soap draft recipe", "status": RecipeStatus.DRAFT})
        r.status, r.is_active = RecipeStatus.DRAFT, True   # flows may have approved or deactivated it
        await ensure(db, M["RecipeItem"], {"recipe_id": r.id, "line_no": 1}, {"material_id": mat.id, "quantity": Decimal("120"), "unit": "KG"})
        await ensure(db, M["ProcessParameter"], {"recipe_id": r.id, "step_no": 1}, {"step_name": "Mix surfactant into water"})
        ids["/dashboard/recipes/[id]"] = str(r.id)

    async def g31_npd():   # an unapproved IDEA gate set (Approve) and checklists (edit) on M52-NPD-01
        p = await ensure(db, M["NPDProject"], {"project_code": "M52-NPD-01"}, {"name": "POVU lavender floor cleaner"})
        from app.api.v1.endpoints.npd_workflow import _DEFAULT_LAUNCH, _DEFAULT_REGULATORY, _GATE_DEPARTMENTS
        from app.models.npd import NPDStage
        p.regulatory_checklist = p.regulatory_checklist or _DEFAULT_REGULATORY.copy()
        p.launch_readiness_checklist = p.launch_readiness_checklist or _DEFAULT_LAUNCH.copy()
        for dept in _GATE_DEPARTMENTS:
            g = await ensure(db, M["NPDStageGate"], {"project_id": p.id, "stage": NPDStage.IDEA, "department": dept}, {"approved_flag": False})
            g.approved_flag, g.approved_by, g.approved_at = False, None, None
        ids["/dashboard/npd/[id]"] = str(p.id)

    async def g31_states():   # records whose controls depend on a state the flows change: put the state back
        run = (await db.execute(select(M["PayrollRun"]).filter_by(run_no="M52-PR-2026-11"))).scalars().first()
        if run is not None:
            run.status = M["PayrollRun"].status.type.enum_class.CALCULATED   # Approve shows on CALCULATED; Recalculate covers create
        for model, marker in (("TradeSpend", None), ("BrandSpend", None), ("Campaign", {"campaign_code": "M52-CMP-01"})):
            mdl = M[model]
            if "approval_status" not in mdl.__table__.columns:
                continue
            rows = (await db.execute(select(mdl).filter_by(**marker) if marker else select(mdl).where(mdl.id == uuid.UUID(ids.get(f"/dashboard/marketing/{'trade-spend' if model == 'TradeSpend' else 'brand-spend'}/[id]", str(uuid.uuid4())))))).scalars().all()
            for r in rows:
                t = mdl.approval_status.type
                r.approval_status = getattr(getattr(t, "enum_class", None), "PENDING", "PENDING")

    async def g31_quality():
        await ensure(db, M["InstrumentCalibration"], {"instrument_id": "M52-INS-PH01"}, {"instrument_name": "POVU pH meter line 1", "instrument_type": "pH meter"})
        await ensure(db, M["ConsumerComplaint"], {"complaint_ref": "M52-CC-0001"}, {"product_name": "POVU lemon dish soap 750 ml", "description": "M52 cap leaking on delivery (synthetic)"})

    async def g31_maintenance():
        asset = await ensure(db, M["Asset"], {"asset_no": "M52-AST-MIX1"}, {"name": "POVU mixing tank 1"})
        await ensure(db, M["PMPlan"], {"asset_id": asset.id, "name": "M52 monthly mixer service"}, {})
        for st, mode in (("OPEN", "M52 bearing wear"), ("REVIEWED", "M52 seal leak")):   # machine_id is a free string, no machine row is needed
            pr = await ensure(db, M["MaintenancePrediction"], {"machine_id": "M52-MIX1", "failure_mode": mode}, {"machine_name": "POVU mixing tank 1", "asset_id": asset.id, "predicted_failure_date": next_year, "recommended_action": "Inspect and replace (synthetic)"})
            pr.status = st
            if hasattr(pr, "work_order_id"):
                pr.work_order_id = None

    async def g31_finance():
        from app.services.posting_rules_catalog import PROPOSED_NOTE
        r = await ensure(db, M["AccountingPostingRule"], {"source_module": "production", "source_event": "SEMI_FINISHED_ISSUE"}, {"rule_name": "Semi-finished issue (proposed, synthetic)", "is_active": False})
        r.is_active, r.notes = False, PROPOSED_NOTE
        cfg = await ensure(db, M["SystemConfig"], {"key": "m52.demo.editable"}, {"value": "1"} if "value" in M["SystemConfig"].__table__.columns else {})
        if hasattr(cfg, "is_editable"):
            cfg.is_editable = True

    async def g31_imports():   # a FormuLab formula release (DRAFT recipe) and a PackLab packaging spec (DRAFT): the approve/create controls show on them
        from app.models.ecosystem_identity import ServiceAccount
        from app.models.ecosystem_imports import FormulaReleaseImport
        from app.models.ecosystem_packaging import PackagingSpec
        from app.models.recipe import RecipeStatus
        co, now = fx["company"].id, datetime.now(timezone.utc)
        who = (await db.execute(select(User).limit(1))).scalars().first()
        dish = await ensure(db, M["Product"], {"sku": "M52-DS-750"}, {"name": "POVU lemon dish soap 750 ml", "category": "HOUSEHOLD"})
        mat = await ensure(db, M["Material"], {"code": "M52-MAT-SLES"}, {"name": "POVU SLES 70% surfactant", "material_type": M["Material"].material_type.type.enum_class.RAW})
        sa_f = await ensure(db, ServiceAccount, {"client_id": "m52-formulab"}, {"name": "M52 FormuLab (synthetic)", "app": "formulab", "company_id": co, "scopes": []})
        sa_p = await ensure(db, ServiceAccount, {"client_id": "m52-packlab"}, {"name": "M52 PackLab (synthetic)", "app": "packlab", "company_id": co, "scopes": []})
        rec = await ensure(db, M["Recipe"], {"product_id": dish.id, "version": "M52-FR-1"}, {"name": "POVU lemon dish soap formula release", "status": RecipeStatus.DRAFT})
        rec.status = RecipeStatus.DRAFT
        rid = uuid.UUID("00000000-0000-4000-8000-0000000052f1")
        await ensure(db, FormulaReleaseImport, {"release_id": rid}, {"recipe_id": rec.id, "product_id": dish.id, "formula_id": "m52-f1", "formula_code": "M52-FORM-1", "version_id": "m52-v1", "version_number": 1,
                     "content_sha256": "0" * 64, "approver_subject": "m52-formulab-approver", "approver_user_id": who.id, "approved_at": now, "released_at": now, "service_account_id": sa_f.id})
        spec = await ensure(db, PackagingSpec, {"release_id": uuid.UUID("00000000-0000-4000-8000-0000000052f2")}, {"material_id": mat.id, "source_asset_id": "m52-asset", "source_revision_id": "m52-rev-1", "family": "BOTTLE",
                     "dimensions": [{"name": "height", "nominal": {"value": "200", "unit": "mm"}, "evidence": {"provenance": "designed", "scale_state": "nominal"}}], "release_body": {}, "content_sha256": "1" * 64, "approver_subject": "m52-packlab-approver", "source_approver_user_id": who.id, "released_at": now, "service_account_id": sa_p.id})
        spec.status, spec.needs_first_article, spec.dimensions = "DRAFT", 1, [{"name": "height", "nominal": {"value": "200", "unit": "mm"}, "evidence": {"provenance": "designed", "scale_state": "nominal"}}]

    async def g31_logistics_crm():
        shp = await ensure(db, M["InternationalShipment"], {"shipment_no": "M52-ISHP-0001"}, {})
        await ensure(db, M["ArrivalNotification"], {"shipment_id": shp.id}, {})
        conv = await ensure(db, M["CRMConversation"], {"source_ref": "m52-wa-0001"}, {"channel": "WHATSAPP", "status": "OPEN", "subject": "M52 duka asks for POVU price list"} )
        conv.status = "OPEN"

    async def g32_esign():   # simulated DocuSign config (no live host, no real key) and one open envelope on a SENT quotation, so request and cancel controls show
        from app.services import esign_provider_service as esp
        from app.models.m48_esign import ESignEnvelope
        from datetime import timedelta as _td2
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(_PERSONA_COMPANY)})
        class _Seed:
            username = "m52-seed"
        await esp.save_config(db, "DOCUSIGN", {"integration_key": "m52-sim-key", "user_id": "00000000-0000-4000-8000-0000000052e1", "auth_base": "http://127.0.0.1:9450"},
                              {"private_key_pem": "-----BEGIN PRIVATE KEY-----\nM52SYNTHETIC\n-----END PRIVATE KEY-----", "connect_hmac_key": "m52-synthetic-hmac"}, None, _Seed)
        q = await ensure(db, M["Quotation"], {"quote_no": "M52-Q-0003"}, {"customer_id": fx["shops"][0].id, "quote_date": today})
        await ensure(db, M["QuotationLine"], {"quote_id": q.id, "line_no": 1}, {"description": "POVU lemon dish soap 750 ml", "qty": Decimal("6"), "unit_price": Decimal("280"), "line_total": Decimal("1680")})
        q.status, q.total_amount, q.tax_amount, q.grand_total, q.valid_until = M["Quotation"].status.type.enum_class.SENT, Decimal("1680"), Decimal("0"), Decimal("1680"), today + _td2(days=30)
        pdf = esp._pdf(["M52-Q-0003 v1", "POVU lemon dish soap 750 ml x 6 (synthetic)"])
        now2 = datetime.now(timezone.utc)
        await ensure(db, ESignEnvelope, {"idempotency_key": "m52-seed-envelope-1"}, {"provider": "DOCUSIGN", "mode": "SIMULATED", "source_type": "QUOTATION", "source_id": q.id, "source_ref": "M52-Q-0003 v1",
                     "source_fingerprint": esp._sha(b"m52-q-0003"), "snapshot_pdf": pdf, "snapshot_sha256": esp._sha(pdf), "signer_name": "Mama Njeri", "signer_email": "signer@povu-demo.example.com",
                     "expire_days": 30, "status": "SENT", "provider_ref": "m52-sim-envelope-1", "provider_status": "sent", "timeline": [{"at": now2.isoformat(), "status": "SENT", "via": "seed", "note": "synthetic open envelope"}],
                     "provider_certified": False})

    async def g33_audit_supplier():   # a supplier evaluation in department M52-AUDIT: the read-only auditor (own_scope views, scope row for that department) then sees the supplier row and its CAPA control
        sup = await ensure(db, M["Supplier"], {"code": "M52-AUD-SUP"}, {"name": "POVU Demo Audit Supplier", "email": "audit-supplier@povu-demo.example.com", "phone": "+254700400401",
                                                                       "city": "Nairobi", "country": "Kenya", "supplier_category": "Packaging", "is_active": True})
        sup.is_active = True
        await ensure(db, M["SupplierEvaluation"], {"supplier_id": sup.id, "department": "M52-AUDIT"}, {"evaluation_date": today, "on_time_delivery_score": Decimal("80"), "quality_score": Decimal("85"),
                     "price_competitiveness_score": Decimal("75"), "responsiveness_score": Decimal("90"), "overall_score": Decimal("82.5"), "notes": "POVU bottle supplier review (synthetic)"})

    async def g31_stock():   # a stock row in the main warehouse, and scope rows that allow adjust and transfer there (delete stays off: flow VO-MV@warehouse_operator proves that refusal)
        prod = await ensure(db, M["Product"], {"sku": "M52-DS-750"}, {"name": "POVU lemon dish soap 750 ml", "category": "HOUSEHOLD"})
        await ensure(db, M["Stock"], {"warehouse_id": fx["warehouse"].id, "product_id": prod.id} if "product_id" in M["Stock"].__table__.columns else {"warehouse_id": fx["warehouse"].id}, {})
        await db.execute(text("UPDATE access_scopes SET can_adjust = true, can_transfer = true WHERE scope_type = 'warehouse' AND scope_id = :w"), {"w": str(fx["warehouse"].id)})

    async def g34_whatsapp():   # inbox rows come from messages: sync() drops an index row whose source is gone, so seed a real inbound WhatsApp message
        from app.models.whatsapp import WhatsAppConfig, WhatsAppMessage, WAMessageDirection
        cfg = await ensure(db, WhatsAppConfig, {"display_name": "M52 POVU WhatsApp (synthetic)"}, {"business_phone_no": "+254700000900", "provider": "META", "is_active": True, "is_demo_mode": True})
        await ensure(db, WhatsAppMessage, {"external_msg_id": "m52-wa-msg-0001"}, {"config_id": cfg.id, "direction": WAMessageDirection.INBOUND, "phone": "+254700000001",
                     "contact_name": "Mama Njeri", "body": "Habari, please send the POVU price list."})

    async def g34_movement():   # the movement history shows Edit on every row: it needs one row
        from app.models.inventory import MovementType, StockType, StockMovement
        prod = await ensure(db, M["Product"], {"sku": "M52-DS-750"}, {"name": "POVU lemon dish soap 750 ml", "category": "HOUSEHOLD"})
        await ensure(db, StockMovement, {"reference_number": "M52-MOV-0001"}, {"movement_type": MovementType.RECEIPT, "stock_type": StockType.PRODUCT, "movement_date": today,
                     "product_id": prod.id, "destination_warehouse_id": fx["warehouse"].id, "quantity": Decimal("10"), "notes": "POVU lemon dish soap 750 ml opening receipt (synthetic)"})

    async def g34_doc_template():   # the designer lists DRAFT versions of the default document (sales invoice, en) with Approve beside each
        from app.models.document_template import DocumentTemplate
        t = await ensure(db, DocumentTemplate, {"company_id": fx["company"].id, "doc_type": "SALES_INVOICE", "locale": "en", "version": 1},
                         {"status": "DRAFT", "name": "POVU invoice layout (synthetic)", "template_json": {"basePdf": {"width": 210, "height": 297, "padding": [10, 10, 10, 10]}, "schemas": [[]]}})
        t.status = "DRAFT"

    async def g34_kb_members():   # /kb/members lists the articles a signed-in portal account may read: one members-only article, the shop owner account on its list
        from app.models.cms import CmsAccessList
        pa = (await db.execute(select(M["PortalAccount"]).where(M["PortalAccount"].account_code == "M52-portal_customer_owner"))).scalars().first()
        acl = await ensure(db, CmsAccessList, {"name": "M52 shop members"}, {"account_ids": [str(pa.id)] if pa else [], "account_types": []})
        await ensure(db, KBArticle, {"slug": "m52-members-guide"}, {"title": "M52 POVU shop members guide", "summary": "Synthetic members-only article", "content_md": "# POVU shop members  Order before 15:00 for next-day delivery.", "status": "PUBLISHED", "is_internal_only": False, "access_level": "all", "access_list_id": acl.id, "tags": ["povu"]})

    async def g34_van_stock():   # a supervisor loads stock on the van seller's van (loading is supervisor-only); the seller then sells it from the POS
        from app.models.van_sales import Van, VanStock
        van = (await db.execute(select(Van).where(Van.van_code == "M52-VAN-field_van_seller"))).scalars().first()
        prod = await ensure(db, M["Product"], {"sku": "M52-DS-750"}, {"name": "POVU lemon dish soap 750 ml", "category": "HOUSEHOLD"})
        if van is not None:
            vs = await ensure(db, VanStock, {"van_id": van.id, "item_id": prod.id}, {"quantity": Decimal("500"), "uom": "PCS", "unit_cost": Decimal("180")})
            if vs.quantity < 100:
                vs.quantity = Decimal("500")

    async def g34_booking_manage():   # a booking with a known manage token (stored as a digest, like the public booking flow does)
        from app.models.meetings import Booking, MeetingRecord
        from app.services.booking_service import digest
        pg = await ensure(db, M["BookingPage"], {"slug": "m52-povu-demo"}, {})
        when = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=3)
        m = await ensure(db, MeetingRecord, {"title": "POVU distributor intro call - M52 Test Distributor"}, {"platform": "other", "host_id": admin.id if admin else None, "scheduled_at": when, "duration_minutes": 30,
                         "status": "SCHEDULED", "time_zone": "Africa/Nairobi", "attendees": [{"name": "M52 Test Distributor", "email": "book-m52@example.com"}]})
        await ensure(db, Booking, {"manage_token_hash": digest(BOOKING_MANAGE_TOKEN)}, {"page_id": pg.id, "meeting_id": m.id, "host_id": admin.id if admin else None,
                     "visitor_name": "M52 Test Distributor", "visitor_email": "book-m52@example.com"})
        tokens["/book/manage/[token]"] = f"/book/manage/{BOOKING_MANAGE_TOKEN}"

    async def g35_connectors_on():   # Gmail and the cloud warehouse export ship switched off (M60 G1b): the integrations admin (the owner
        # persona) switches them on for POVU-KE through the Marketplace service (written reason, audit entry), so the mail (COM-1) and
        # warehouse (DI-1/DI-2) flows run. Google Calendar stays off: the marketplace "Turn on" control shows on it.
        # Re-score 27 item 2: no direct system_configs write any more.
        import json
        from app.core import integration_capabilities as caps
        from app.services import connector_enablement as ce
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(_PERSONA_COMPANY)})
        for provider in ("GMAIL_SYNC", "WAREHOUSE_EXPORT_CLOUD"):
            cfg = await one(db, M["SystemConfig"], key=f"{ce.KEY_PREFIX}{provider}")
            if cfg is not None and cfg.value and json.loads(cfg.value).get("enabled"):
                continue
            await ce.set_enabled(db, caps.get_integration_capability(provider).connector_code, True,
                                 "M52 walk: synthetic test stack with simulators", admin)

    async def g36_matrix_records():   # re-score 27 item 3: the persona matrix rows of the pilot screen and the retest queue need a
        # running PILOT order of an imported FormuLab release and a lot to pick; the seed makes them, so those cells no longer rely
        # on records that action-flow fixtures (VO-PLE, stock flows) wrote earlier on the same walk database
        import uuid as _uuid
        from app.models.ecosystem_identity import ServiceAccount
        from app.models.ecosystem_imports import FormulaReleaseImport
        from app.models.inventory import Lot
        from app.models.production import ProductionOrder, ProductionOrderStatus
        from app.models.recipe import Recipe, RecipeStatus
        prod = (await db.execute(select(M["Product"]).filter_by(sku="M52-DS-750"))).scalars().first()
        if prod is None:
            raise RuntimeError("POVU product M52-DS-750 missing (povu_products step)")
        now = datetime.now(timezone.utc)
        await ensure(db, Lot, {"lot_number": "M52-LOT-SEED-01"}, {"batch_number": "M52-B-SEED-01", "product_id": prod.id,
                     "manufacture_date": today - timedelta(days=60), "expiry_date": today + timedelta(days=300),
                     "retest_date": today + timedelta(days=7), "qc_status": "released"})
        sa = await ensure(db, ServiceAccount, {"client_id": "m52-fl-seed"}, {"name": "FormuLab (M52 seed)", "app": "formulab", "scopes": [], "company_id": _PERSONA_COMPANY})
        recipe = await ensure(db, Recipe, {"version": "FL-SEED", "product_id": prod.id},
                              {"name": "M52 seed POVU pilot release", "status": RecipeStatus.DRAFT, "is_active": True})
        await ensure(db, FormulaReleaseImport, {"formula_id": "m52-seed"}, {
            "release_id": _uuid.uuid4(), "recipe_id": recipe.id, "product_id": prod.id, "formula_code": "F-M52-SEED", "version_id": "v1",
            "version_number": 1, "content_sha256": "0" * 64, "approver_subject": "m52-formulab-approver",
            "approver_user_id": admin.id if admin else None, "approved_at": now, "released_at": now, "service_account_id": sa.id})
        wh = fx["warehouse"]
        order = await ensure(db, ProductionOrder, {"order_no": "M52-PIL-SEED"}, {
            "product_id": prod.id, "recipe_id": recipe.id, "planned_quantity": 10, "uom": "KG", "order_type": "PILOT",
            "target_warehouse_id": wh.id, "source_warehouse_id": wh.id, "scheduled_start": now, "scheduled_end": now + timedelta(hours=4)})
        order.status = ProductionOrderStatus.IN_PROGRESS   # the state in which measurements may be recorded, on every seed
        # CRM-6: the prospecting agent ranks open leads that match the profile keyword "POVU". It used to find the leads the public
        # lead-form flow (persona-matrix --flows) had just submitted on the same walk database; the seed holds its own now
        from app.models.crm import CRMRecord, CRMRecordType, CRMSourceType, CRMStatus
        lead = await ensure(db, CRMRecord, {"lead_code": "M52-LEAD-DUKA"}, {
            "record_type": CRMRecordType.LEAD, "company_name": "POVU Demo Duka (seed)", "contact_person_name": "Amina Test",
            "contact_email": "lead-seed@example.com", "source_type": CRMSourceType.WEBSITE, "source_detail": "form:m52-povu-newsletter",
            "notes": "Interested in POVU dish soap for my shop.", "created_by": "web-form", "company_id": _PERSONA_COMPANY})
        lead.status = CRMStatus.OPEN

    async def g35_conversion_source():   # conversion upload sends won deals and paid invoices of the last days whose e-mail has marketing consent: one such deal, touched on every seed
        mail = "m52-conversion-buyer@example.com"
        cons = await ensure(db, M["CRMContactConsent"], {"email": mail}, {"status": "SUBSCRIBED", "source": "manual:m52-seed", "updated_at": now})
        cons.status, cons.updated_at = "SUBSCRIBED", now
        deal = await ensure(db, M["CRMRecord"], {"company_name": "M52 Conversion Buyer Ltd"}, {"contact_email": mail, "expected_revenue": Decimal("12500"), "currency": "KES"})
        deal.status, deal.contact_email, deal.updated_at = M["CRMRecord"].status.type.enum_class.WON, mail, now

    async def g35_audience_sim_reset():   # the ad-platform simulators keep their audiences in memory: after a restart the M52 syncs of an earlier run point at objects that no longer exist, and the platform refuses to delete them ("not found"). Close those test syncs so each run sets its segments up again
        await db.execute(text("UPDATE m49_audience_syncs SET status = 'DELETED', provider_status = 'deleted', approval_status = 'NONE', "
                              "last_error = 'M52 walk: simulator restarted, remote test object gone' WHERE status <> 'DELETED' AND name LIKE 'POVU M52 %'"))

    async def g35_claim_flag():   # the claims screen lists open flags with Resolve (brand manager): one open flag on a POVU product, reopened on every seed
        prod = (await db.execute(select(M["Product"]).filter_by(sku="M52-DS-750"))).scalars().first()
        if prod is None:
            return
        flag = await ensure(db, M["ClaimUseFlag"], {"product_id": prod.id, "claim_key": "kills 99% of germs", "kind": "withdrawn_use", "surface": "label"},
                            {"detail": "M52 walk: synthetic label still shows a withdrawn claim", "status": "open"})
        flag.status, flag.resolved_at, flag.resolved_by_id = "open", None, None

    tokens["company:a"], tokens["company:b"] = str(fx["company"].id), str(fx["company_b"].id)
    for name, fn in (("povu_products", povu_products), ("trip_stops", trip_stops), ("partner_orders", partner_orders), ("video_message", video_message), ("esign_ready_quote", esign_ready_quote),
                     ("quote_link", quote_link), ("deal_plan", deal_plan), ("landing_page", landing_page), ("business_card", business_card),
                     ("pack_qr", pack_qr), ("payment_link", pay_link)):
        await step(name, fn)
    for name, fn in (("bom", bom), ("documents", documents), ("npd", npd), ("payroll_run", payroll), ("marketing_records", marketing), ("recipe", recipe),
                     ("lead_form", lead_form), ("leave_type", leave_type), ("booking_page", booking), ("cms_site_page", cms), ("survey_token", survey), ("signed_media", media),
                     ("g31_bom", g31_bom), ("g31_recipe_draft", g31_recipe_draft), ("g31_npd", g31_npd), ("g31_states", g31_states), ("g31_quality", g31_quality),
                     ("g31_maintenance", g31_maintenance), ("g31_finance", g31_finance), ("g31_logistics_crm", g31_logistics_crm), ("g31_stock", g31_stock), ("g31_imports", g31_imports), ("g32_esign", g32_esign), ("g33_audit_supplier", g33_audit_supplier),
                     ("g34_whatsapp", g34_whatsapp), ("g34_movement", g34_movement), ("g34_doc_template", g34_doc_template), ("g34_kb_members", g34_kb_members), ("g34_booking_manage", g34_booking_manage), ("g34_van_stock", g34_van_stock),
                     ("g35_connectors_on", g35_connectors_on), ("g36_matrix_records", g36_matrix_records), ("g35_conversion_source", g35_conversion_source), ("g35_claim_flag", g35_claim_flag), ("g35_audience_sim_reset", g35_audience_sim_reset)):
        await step(name, fn)
    return ids, tokens, report


async def main():
    engine = create_async_engine(DB_URL)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    out = {"staff": 0, "external_login": 0, "external_walkthrough": 0, "twofa": 0, "twofa_missing_seed": 0}
    if ONLY:   # M52_SEED_ONLY: run just the named fixture steps against the existing seed; no users, no token/id files
        async with Session() as db:
            fx = await fixtures(db)
            _, tk, report = await seed_data_fixtures(db, fx, {"owner": await one(db, User, username="m52_owner")})
            await db.commit()
        for k, v in report.items():
            print(f"fixture {k}: {v}")
        await engine.dispose()
        return
    async with Session() as db:
        n_roles = (await db.execute(select(func.count()).select_from(Role).where(Role.name == "owner"))).scalar_one()
        if n_roles == 0:
            await seed_admin(db)          # permissions + the 42 system roles (SEED_INITIAL_ADMIN=false: no default admin)
        # earlier runs used @povu-demo.test, which pydantic's EmailStr refuses in API responses (the users and suppliers lists answered 500)
        from sqlalchemy import text as _t
        for tbl, cols in (("users", ["email"]), ("portal_users", ["email", "login_identifier"]), ("sp_users", ["email", "login_identifier"]), ("suppliers", ["email"]),
                          ("customers", ["email"]), ("hr_employees", ["email"]), ("portal_accounts", ["primary_contact_email"]), ("sp_accounts", ["primary_contact_email"])):
            for c in cols:
                await db.execute(_t(f"update {tbl} set {c}=replace({c}, '@povu-demo.test', '@povu-demo.example.com') where {c} like '%@povu-demo.test'"))
        fx = await fixtures(db)
        for rname in ROLE_DEFINITIONS:
            u = await upsert_user(db, rname, f"{rname}@povu-demo.example.com", f"M52 {title(rname)} (synthetic)", [rname])
            await seed_scopes(db, u, rname, fx)
            needs_2fa = rname in TWOFA_ROLES or any(p.startswith("finance.") for p in (ROLE_DEFINITIONS[rname]["permissions"] if ROLE_DEFINITIONS[rname]["permissions"] != "*" else ["finance.view"]))
            if needs_2fa and TOTP_SEED:
                await set_2fa(db, u)
                out["twofa"] += 1
            elif needs_2fa:
                out["twofa_missing_seed"] += 1
            out["staff"] += 1
        clash = {ep["key"] for ep in pm.EXTERNAL_PERSONAS} & set(ROLE_DEFINITIONS)   # both log in as m52_<key>: one would overwrite the other
        assert not clash, f"external persona keys reuse staff role names: {clash}"
        for ep in pm.EXTERNAL_PERSONAS:
            kind = ep["login"]["kind"]
            if kind == "anonymous":   # walkthrough_fixture (mcp_client) gets a role-less login too: its shell and DENY rows run as that user
                out["external_walkthrough"] += 1
                continue
            if kind == "portal":
                await seed_portal(db, ep, fx)
            elif kind == "supplier":
                await seed_supplier(db, ep)
            else:   # staff shell personas
                cr = await ensure_custom_role(db, ep["key"], (ep.get("staff") or {}).get("perms", []))
                roles_for = [cr] if cr else ([ep["login"]["role"]] if ep["login"].get("role") else [])
                u = await upsert_user(db, ep["key"], ep["email"], f"M52 {ep['name']}"[:250], roles_for)
                await link_staff(db, ep, u, fx)
                if TOTP_SEED and any(c.startswith("finance.") for c in (ep.get("staff") or {}).get("perms", [])):
                    await set_2fa(db, u)   # a finance right makes 2FA mandatory at sign-in
            out["external_login"] += 1
        # the advertising admin: account caps, members and LIVE activation are superuser-only in the app (ads.py _admin)
        adm = await upsert_user(db, "ads_admin", "ads-admin@povu-demo.example.com", "M52 Ads admin (synthetic superuser)", [])
        adm.is_superuser = True
        if TOTP_SEED:
            await set_2fa(db, adm)
        # SE-A3 a11y: one persona that must enrol an authenticator at sign-in (a finance right, no 2FA). Reset to pending on
        # every seed, so the enrolment page stays reachable after a run that completed enrolment.
        enrol_role = await ensure_custom_role(db, "enrol_pending", ["finance.view"])
        enrol = await upsert_user(db, "enrol_pending", "enrol-pending@povu-demo.example.com", "M52 2FA enrolment pending (synthetic)",
                                  [enrol_role] if enrol_role else [])
        pending = await one(db, User2FASettings, user_id=enrol.id)
        if pending is not None:
            await db.delete(pending)
        # LM-3 a11y: the gate reader page shows its camera scan button only once a reader is chosen
        from app.models.attendance_gate import AttendanceSite, AttendanceTerminal
        site = await get_or_create(db, AttendanceSite, {"name": "M52 POVU Nairobi depot gate"}, {"lat": -1.2921, "lng": 36.8219})
        term = await get_or_create(db, AttendanceTerminal, {"name": "M52 gate reader (entry)"}, {"site_id": site.id, "direction": "IN"})
        for tbl, rid in (("attendance_sites", site.id), ("attendance_terminals", term.id)):   # tenant tables: the column default is the platform company
            await db.execute(_t(f"update {tbl} set company_id = :c where id = :i"), {"c": fx["company"].id, "i": rid})
        # company resolution refuses a user without any UserCompanyAccess once a second company exists: every persona belongs to the default company
        # (company-member personas keep the role link_staff gave them)
        have = set((await db.execute(select(UserCompanyAccess.user_id))).scalars().all())
        for u in (await db.execute(select(User).where(User.username.startswith("m52_", autoescape=True)))).scalars():
            if u.id not in have:
                db.add(UserCompanyAccess(user_id=u.id, company_id=fx["company"].id, role=CompanyUserRole.ADMIN if u.is_superuser else CompanyUserRole.USER, is_default=True))
        await db.flush()
        tokens = await seed_public(db, fx)
        owner_user = await one(db, User, username="m52_owner")
        # the owner, the administrators and the support admin administer POVU-KE: the signer picker (e-signature), the users list and
        # impersonation show only the users a company ADMIN may manage (company_users.manageable_clause)
        for uname in ("m52_owner", "m52_admin", "m52_company_admin", "m52_impersonating_admin"):
            u = await one(db, User, username=uname)
            acc = u and await one(db, UserCompanyAccess, user_id=u.id, company_id=fx["company"].id)
            if acc is not None:
                acc.role = CompanyUserRole.ADMIN
        await db.flush()
        ids, more_tokens, report = await seed_data_fixtures(db, fx, {"owner": owner_user})
        tokens.update(more_tokens)
        report["saml_config"] = await seed_saml(db)
        await db.commit()
    out_dir = Path(os.environ.get("M52_TOKENS_DIR", HERE.parent.parent / "coordination" / "milestones" / "M52" / "personas" / "results"))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "_tokens.json").write_text(json.dumps(tokens))
    (out_dir / "_ids.json").write_text(json.dumps(ids))     # the matrix driver prefers these over list discovery
    for k, v in report.items():
        print(f"fixture {k}: {v}")   # synthetic, single-use links of the disposable DB
    await engine.dispose()
    print("persona seed done:", out)
    if out["twofa_missing_seed"]:
        print(f"note: {out['twofa_missing_seed']} staff personas need 2FA but M52_PERSONA_TOTP_SEED is not set; they will be asked to enrol at first sign-in.")


if __name__ == "__main__":
    asyncio.run(main())
