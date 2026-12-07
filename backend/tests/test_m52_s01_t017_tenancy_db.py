"""M52.S01.T017 multi-company row-level tenancy. DB part needs M52_T017_DB=1 on a disposable PostgreSQL migrated to 20261202_0088.

The app connects as a NON-superuser role (created here), because a superuser bypasses row level security even with FORCE. Two
synthetic companies A and B (plus the default company), users of each, and one user with access to both. Synthetic POVU data
only. The last test runs the migration downgrade/upgrade round trip on the same database, so it must stay last in this file.
"""
import asyncio
import os
import subprocess
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

RUN = os.environ.get("M52_T017_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (M52_T017_DB=1)")
ROLE, ROLE_PW = "m52t017_app", "m52app"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    APP_URL = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)
    os.environ["DATABASE_URL"] = APP_URL   # before any app import: the app really runs under row level security

BACKEND = Path(__file__).resolve().parents[1]
GRANTS = [f"GRANT USAGE ON SCHEMA public TO {ROLE}", f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {ROLE}",
          f"GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {ROLE}", f"GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {ROLE}"]


# ── generic synthetic row factory (superuser connection, explicit company_id) ──────────────────────────────────────────

async def _cols(c, table):
    rows = (await c.execute(text("""
        SELECT a.attname, format_type(a.atttypid, a.atttypmod) AS ftype, t.typname, t.typcategory, a.attnotnull, a.atthasdef,
               a.attgenerated <> '' AS gen, a.attidentity <> '' AS ident
        FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
        WHERE a.attrelid = CAST(:t AS regclass) AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum"""), {"t": table})).mappings().all()
    fks = {r[0]: r[1] for r in (await c.execute(text("""
        SELECT a.attname, cr.relname FROM pg_constraint k JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
        JOIN pg_class cr ON cr.oid = k.confrelid
        WHERE k.contype = 'f' AND array_length(k.conkey, 1) = 1 AND k.conrelid = CAST(:t AS regclass)"""), {"t": table})).all()}
    return rows, fks


async def make_row(c, table, cid, over=None, depth=0):
    """Insert one synthetic row into `table` for company `cid`, creating required parents recursively. Returns its id."""
    over = dict(over or {})
    rows, fks = await _cols(c, table)
    values, casts = {}, {}
    from app.db.tenancy import is_tenant
    for r in rows:
        n = r["attname"]
        if r["gen"] or r["ident"]:
            continue
        if n in over:
            values[n], casts[n] = over[n], r["ftype"]
            continue
        if n == "company_id":
            values[n], casts[n] = cid, "uuid"
            continue
        if r["atthasdef"] or not r["attnotnull"]:
            continue
        if n in fks:
            ref = fks[n]
            existing = None
            if depth < 6:
                q = f"SELECT id FROM {ref} " + (f"WHERE company_id = '{cid}' " if is_tenant(ref) else "") + "LIMIT 1"
                existing = (await c.execute(text(q))).scalar()
                if existing is None:
                    existing = await make_row(c, ref, cid, depth=depth + 1)
            values[n], casts[n] = existing, r["ftype"]
            continue
        cat, tn = r["typcategory"], r["typname"]
        cat = cat.decode() if isinstance(cat, bytes) else cat
        ft = r["ftype"]
        if tn == "uuid":
            v = uuid.uuid4()
        elif cat == "S":
            ln = int(ft[ft.index("(") + 1:-1]) if "(" in ft else 40
            v = ("t017" + uuid.uuid4().hex)[:max(1, ln)]
        elif cat == "N":
            v = 1
        elif cat == "B":
            v = False
        elif cat == "D":
            v = date.today() if tn == "date" else datetime.now(timezone.utc)
            if tn == "timestamp":
                v = datetime.now()
        elif cat == "E":
            v = (await c.execute(text("SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid WHERE t.typname = :t "
                                      "ORDER BY e.enumsortorder LIMIT 1"), {"t": tn})).scalar()
        elif tn in ("json", "jsonb"):
            v = "{}"
        elif cat == "A":
            v = "{}"
        else:
            v = "x"
        values[n], casts[n] = v, ft
    cols = ", ".join(f'"{k}"' for k in values)
    params = ", ".join(f"CAST(:p{i} AS {casts[k]})" for i, k in enumerate(values))
    binds = {f"p{i}": (str(v) if isinstance(v, (uuid.UUID, dict, list)) else v) for i, v in enumerate(values.values())}
    pk = "id" if any(r["attname"] == "id" for r in rows) else rows[0]["attname"]
    return (await c.execute(text(f"INSERT INTO {table} ({cols}) VALUES ({params}) RETURNING {pk}"), binds)).scalar()


async def orm_row(db, table, over=None, depth=0):
    """Insert one synthetic row through the ORM (so Python-side defaults apply) in the CURRENT company context; returns its pk."""
    import sqlalchemy as sa
    from app.db.base import Base
    from app.db.tenancy import is_tenant
    import app.models  # noqa: F401
    cls = next(m.class_ for m in Base.registry.mappers if m.local_table.name == table and m.inherits is None)
    over, kw = dict(over or {}), {}
    for col in cls.__table__.columns:
        key = next(p.key for p in cls.__mapper__.column_attrs if col in p.columns)
        if key in over:
            kw[key] = over[key]
            continue
        if col.name == "company_id" or col.nullable or col.default is not None or col.server_default is not None:
            continue
        t = col.type
        if col.foreign_keys:
            ref = next(iter(col.foreign_keys)).column.table.name
            kw[key] = await orm_row(db, ref, depth=depth + 1) if depth < 5 else None
        elif isinstance(t, sa.Enum):
            kw[key] = t.enums[0]
        elif isinstance(t, (sa.String, sa.Text)):
            n = getattr(t, "length", None) or 40
            kw[key] = ("t017" + uuid.uuid4().hex)[:n]
        elif isinstance(t, sa.Boolean):
            kw[key] = False
        elif isinstance(t, (sa.Integer, sa.Numeric, sa.Float)):
            kw[key] = 1
        elif isinstance(t, sa.DateTime):
            kw[key] = datetime.now(timezone.utc) if t.timezone else datetime.now()
        elif isinstance(t, sa.Date):
            kw[key] = date.today()
        elif isinstance(t, sa.JSON) or type(t).__name__ in ("JSONB", "JSON"):
            kw[key] = {}
        elif type(t).__name__ == "ARRAY":
            kw[key] = []
        elif "UUID" in type(t).__name__.upper():
            kw[key] = uuid.uuid4()
        else:
            kw[key] = "x"
    obj = cls(**kw)
    db.add(obj)
    await db.flush()
    return getattr(obj, cls.__mapper__.primary_key[0].key)


# ── the world: companies A and B, users, one row per module in each ──────────────────────────────────────────────────

CASES = [   # table, overrides builder(tag, suffix), list url, detail url or None
    ("customers", lambda t, s: {"code": f"T017-{t}-{s}", "name": f"POVU Outlet {t} {s}"}, "/api/v1/sales/customers/", "/api/v1/sales/customers/{id}"),
    ("crm_records", lambda t, s: {"company_name": f"POVU Lead {t} {s}"}, "/api/v1/crm/records", "/api/v1/crm/records/{id}"),
    ("hr_employees", lambda t, s: {"employee_code": f"E-{t}-{s}"}, "/api/v1/hr/employees/", "/api/v1/hr/employees/{id}"),
    ("journal_entries", lambda t, s: {"entry_number": f"JV-{t}-{s}"}, "/api/v1/finance/journal/", "/api/v1/finance/journal/{id}"),
    ("mkt_campaigns", lambda t, s: {"campaign_code": f"C-{t}-{s}", "campaign_name": f"POVU AllClean {t} {s}"}, "/api/v1/marketing/campaigns", "/api/v1/marketing/campaigns/{id}"),
    ("invoices", lambda t, s: {"invoice_no": f"INV-{t}-{s}"}, "/api/v1/sales/invoices/", "/api/v1/sales/invoices/{id}"),
    ("documents", lambda t, s: {"title": f"POVU SOP {t} {s}"}, "/api/v1/documents/", None),
]


async def _world(url):
    eng = create_async_engine(url)
    s = uuid.uuid4().hex[:8]
    w = {"suffix": s}
    async with eng.begin() as c:
        w["default"] = (await c.execute(text("SELECT id FROM companies ORDER BY is_default DESC, created_at LIMIT 1"))).scalar()
        for tag in ("A", "B"):
            w[tag] = await make_row(c, "companies", None, {"name": f"POVU {tag} {s}", "short_code": f"{tag}{s}"[:20], "is_default": False, "is_active": True})
        perm = (await c.execute(text("SELECT id FROM permissions WHERE code = '*'"))).scalar()
        if perm is None:
            perm = await make_row(c, "permissions", None, {"code": "*", "name": "all", "module": "all", "action": "all", "is_active": True})
        role = await make_row(c, "roles", None, {"name": f"t017-all-{s}", "is_active": True})
        await c.execute(text("INSERT INTO role_permission (role_id, permission_id) VALUES (:r, :p)"), {"r": role, "p": perm})
        weak = await make_row(c, "roles", None, {"name": f"t017-weak-{s}", "is_active": True})
        for code in ("users.impersonate", "users.view"):
            pid = (await c.execute(text("SELECT id FROM permissions WHERE code = :c"), {"c": code})).scalar()
            if pid is None:
                pid = await make_row(c, "permissions", None, {"code": code, "name": code, "module": "users", "action": code.split(".")[1], "is_active": True})
            await c.execute(text("INSERT INTO role_permission (role_id, permission_id) VALUES (:r, :p)"), {"r": weak, "p": pid})
        for name in ("ua", "ub", "udual", "unone", "usup", "uadmin", "uview", "ux", "uweak", "ubonly"):
            uid = await make_row(c, "users", None, {"email": f"{name}-{s}@povu-demo.example.com", "username": f"{name}{s}",
                                                    "is_active": True, "is_superuser": name == "usup",
                                                    "hashed_password": __import__("app.core.security", fromlist=["x"]).hash_password("Povu-Real-7341!ab")})
            if name == "uweak":   # an administrator of company A with only a few rights
                await c.execute(text("INSERT INTO user_role (user_id, role_id, company_id) VALUES (:u, :r, :c)"), {"u": uid, "r": weak, "c": w["A"]})
            else:
                await c.execute(text("INSERT INTO user_role (user_id, role_id, company_id) VALUES (:u, :r, :c)"),
                                {"u": uid, "r": role, "c": w["A"] if name == "ux" else w["B"] if name == "ubonly" else None})   # ux: role in A only; ubonly: in B only
            w[name] = uid
            if name == "usup":   # privileged accounts must have an authenticator app (M50 S4 policy)
                await c.execute(text("INSERT INTO user_2fa_settings (id, user_id, is_enabled, method, secret_key) "
                                     "VALUES (gen_random_uuid(), :u, true, 'TOTP', 'JBSWY3DPEHPK3PXP')"), {"u": uid})
        for u, comp, dflt, crole in (("ua", "A", True, "USER"), ("ub", "B", True, "USER"), ("udual", "A", True, "USER"), ("udual", "B", False, "USER"),
                                     ("uadmin", "A", True, "ADMIN"), ("uview", "A", True, "VIEWER"), ("ux", "A", True, "USER"), ("ux", "B", False, "USER"),
                                     ("uweak", "A", True, "ADMIN"), ("ubonly", "A", True, "USER")):
            await c.execute(text("INSERT INTO user_company_access (id, user_id, company_id, role, is_default, created_at, updated_at) "
                                 "VALUES (gen_random_uuid(), :u, :c, CAST(:r AS companyuserrole), :d, now(), now())"),
                            {"u": w[u], "c": w[comp], "d": dflt, "r": crole})
    await eng.dispose()
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal, engine
    w["rows"] = {}
    for tag in ("A", "B"):
        with company_context(w[tag]):
            async with AsyncSessionLocal() as db:
                for table, over, _l, _d in CASES:
                    w["rows"][(table, tag)] = await orm_row(db, table, over(tag, s))
                await db.commit()
    await engine.dispose()
    return w


async def _ensure_role():
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        await c.execute(text(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN "
                             f"CREATE ROLE {ROLE} LOGIN PASSWORD '{ROLE_PW}' NOSUPERUSER NOBYPASSRLS; END IF; END $$"))
        for g in GRANTS:
            await c.execute(text(g))
        from app.db import tenancy as _T
        await c.run_sync(lambda b: _T.revoke_app_role_writes(b, ROLE))   # T018 R1: same revokes as migration 0091 / ensure_app_role.py
    await eng.dispose()


@pytest.fixture(scope="module", autouse=True)
def _role():
    if RUN:
        asyncio.run(_ensure_role())


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("M52_T017_DB not set")
    return asyncio.run(_world(SUPER_URL))


@pytest.fixture(autouse=True)
async def _dispose():
    yield
    if RUN:
        from app.db.session import engine
        await engine.dispose()


def _cookie(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    return {settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)}


def client(user_id=None, company=None, cookie_company=None):
    from app.main import app
    headers = {"X-Company-Id": str(company)} if company else {}
    cookies = _cookie(user_id) if user_id else {}
    if cookie_company:
        cookies["erp_company"] = str(cookie_company)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t017.test", headers=headers, cookies=cookies)


# ── classification, policy coverage, role ────────────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_app_role_is_not_a_superuser_and_the_startup_check_warns_for_one(caplog):
    from app.core.tenant_context import warn_if_superuser
    from app.db.session import engine
    async with engine.connect() as c:
        assert (await c.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"))).first() == (False, False)
        caplog.clear()
        await c.run_sync(warn_if_superuser)
        assert not [r for r in caplog.records if r.levelname == "CRITICAL"]
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        caplog.clear()
        await c.run_sync(warn_if_superuser)
        assert [r for r in caplog.records if r.levelname == "CRITICAL" and "SUPERUSER" in r.getMessage()]
    await sup.dispose()


@DB
@pytest.mark.asyncio
async def test_every_table_is_classified_and_every_tenant_table_has_a_forced_policy():
    from app.db import tenancy as T
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        rows = (await c.execute(text(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
            "EXISTS (SELECT 1 FROM pg_policies p WHERE p.tablename = c.relname AND p.policyname = 'tenant_isolation') AS pol, "
            "EXISTS (SELECT 1 FROM information_schema.columns k WHERE k.table_name = c.relname AND k.table_schema = 'public' "
            "AND k.column_name = 'company_id' AND k.is_nullable = 'NO') AS nn "
            "FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','p')"))).all()
    await sup.dispose()
    names = {r[0] for r in rows}
    assert set(T.GLOBAL_TABLES) <= names, set(T.GLOBAL_TABLES) - names
    tenant = [r for r in rows if T.is_tenant(r[0])]
    assert len(tenant) > 900
    assert [r[0] for r in tenant if not (r[1] and r[2] and r[3] and r[4])] == []
    assert [r[0] for r in rows if T.is_global(r[0]) and (r[1] or r[3])] == []
    from app.db.base import Base
    import app.models  # noqa: F401
    assert all(T.is_global(t) or T.is_tenant(t) or T.is_hybrid(t) for t in Base.metadata.tables)


# ── isolation through the API ────────────────────────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
async def test_user_of_a_sees_only_a_and_user_of_b_only_b(world, case):
    table, _o, list_url, detail_url = case
    a_id, b_id = str(world["rows"][(table, "A")]), str(world["rows"][(table, "B")])
    async with client(world["ua"]) as ca, client(world["ub"]) as cb:
        la, lb = await ca.get(list_url), await cb.get(list_url)
        assert la.status_code == 200 and lb.status_code == 200, (la.text[:300], lb.text[:300])
        assert a_id in la.text and b_id not in la.text
        assert b_id in lb.text and a_id not in lb.text
        if detail_url:
            assert (await ca.get(detail_url.format(id=a_id))).status_code == 200
            assert (await ca.get(detail_url.format(id=b_id))).status_code == 404
            assert (await cb.get(detail_url.format(id=a_id))).status_code == 404


@DB
@pytest.mark.asyncio
async def test_search_and_export_and_report_stay_inside_the_active_company(world):
    s = world["suffix"]
    sup = create_async_engine(SUPER_URL)
    async with sup.begin() as c:
        for tag in ("A", "B"):
            await make_row(c, "audit_logs", world[tag], {"event_type": "T017_EXPORT", "module": "t017", "target_name": f"AUD-{tag}-{s}"})
    await sup.dispose()
    async with client(world["ua"]) as ca:
        hits = (await ca.get("/api/v1/search/", params={"q": "POVU Outlet", "limit": 15})).text
        assert f"POVU Outlet A {s}" in hits and f"POVU Outlet B {s}" not in hits
        exp = await ca.get("/api/v1/audit/export", params={"module": "t017"})
        assert exp.status_code == 200 and f"AUD-A-{s}" in exp.text and f"AUD-B-{s}" not in exp.text
        rep = await ca.get("/api/v1/crm/reports/pipeline")
        assert rep.status_code == 200 and f"POVU Lead B {s}" not in rep.text


@DB
@pytest.mark.asyncio
async def test_a_write_into_b_is_refused_and_a_write_to_b_rows_by_id_changes_nothing(world):
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from sqlalchemy.exc import DBAPIError
    b_cust = world["rows"][("customers", "B")]
    with company_context(world["A"]):
        async with AsyncSessionLocal() as db:
            res = await db.execute(text("UPDATE customers SET name = 'hijacked' WHERE id = :i"), {"i": b_cust})
            assert res.rowcount == 0
            res = await db.execute(text("DELETE FROM customers WHERE id = :i"), {"i": b_cust})
            assert res.rowcount == 0
            await db.commit()
        async with AsyncSessionLocal() as db:   # explicit foreign company on insert: WITH CHECK refuses
            with pytest.raises(DBAPIError, match="row-level security"):
                await db.execute(text("INSERT INTO customers (id, code, name, channel, payment_terms_days, currency, is_active, is_prepaid, company_id) "
                                      "VALUES (gen_random_uuid(), :c, 'x', 'RETAIL', 30, 'KES', true, false, :b)"),
                                 {"c": f"X-{uuid.uuid4().hex[:8]}", "b": world["B"]})
    async with client(world["ua"]) as ca:
        assert (await ca.patch(f"/api/v1/sales/customers/{b_cust}", json={"name": "hijacked"},
                               headers={"Origin": "http://localhost:3000"})).status_code in (404, 403)
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        assert (await c.execute(text("SELECT name FROM customers WHERE id = :i"), {"i": b_cust})).scalar() != "hijacked"
    await sup.dispose()


@DB
@pytest.mark.asyncio
async def test_a_new_row_through_the_api_belongs_to_the_active_company(world):
    s = uuid.uuid4().hex[:6]
    async with client(world["udual"], company=world["B"]) as c:
        r = await c.post("/api/v1/sales/customers/", json={"code": f"NEW-{s}", "name": f"POVU New {s}", "channel": "RETAIL",
                                                           "payment_terms_days": 30, "currency": "KES"},
                         headers={"Origin": "http://localhost:3000"})
        assert r.status_code in (200, 201), r.text[:300]
        cid = r.json()["id"]
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        assert str((await c.execute(text("SELECT company_id FROM customers WHERE id = :i"), {"i": cid})).scalar()) == str(world["B"])
    await sup.dispose()


# ── active company resolution ────────────────────────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_dual_user_switches_company_by_header_cookie_and_default(world):
    url = "/api/v1/sales/customers/"
    a_id, b_id = str(world["rows"][("customers", "A")]), str(world["rows"][("customers", "B")])
    async with client(world["udual"]) as c:                                      # default access row = A
        t = (await c.get(url)).text
        assert a_id in t and b_id not in t
    async with client(world["udual"], company=world["B"]) as c:
        t = (await c.get(url)).text
        assert b_id in t and a_id not in t
    async with client(world["udual"], cookie_company=world["B"]) as c:
        t = (await c.get(url)).text
        assert b_id in t and a_id not in t


@DB
@pytest.mark.asyncio
async def test_companies_mine_lists_only_my_companies_and_marks_the_active_one(world):
    async with client(world["udual"], company=world["B"]) as c:
        r = await c.get("/api/v1/companies/mine")
        assert r.status_code == 200
        got = {x["id"]: x for x in r.json()}
        assert set(got) == {str(world["A"]), str(world["B"])}
        assert got[str(world["B"])]["active"] is True and got[str(world["A"])]["active"] is False
    async with client(world["ua"]) as c:
        assert [x["id"] for x in (await c.get("/api/v1/companies/mine")).json()] == [str(world["A"])]


@DB
@pytest.mark.asyncio
async def test_invalid_company_choice_is_403(world):
    url = "/api/v1/sales/customers/"
    async with client(world["ua"], company=world["B"]) as c:                    # no access to B
        assert (await c.get(url)).status_code == 403
    async with client(world["ua"], company=uuid.uuid4()) as c:                  # unknown company
        assert (await c.get(url)).status_code == 403
    async with client(world["ua"]) as c:
        assert (await c.get(url, headers={"X-Company-Id": "not-a-uuid"})).status_code == 403
    async with client(world["unone"]) as c:                                     # no access row and several companies exist
        assert (await c.get(url)).status_code == 403
    from types import SimpleNamespace
    from app.core.deps import resolve_company_id
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:                                       # a superuser may pick any company (the API also wants 2FA for them)
        sup = SimpleNamespace(id=world["usup"], is_superuser=True)
        for comp in (world["A"], world["B"]):
            req = SimpleNamespace(headers={"x-company-id": str(comp)}, cookies={})
            assert await resolve_company_id(db, req, sup) == comp
        assert await resolve_company_id(db, SimpleNamespace(headers={}, cookies={}), sup) == world["default"]


# ── jobs, public realm, raw SQL, pooled connections ──────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_jobs_run_once_per_company_with_that_companys_context(world):
    from app.core.tenant_context import each_company, for_each_company
    from app.db.session import AsyncSessionLocal

    async def count():
        async with AsyncSessionLocal() as db:
            return (await db.execute(text("SELECT count(*) FILTER (WHERE name LIKE :p), count(DISTINCT company_id) FROM customers"),
                                     {"p": f"POVU Outlet % {world['suffix']}"})).first()

    out = await for_each_company(count)
    assert out[world["A"]] == (1, 1) and out[world["B"]] == (1, 1)   # one of the synthetic rows, and every visible row has the one company
    seen = []
    async for cid in each_company():
        seen.append(((await count())[0], cid))
    assert {c for _n, c in seen} >= {world["A"], world["B"]} and all(n <= 1 for n, _c in seen)

    async def boom():
        raise RuntimeError("company failed")
    res = await for_each_company(boom)
    assert all(isinstance(v, RuntimeError) for v in res.values()) and len(res) >= 3   # one failure never stops the others


def test_every_lifespan_loop_runs_per_company():
    """Structural guard: each background loop either iterates companies or is the documented default-company one."""
    import re
    root = BACKEND / "app"
    loops = {"cbk_rates": "run_cbk_rates", "email_mailbox_service": "run_mailbox_sync", "calendar_sync_service": "run_calendar_sync",
             "booking_service": "run_reminders", "quota_service": "run_weekly_snapshots", "transcription_service": "run_pending",
             "crm_chat_service": "run_purge", "approval_inbox_service": "run_approval_notifier"}
    for mod, fn in loops.items():
        src = (root / "services" / f"{mod}.py").read_text(encoding="utf-8")
        body = src[src.index(f"async def {fn}"):]
        assert "each_company()" in body.split("await asyncio.sleep")[0], fn
    assert "for_each_company(fn)" in (root / "services" / "crm_automation_service.py").read_text(encoding="utf-8")   # crm chain + hub tick
    assert "for_each_company(_process_cycle" in (root / "services" / "webhook_dispatcher.py").read_text(encoding="utf-8")
    assert "_company_of_message" in (root / "services" / "mqtt_bridge.py").read_text(encoding="utf-8")
    assert re.search(r"public_resolver import public_scope_dependency", (root / "core" / "module_registry.py").read_text(encoding="utf-8"))


@DB
@pytest.mark.asyncio
async def test_public_token_and_slug_resolve_the_rows_own_company(world):
    s = world["suffix"]
    sup = create_async_engine(SUPER_URL)
    slugs = {}
    async with sup.begin() as c:
        for tag in ("A", "B"):
            slugs[tag] = f"t017-{tag.lower()}-{s}"
            await make_row(c, "kb_articles", world[tag], {"slug": slugs[tag], "title": f"POVU Help {tag} {s}", "status": "PUBLISHED",
                                                          "is_internal_only": False, "access_level": "all"})
            await make_row(c, "crm_lead_forms", world[tag], {"slug": f"lf-{tag.lower()}-{s}", "name": f"POVU form {tag}", "is_active": True}) \
                if False else None
    await sup.dispose()
    async with client() as anon:                                              # no session at all: the row decides the company
        for tag in ("A", "B"):
            r = await anon.get(f"/api/v1/public/kb/articles/{slugs[tag]}")
            assert r.status_code == 200 and f"POVU Help {tag} {s}" in r.text
        fb = await anon.post(f"/api/v1/public/kb/articles/{slugs['B']}/feedback", json={"helpful": True, "comment": "t017"},
                             headers={"Origin": "http://localhost:3000"})
        assert fb.status_code == 202
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:   # the feedback row was written into B, the company of the article, not into the default company
        assert str((await c.execute(text("SELECT company_id FROM kb_article_feedback WHERE comment = 't017' ORDER BY created_at DESC LIMIT 1"))).scalar()) == str(world["B"])
    await sup.dispose()


@DB
@pytest.mark.asyncio
async def test_a_new_company_gets_its_own_chart_of_accounts(world):
    from app.api.v1.endpoints.company import _seed_company_books
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as sdb:
        await _seed_company_books(sdb, world["A"])
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        mine = (await c.execute(text("SELECT count(*) FROM chart_of_accounts WHERE company_id = :c"), {"c": world["A"]})).scalar()
        other = (await c.execute(text("SELECT count(*) FROM chart_of_accounts WHERE company_id = :c"), {"c": world["B"]})).scalar()
        dup = (await c.execute(text("SELECT count(*) FROM (SELECT company_id, code FROM chart_of_accounts GROUP BY 1, 2 HAVING count(*) > 1) d"))).scalar()
    await sup.dispose()
    assert mine > 20 and other == 0 and dup == 0
    b_code = f"ZB{world['suffix']}"[:20]
    sup = create_async_engine(SUPER_URL)
    async with sup.begin() as c:
        await make_row(c, "chart_of_accounts", world["B"], {"code": b_code, "name": f"POVU B only {world['suffix']}"})
    await sup.dispose()
    async with client(world["ua"]) as c:
        r = await c.get("/api/v1/finance/coa/")
        assert r.status_code == 200, r.text[:300]                      # A's own chart is readable ...
        codes = [a["code"] for a in r.json()]
        assert len(codes) > 20 and b_code not in codes                 # ... and company B's account is not in it


@DB
@pytest.mark.asyncio
async def test_startup_gives_every_company_the_standard_books(world):
    """Owner 2026-12-07: a company created outside the company API (seed script, older company) had no chart, so posting rules
    could not be proposed (422 'Account 1100 is missing'). Startup now seeds the standard books for every active company."""
    from app.db.seed_finance import seed_all_company_books
    q = "SELECT count(*) FROM chart_of_accounts WHERE company_id = :c"
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        t0 = (await c.execute(text("SELECT (clock_timestamp() AT TIME ZONE 'UTC') - interval '5 seconds'"))).scalar()
    await sup.dispose()
    try:
        await _seed_all_and_check(world, q, seed_all_company_books)
    finally:   # later tests downgrade through 0088, which needs business keys unique across companies: remove what this test added
        sup = create_async_engine(SUPER_URL)
        async with sup.begin() as c:
            for t in ("accounting_periods", "fiscal_years", "cost_centers", "chart_of_accounts"):
                if t == "chart_of_accounts":   # children before parents
                    await c.execute(text("DELETE FROM chart_of_accounts WHERE created_at >= :t AND parent_id IS NOT NULL"), {"t": t0})
                await c.execute(text(f"DELETE FROM {t} WHERE created_at >= :t"), {"t": t0})
        await sup.dispose()


async def _seed_all_and_check(world, q, seed_all_company_books):
    assert await seed_all_company_books() >= 2
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        first = {t: (await c.execute(text(q), {"c": world[t]})).scalar() for t in ("A", "B")}
    await sup.dispose()
    await seed_all_company_books()                                   # idempotent: nothing added the second time
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        again = {t: (await c.execute(text(q), {"c": world[t]})).scalar() for t in ("A", "B")}
        dup = (await c.execute(text("SELECT count(*) FROM (SELECT company_id, code FROM chart_of_accounts GROUP BY 1, 2 HAVING count(*) > 1) d"))).scalar()
        has_1100 = (await c.execute(text("SELECT count(*) FROM chart_of_accounts WHERE code = '1100' AND company_id = :c"), {"c": world["B"]})).scalar()
    await sup.dispose()
    assert first["B"] > 20 and has_1100 == 1 and again == first and dup == 0, (first, again)


@DB
@pytest.mark.asyncio
async def test_portal_realm_user_acts_in_the_company_of_their_account(world):
    """The signed realm cookie names the person; their own row (not the client) decides the company."""
    import jwt
    from datetime import timedelta
    from app.core.config import settings
    from app.core.external_auth import COOKIES, _fingerprint
    from app.core.security import ALGORITHM
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    s = world["suffix"]
    users = {}
    for tag in ("A", "B"):
        with company_context(world[tag]):
            async with AsyncSessionLocal() as db:
                acc = await orm_row(db, "portal_accounts", {"account_code": f"PA-{tag}-{s}", "portal_status": "ACTIVE"})
                users[tag] = await orm_row(db, "portal_users", {"portal_account_id": acc, "email": f"p{tag}{s}@povu-demo.example.com",
                                                                  "login_identifier": f"p{tag}{s}", "password_hash": "x", "is_active": True})
                await db.commit()
    for tag in ("A", "B"):
        token = jwt.encode({"sub": str(users[tag]), "realm": "portal", "pwf": _fingerprint("x"), "jti": uuid.uuid4().hex,
                            "exp": datetime.now(timezone.utc) + timedelta(hours=1)}, settings.SECRET_KEY, algorithm=ALGORITHM)
        from app.main import app
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t017.test",
                                     cookies={COOKIES["portal"]: token}, headers={"X-Company-Id": str(world["A" if tag == "B" else "B"])}) as c:
            r = await c.get("/api/v1/portal-self/me")   # a client-supplied company header is ignored in this realm
            assert r.status_code == 200 and f"p{tag}{s}@povu-demo.example.com" in r.text, r.text[:300]


@DB
@pytest.mark.asyncio
async def test_raw_sql_and_direct_connections_are_isolated_and_context_is_per_transaction(world):
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal, engine
    q = text("SELECT count(*) FROM customers WHERE name LIKE :p")
    p = {"p": f"POVU Outlet % {world['suffix']}"}
    with company_context(world["A"]):
        async with AsyncSessionLocal() as db:
            assert (await db.execute(q, p)).scalar() == 1
            assert (await db.execute(text("SELECT count(*) FROM customers WHERE company_id = :b"), {"b": world["B"]})).scalar() == 0
        async with engine.connect() as raw:                                    # engine.connect() used directly: stamped as well
            assert (await raw.execute(q, p)).scalar() == 1
            assert str((await raw.execute(text("SELECT current_setting('app.company_id')"))).scalar()) == str(world["A"])
            await raw.rollback()
            with company_context(world["B"]):                                  # a new transaction on the SAME pooled connection
                assert str((await raw.execute(text("SELECT current_setting('app.company_id')"))).scalar()) == str(world["B"])
                assert (await raw.execute(q, p)).scalar() == 1
    async with AsyncSessionLocal() as db:                                      # nothing leaked into the next borrower: default company
        assert str((await db.execute(text("SELECT current_setting('app.company_id')"))).scalar()) == str(world["default"])
        assert (await db.execute(q, p)).scalar() == 0


@DB
@pytest.mark.asyncio
async def test_business_keys_are_unique_per_company_and_public_keys_stay_global(world):
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        defs = {r[0]: r[1] for r in (await c.execute(text(
            "SELECT tablename || '.' || indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND indexdef LIKE 'CREATE UNIQUE%'"))).all()}
        by_table = {}
        for k, v in defs.items():
            by_table.setdefault(k.split(".")[0], []).append(v)
        assert any("(company_id, code)" in d for d in by_table["customers"])
        assert any("company_id" in d and "series" in d.lower() or "company_id" in d for d in by_table["number_series"])
        assert any("(slug)" in d or "slug" in d and "company_id" not in d for d in by_table["kb_articles"])   # public lookup key stays global
        n = (await c.execute(text("SELECT count(*) FROM m52_tenancy_log WHERE kind IN ('unique_index','unique_constraint')"))).scalar()
        assert n > 300
    await sup.dispose()
    # the same customer code in both companies is allowed, twice in one company is not
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from sqlalchemy.exc import IntegrityError
    code = f"DUP-{uuid.uuid4().hex[:6]}"
    ins = text("INSERT INTO customers (id, code, name, channel, payment_terms_days, currency, is_active, is_prepaid) "
               "VALUES (gen_random_uuid(), :c, 'POVU dup', 'RETAIL', 30, 'KES', true, false)")
    for tag in ("A", "B"):
        with company_context(world[tag]):
            async with AsyncSessionLocal() as db:
                await db.execute(ins, {"c": code})
                await db.commit()
    with company_context(world["A"]):
        async with AsyncSessionLocal() as db:
            with pytest.raises(IntegrityError):
                await db.execute(ins, {"c": code})


# ── remediation tests (independent review) ─────────────────────────────────────────────────────────────────────────────

STRONG_PW = "Povu-Test-4829!xq"


@DB
@pytest.mark.asyncio
async def test_h1_company_admin_manages_only_users_whose_every_company_is_theirs(world):
    """uadmin is ADMIN of A only. ua (A only) is theirs; ub (B), udual / ux (A and B) and the superuser are not."""
    async with client(world["uadmin"]) as c:
        listed = (await c.get("/api/v1/users/", params={"limit": 200})).json()
        ids = {u["id"] for u in listed["items"]}
        assert str(world["ua"]) in ids and str(world["uview"]) in ids
        assert not ids & {str(world[x]) for x in ("ub", "udual", "ux", "usup", "unone")}
        h = {"Origin": "http://localhost:3000"}
        for other in ("ub", "udual", "ux", "usup"):
            uid = world[other]
            assert (await c.get(f"/api/v1/users/{uid}")).status_code == 404
            assert (await c.patch(f"/api/v1/users/{uid}", json={"full_name": "x"}, headers=h)).status_code == 404
            assert (await c.post(f"/api/v1/users/{uid}/reset-password", json={"new_password": STRONG_PW}, headers=h)).status_code == 404
            assert (await c.put(f"/api/v1/users/{uid}/roles", json={"role_ids": []}, headers=h)).status_code == 404
            assert (await c.post(f"/api/v1/users/{uid}/deactivate", headers=h)).status_code == 404
        assert (await c.post(f"/api/v1/users/{world['ua']}/reset-password", json={"new_password": STRONG_PW}, headers=h)).status_code == 204


@DB
@pytest.mark.asyncio
async def test_h1_roles_are_assigned_per_company_and_resolved_for_the_active_company(world):
    url = "/api/v1/sales/customers/"
    async with client(world["ux"], company=world["A"]) as c:        # ux holds the all-rights role in A only
        assert (await c.get(url)).status_code == 200
    async with client(world["ux"], company=world["B"]) as c:
        assert (await c.get(url)).status_code == 403
    # assigning roles through the API writes the ACTIVE company's rows only
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        role = (await c.execute(text("SELECT role_id FROM user_role WHERE user_id = :u"), {"u": world["ux"]})).scalar()
    async with client(world["uadmin"]) as c:
        r = await c.put(f"/api/v1/users/{world['ua']}/roles", json={"role_ids": [str(role)]}, headers={"Origin": "http://localhost:3000"})
        assert r.status_code == 200, r.text[:300]
    async with sup.connect() as c:
        rows = (await c.execute(text("SELECT company_id FROM user_role WHERE user_id = :u AND role_id = :r"), {"u": world["ua"], "r": role})).scalars().all()
    await sup.dispose()
    assert str(world["A"]) in {str(x) for x in rows}


@DB
@pytest.mark.asyncio
async def test_h1_only_superusers_define_roles(world):
    async with client(world["uadmin"]) as c:
        h = {"Origin": "http://localhost:3000"}
        assert (await c.post("/api/v1/roles/", json={"name": f"t017-x-{uuid.uuid4().hex[:6]}"}, headers=h)).status_code == 403
        assert (await c.post("/api/v1/roles/permissions", json={"code": "x.y", "name": "x", "module": "x", "action": "y"}, headers=h)).status_code in (403, 404, 405)


@DB
@pytest.mark.asyncio
async def test_h4_company_viewer_reads_but_never_writes(world):
    from types import SimpleNamespace
    from app.core.access_control import has_permission
    async with client(world["uview"]) as c:
        assert (await c.get("/api/v1/sales/customers/")).status_code == 200
        r = await c.post("/api/v1/sales/customers/", json={"code": f"V-{uuid.uuid4().hex[:6]}", "name": "POVU viewer", "channel": "RETAIL",
                                                           "payment_terms_days": 30, "currency": "KES"}, headers={"Origin": "http://localhost:3000"})
        assert r.status_code == 403 and r.json()["code"] == "company_read_only", r.text[:300]
    viewer = SimpleNamespace(is_superuser=False, _company_role="VIEWER", roles=[SimpleNamespace(
        is_active=True, permissions=[SimpleNamespace(code="*", is_active=True)])])
    assert has_permission(viewer, "sales.view") and has_permission(viewer, "finance.export")
    assert not has_permission(viewer, "sales.create") and not has_permission(viewer, "inventory.edit")


@DB
@pytest.mark.asyncio
async def test_h2_system_config_is_per_company_with_platform_rows_shared(world):
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import discount_approval_service as das
    from sqlalchemy.exc import DBAPIError
    key = das.LIMIT_KEY
    for tag, v in (("A", "5"), ("B", "20")):
        with company_context(world[tag]):
            async with AsyncSessionLocal() as db:
                await db.execute(text("INSERT INTO system_configs (id, key, value, category, is_editable, created_at, updated_at) "
                                      "VALUES (gen_random_uuid(), :k, :v, 'FINANCE', true, now(), now())"), {"k": key, "v": v})
                await db.commit()
    for tag, v in (("A", "5"), ("B", "20")):
        with company_context(world[tag]):
            async with AsyncSessionLocal() as db:
                assert str(await das.limit_pct(db)) == v
    sup = create_async_engine(SUPER_URL)
    async with sup.begin() as c:   # a platform row (shared): readable by every company, writable by none of them
        await c.execute(text("INSERT INTO system_configs (id, key, value, category, is_editable, company_id, created_at, updated_at) "
                             "VALUES (gen_random_uuid(), 't017.platform', 'shared', 'SYSTEM', false, NULL, now(), now())"))
    await sup.dispose()
    for tag in ("A", "B"):
        with company_context(world[tag]):
            async with AsyncSessionLocal() as db:
                assert (await db.execute(text("SELECT value FROM system_configs WHERE key = 't017.platform'"))).scalar() == "shared"
                assert (await db.execute(text("UPDATE system_configs SET value = 'x' WHERE key = 't017.platform'"))).rowcount == 0
                assert (await db.execute(text("DELETE FROM system_configs WHERE key = 't017.platform'"))).rowcount == 0
                with pytest.raises(DBAPIError, match="row-level security"):
                    await db.execute(text("INSERT INTO system_configs (id, key, value, category, is_editable, company_id, created_at, updated_at) "
                                          "VALUES (gen_random_uuid(), 't017.sneaky', 'x', 'SYSTEM', false, NULL, now(), now())"))


@DB
@pytest.mark.asyncio
async def test_h2_provider_credentials_never_cross_companies(world):
    from app.core.config import settings
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import provider_credentials as pc
    for tag, code in (("A", "174379"), ("B", "600111")):
        with company_context(world[tag]):
            async with AsyncSessionLocal() as db:
                await pc.save(db, "mpesa", {"shortcode": code}, None)
                await db.commit()
    seen = {}
    for tag in ("A", "B"):
        with company_context(world[tag]):
            seen[tag] = settings.MPESA_SHORTCODE
            async with AsyncSessionLocal() as db:
                st = {f["field"]: f for p in await pc.status(db) if p["provider"] == "mpesa" for f in p["fields"]}
                assert st["shortcode"]["value"] == seen[tag]
    assert seen == {"A": "174379", "B": "600111"}
    with company_context(world["default"]):
        assert settings.MPESA_SHORTCODE not in ("174379", "600111")   # a third company has neither


@DB
@pytest.mark.asyncio
async def test_h3_site_key_and_kb_do_not_cross_between_companies(world):
    from starlette.requests import Request
    from app.core import public_resolver as pr
    s = world["suffix"]
    key = f"site{s[:6]}"
    sup = create_async_engine(SUPER_URL)
    async with sup.begin() as c:
        for tag in ("A", "B"):
            await make_row(c, "cms_sites", world[tag], {"key": key, "name": f"POVU site {tag}", "domain": f"{tag.lower()}-{s}.povu-demo.example.com"})
            await make_row(c, "kb_articles", world[tag], {"slug": f"kb-{tag.lower()}-{s}", "title": f"POVU Guide {tag} {s}", "status": "PUBLISHED",
                                                         "is_internal_only": False, "access_level": "all", "content_md": "x", "summary": f"sum {tag}"})
    await sup.dispose()

    def req(path, host=None, method="GET"):
        headers = [(b"host", b"api.test")] + ([(b"origin", f"https://{host}".encode())] if host else [])
        return Request({"type": "http", "method": method, "path": path, "headers": headers, "query_string": b"", "client": ("1.1.1.1", 1)})

    ra = await pr.resolve(req(f"/api/v1/public/cms/site/{key}/page", f"a-{s}.povu-demo.example.com"))
    rb = await pr.resolve(req(f"/api/v1/public/cms/site/{key}/page", f"b-{s}.povu-demo.example.com"))
    assert (ra, rb) == (world["A"], world["B"])
    # the same key without a domain is ambiguous across companies: the NIL (empty) company, never a guess
    from app.core.tenant_context import current_company_id
    dep_req = req(f"/api/v1/public/cms/site/{key}/page")
    await pr.public_scope_dependency(dep_req)
    assert current_company_id.get() == pr.NIL
    current_company_id.set(None)
    # KB search per site: A's site sees A's guide only, B's site B's only, no site (two+ companies) nothing
    async with client() as c:
        a = (await c.get("/api/v1/public/kb/search", params={"q": "POVU Guide"}, headers={"Origin": f"https://a-{s}.povu-demo.example.com"})).text
        b = (await c.get("/api/v1/public/kb/search", params={"q": "POVU Guide"}, headers={"Origin": f"https://b-{s}.povu-demo.example.com"})).text
        none = (await c.get("/api/v1/public/kb/search", params={"q": "POVU Guide"})).text
    assert f"kb-a-{s}" in a and f"kb-b-{s}" not in a
    assert f"kb-b-{s}" in b and f"kb-a-{s}" not in b
    assert f"kb-a-{s}" not in none and f"kb-b-{s}" not in none


@DB
@pytest.mark.asyncio
async def test_h3_web_visitors_are_per_company_and_bypass_is_off_in_handlers(world):
    s = world["suffix"]
    visitor = ("v" + uuid.uuid4().hex)[:32]
    body = '{"visitor": "%s", "analytics": true, "marketing": true}' % visitor
    ident = '{"visitor": "%s", "email": "visitor-%s@povu-demo.example.com"}' % (visitor, s)
    sup = create_async_engine(SUPER_URL)
    async with sup.begin() as c:
        for tag in ("A", "B"):
            await make_row(c, "cms_sites", world[tag], {"key": f"w{tag}{s[:5]}", "name": f"POVU web {tag}", "domain": f"w{tag.lower()}-{s}.povu-demo.example.com"})
    await sup.dispose()
    async with client() as c:
        for tag in ("a", "b"):
            r = await c.post("/api/v1/public/web/consent", content=body, headers={"Host": f"w{tag}-{s}.povu-demo.example.com"})
            assert r.status_code == 204, r.text[:200]
            r = await c.post("/api/v1/public/web/identify", content=ident, headers={"Host": f"w{tag}-{s}.povu-demo.example.com"})
            assert r.status_code == 200, r.text[:200]
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        got = {}
        for table in ("web_consents", "web_identities"):
            got[table] = {str(x) for x in (await c.execute(text(f"SELECT company_id FROM {table} WHERE company_id IN (:a, :b)"),
                                                           {"a": world["A"], "b": world["B"]})).scalars().all()}
    await sup.dispose()
    both = {str(world["A"]), str(world["B"])}
    assert got["web_consents"] == both and got["web_identities"] == both   # the same visitor id lives once per company


@DB
@pytest.mark.asyncio
async def test_m1_a_row_cannot_reference_another_companys_row(world):
    from app.services.tenancy_audit import cross_company_references
    from app.db.session import AsyncSessionLocal
    from sqlalchemy.exc import DBAPIError
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        cust_b = world["rows"][("customers", "B")]
        with pytest.raises(DBAPIError, match="cross-company reference"):
            await make_row(c, "sales_orders", world["A"], {"customer_id": cust_b})
        await c.rollback()
        # the audit finds a reference that got in anyway (trigger off during a bulk load)
        await c.execute(text("ALTER TABLE sales_orders DISABLE TRIGGER tr_company_refs"))
        so = await make_row(c, "sales_orders", world["A"], {"customer_id": cust_b})
        await c.execute(text("ALTER TABLE sales_orders ENABLE TRIGGER tr_company_refs"))
        await c.commit()
    from sqlalchemy.ext.asyncio import AsyncSession
    owner = create_async_engine(SUPER_URL)   # the audit needs the owner role: the application role sees only its own company
    async with AsyncSession(owner) as db:
        found = await cross_company_references(db)
    await owner.dispose()
    assert any(f["table"] == "sales_orders" and f["column"] == "customer_id" and str(so) in f["sample_ids"] for f in found)
    async with sup.begin() as c:
        await c.execute(text("DELETE FROM sales_orders WHERE id = :i"), {"i": so})
    await sup.dispose()


@DB
@pytest.mark.asyncio
async def test_m3_failed_sign_in_is_audited_in_the_users_own_company(world):
    async with client() as c:
        r = await c.post("/api/v1/auth/login", data={"username": f"ub{world['suffix']}", "password": "definitely-wrong"})
        assert r.status_code == 401
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        cid = (await c.execute(text("SELECT company_id FROM audit_logs WHERE actor_email = :u ORDER BY created_at DESC LIMIT 1"),
                               {"u": f"ub{world['suffix']}"})).scalar()
    await sup.dispose()
    assert str(cid) == str(world["B"])


@DB
@pytest.mark.asyncio
async def test_m4_a_savepoint_rollback_keeps_the_company_context(world):
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    with company_context(world["A"]):
        async with AsyncSessionLocal() as db:
            assert str((await db.execute(text("SELECT current_setting('app.company_id')"))).scalar()) == str(world["A"])
            try:
                async with db.begin_nested():
                    await db.execute(text("SELECT set_config('app.company_id', :b, true)"), {"b": str(world["B"])})
                    raise RuntimeError("undo")
            except RuntimeError:
                pass
            assert str((await db.execute(text("SELECT current_setting('app.company_id')"))).scalar()) == str(world["A"])
            assert (await db.execute(text("SELECT count(*) FROM customers WHERE company_id = :b"), {"b": world["B"]})).scalar() == 0


def test_l_superuser_database_role_refuses_to_start_in_production(monkeypatch):
    from types import SimpleNamespace
    from app.core import tenant_context as tc
    from app.core.config import settings

    class Conn:
        def exec_driver_sql(self, *_a):
            return SimpleNamespace(first=lambda: (True, "postgres"))
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    with pytest.raises(RuntimeError, match="SUPERUSER"):
        tc.warn_if_superuser(Conn())
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    tc.warn_if_superuser(Conn())   # development: warns only


# ── second review: impersonation, superuser creation, SSO roles, credentials, guards, no bypass ───────────────────────────────

@DB
@pytest.mark.asyncio
async def test_r2_impersonation_stays_inside_the_actors_companies_and_ceiling(world):
    h = {"Origin": "http://localhost:3000"}
    body = lambda uid: {"user_id": str(uid), "reason": "T017 support ticket 4821", "minutes": 5}   # noqa: E731
    async with client(world["uadmin"]) as c:                       # ADMIN of A with every right
        for other in ("ub", "udual", "ux", "usup"):
            assert (await c.post("/api/v1/impersonation/start", json=body(world[other]), headers=h)).status_code in (403, 404), other
        assert (await c.post("/api/v1/impersonation/start", json=body(world["ua"]), headers=h)).status_code == 200
    async with client(world["uweak"]) as c:                        # ADMIN of A, only users.impersonate / users.view
        r = await c.post("/api/v1/impersonation/start", json=body(world["ua"]), headers=h)
        assert r.status_code == 403 and "rights you do not have" in r.text      # ua holds the all-rights role in A
        r = await c.post("/api/v1/impersonation/start", json=body(world["ubonly"]), headers=h)
        assert r.status_code == 200, r.text[:300]                  # ubonly's all-rights role is in B only: narrowed to A it adds nothing


@DB
@pytest.mark.asyncio
async def test_r2_only_a_superuser_creates_a_superuser(world):
    h = {"Origin": "http://localhost:3000"}
    tag = uuid.uuid4().hex[:8]
    mk = lambda flag: {"email": f"n{tag}{flag}@povu-demo.example.com", "username": f"n{tag}{flag}", "full_name": "POVU New", "password": STRONG_PW, "is_superuser": flag}   # noqa: E731
    async with client(world["uadmin"]) as c:
        r = await c.post("/api/v1/users/", json=mk(True), headers=h)
        assert r.status_code == 403, r.text[:300]
        r = await c.post("/api/v1/users/", json=mk(False), headers=h)
        assert r.status_code == 201 and r.json()["is_superuser"] is False, r.text[:300]
        uid = r.json()["id"]
        assert (await c.patch(f"/api/v1/users/{uid}", json={"is_superuser": True}, headers=h)).status_code in (200, 422)
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        assert (await c.execute(text("SELECT is_superuser FROM users WHERE id = :i"), {"i": uid})).scalar() is False
    await sup.dispose()


@DB
@pytest.mark.asyncio
async def test_r2_an_orm_role_assignment_is_never_all_companies(world):
    from sqlalchemy import select
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.models.role import Role
    from app.models.user import User
    with company_context(world["B"]):
        async with AsyncSessionLocal() as db:
            from sqlalchemy.orm import selectinload
            user = (await db.execute(select(User).options(selectinload(User.roles)).where(User.id == world["unone"]))).scalar_one()
            role = (await db.execute(select(Role).where(Role.name == f"t017-weak-{world['suffix']}"))).scalar_one()
            role_id = role.id
            user.roles.append(role)
            await db.commit()
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        rows = (await c.execute(text("SELECT company_id FROM user_role WHERE user_id = :u AND role_id = :r"), {"u": world["unone"], "r": role_id})).scalars().all()
    await sup.dispose()
    assert [str(x) for x in rows] == [str(world["B"])]            # the active company, never NULL


@DB
@pytest.mark.asyncio
async def test_r2_a_company_without_its_own_provider_keys_is_not_configured(world, monkeypatch):
    from app.core.config import settings
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import provider_credentials as pc
    sup = create_async_engine(SUPER_URL)
    async with sup.begin() as c:
        third = await make_row(c, "companies", None, {"name": f"POVU C {world['suffix']}", "short_code": f"C{world['suffix']}"[:20], "is_default": False, "is_active": True})
    await sup.dispose()
    monkeypatch.setattr(settings, "MPESA_SHORTCODE", "ENV-SHORTCODE")      # the .env key of the default company
    with company_context(third):
        async with AsyncSessionLocal() as db:
            await pc.apply(db)                                            # also learns that several companies are active
        assert settings.MPESA_SHORTCODE == ""                             # NOT_CONFIGURED: no fallback to the .env keys
    with company_context(world["default"]):
        assert settings.MPESA_SHORTCODE == "ENV-SHORTCODE"


@DB
@pytest.mark.asyncio
async def test_r2_the_application_role_cannot_bypass_row_level_security(world):
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from sqlalchemy.exc import DBAPIError
    with company_context(world["A"]):
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))       # the old switch means nothing now
            assert (await db.execute(text("SELECT count(*) FROM customers WHERE company_id = :b"), {"b": world["B"]})).scalar() == 0
            assert (await db.execute(text("SELECT app_resolve_company('customers', 'code', 'x')"))).scalar() == []   # not an allow-listed key
            with pytest.raises(DBAPIError, match="not a platform key"):
                await db.execute(text("SELECT app_platform_config_put('t017.other', 'x', 'SYSTEM', 'x')"))


@DB
@pytest.mark.asyncio
async def test_r2_a_row_cannot_move_to_another_company_while_rows_reference_it(world):
    from sqlalchemy.exc import DBAPIError
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        cust = await make_row(c, "customers", world["A"], {"code": f"MV-{uuid.uuid4().hex[:8]}", "name": "POVU mover"})
        so = await make_row(c, "sales_orders", world["A"], {"customer_id": cust})
        await c.commit()
        with pytest.raises(DBAPIError, match="cannot move a customers row"):
            await c.execute(text("UPDATE customers SET company_id = :b WHERE id = :i"), {"b": world["B"], "i": cust})
        await c.rollback()
        await c.execute(text("DELETE FROM sales_orders WHERE id = :i"), {"i": so})
        await c.execute(text("UPDATE customers SET company_id = :b WHERE id = :i"), {"b": world["B"], "i": cust})   # no references left: allowed
        await c.commit()
    await sup.dispose()


# ── migration from a populated 0087 database (keep LAST: it rolls this database back and forward) ────────────────────

def _alembic(*args):
    env = {**os.environ, "DATABASE_URL": SUPER_URL, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]


async def _counts(url):
    eng = create_async_engine(url)
    async with eng.connect() as c:
        names = (await c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"))).scalars().all()
        out = {}
        for n in names:
            if n in ("m52_tenancy_log",) or "_archived_" in n:
                continue
            out[n] = (await c.execute(text(f'SELECT count(*) FROM "{n}"'))).scalar()
    await eng.dispose()
    return out


@DB
@pytest.mark.asyncio
async def test_t018_app_role_cannot_write_the_resolver_keys_or_use_other_platform_keys(world):
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from sqlalchemy.exc import DBAPIError
    with company_context(world["A"]):
        for sql in ("INSERT INTO m52_resolver_keys VALUES ('customers', 'code')", "DELETE FROM m52_resolver_keys",
                    "UPDATE m52_resolver_keys SET column_name = column_name", "DELETE FROM m52_tenancy_log", "DELETE FROM alembic_version"):
            async with AsyncSessionLocal() as db:
                with pytest.raises(DBAPIError, match="permission denied"):
                    await db.execute(text(sql))
        for key in ("t018.other", "web_push.vapid2", "provider_credentials.mpesa"):
            async with AsyncSessionLocal() as db:
                with pytest.raises(DBAPIError, match="not a platform key"):
                    await db.execute(text("SELECT app_platform_config_put(:k, 'x', 'SYSTEM', 'x')"), {"k": key})
        async with AsyncSessionLocal() as db:   # the allow-list is inside the function: a non-listed pair resolves nothing
            assert (await db.execute(text("SELECT app_resolve_company('customers', 'code', 'x')"))).scalar() == []


@DB
@pytest.mark.asyncio
async def test_t018_resolver_looks_up_in_the_native_column_type(world):
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    doc_id = world["rows"][("documents", "B")]                                # documents.id is a uuid: an allow-listed key
    with company_context(world["A"]):
        async with AsyncSessionLocal() as db:
            got = (await db.execute(text("SELECT app_resolve_company('documents', 'id', :v)"), {"v": str(doc_id)})).scalar()
            assert [str(x) for x in got] == [str(world["B"])]                   # typed lookup finds B's row from A's session
            assert (await db.execute(text("SELECT app_resolve_company('documents', 'id', 'not-a-uuid')"))).scalar() == []   # bad value: no match, no error
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        src, cfg = (await c.execute(text("SELECT prosrc, proconfig FROM pg_proc WHERE proname = 'app_resolve_company'"))).one()
    await sup.dispose()
    assert "::text = $1" not in src and "atttypid" in src                    # no `col::text` comparison any more
    assert any(x.replace(" ", "") == "search_path=pg_catalog,pg_temp" for x in cfg)   # R4: fixed, qualified search_path


@DB
@pytest.mark.asyncio
async def test_t018_impersonation_session_is_pinned_to_its_company(world):
    h = {"Origin": "http://localhost:3000"}
    body = {"user_id": str(world["udual"]), "reason": "T018 support ticket 5120", "minutes": 5}
    async with client(world["usup"], company=world["A"]) as c:                    # superuser acting in company A
        r = await c.post("/api/v1/impersonation/start", json=body, headers=h)
        assert r.status_code == 200, r.text[:300]
        tok, sid = r.cookies.get("erp_imp"), r.json()["session_id"]
        c.cookies.set("erp_imp", tok)
        sup = create_async_engine(SUPER_URL)
        async with sup.connect() as s:
            pinned = (await s.execute(text("SELECT company_id FROM auth_impersonations WHERE id = :i"), {"i": sid})).scalar()
        await sup.dispose()
        assert str(pinned) == str(world["A"])
        assert (await c.get("/api/v1/impersonation/status", headers={"X-Company-Id": str(world["A"])})).json()["active"] is True
        r = await c.get("/api/v1/impersonation/status", headers={"X-Company-Id": str(world["B"])})   # udual may enter B, the session may not
        assert r.status_code == 403, r.text[:300]


@DB
@pytest.mark.asyncio
async def test_t018_company_configs_cannot_create_or_see_the_platform_vapid_key(world):
    h = {"Origin": "http://localhost:3000"}
    async with client(world["ua"], company=world["A"]) as c:
        r = await c.post("/api/v1/utilities/configs", json={"key": "web_push.vapid", "value": "x"}, headers=h)
        assert r.status_code == 409, r.text[:300]                                # reserved: a company cannot shadow the platform key
        assert "web_push.vapid" not in (await c.get("/api/v1/utilities/configs?limit=500")).text
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import web_push_service as wp
    sup = create_async_engine(SUPER_URL)
    async with sup.begin() as c:   # a company row with that key (planted by the owner) must never be taken as the platform key
        await c.execute(text("DELETE FROM system_configs WHERE key = 'web_push.vapid' AND company_id = :c"), {"c": world["A"]})
        await c.execute(text("INSERT INTO system_configs (id, key, value, category, description, is_editable, company_id, created_at, updated_at) "
                             "VALUES (gen_random_uuid(), 'web_push.vapid', 'not-a-key', 'SYSTEM', 't018', true, :c, now(), now())"), {"c": world["A"]})
    wp._vapid_cache = None
    try:
        with company_context(world["A"]):
            async with AsyncSessionLocal() as db:
                _key, pub = await wp.vapid_keys(db)                             # reads the platform (NULL) row, never A's planted one
        assert pub
    finally:
        wp._vapid_cache = None
        async with sup.begin() as c:
            await c.execute(text("DELETE FROM system_configs WHERE key = 'web_push.vapid' AND company_id = :c"), {"c": world["A"]})
        await sup.dispose()


@DB
def test_migration_from_a_populated_0087_backfills_to_the_default_company_and_loses_nothing(world):
    asyncio.run(_dispose_app_engine())
    # M6: the same business key now exists in two companies: the downgrade refuses BEFORE changing anything
    r = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "20261202_0087"], cwd=BACKEND, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL": SUPER_URL, "PYTHONIOENCODING": "utf-8"}, timeout=900)
    assert r.returncode != 0 and "Cannot downgrade 20261202_0088" in (r.stdout + r.stderr)
    assert asyncio.run(_scalar("SELECT count(*) FROM pg_policies WHERE policyname = 'tenant_isolation'")) > 900
    assert asyncio.run(_scalar("SELECT count(*) FROM information_schema.columns WHERE table_name = 'invoices' AND column_name = 'company_id'")) == 1
    asyncio.run(_run_sql(f"DELETE FROM customers WHERE code LIKE 'DUP-%' AND company_id = '{world['B']}'"))
    asyncio.run(_run_sql(f"DELETE FROM cms_sites WHERE company_id = '{world['B']}'"))
    asyncio.run(_run_sql(f"DELETE FROM web_identities WHERE company_id = '{world['B']}'"))
    asyncio.run(_run_sql("DELETE FROM sales_orders WHERE company_id IS NOT NULL AND customer_id IN (SELECT id FROM customers WHERE company_id <> sales_orders.company_id)"))
    before_head = asyncio.run(_counts(SUPER_URL))
    _alembic("downgrade", "20261202_0087")
    at_0087 = asyncio.run(_counts(SUPER_URL))
    for t in ("customers", "hr_employees", "journal_entries"):
        assert at_0087[t] == before_head[t], t                                    # the downgrade lost no row
    assert asyncio.run(_scalar("SELECT count(*) FROM m52_company_assignments_archived_20261202_0088")) >= len(world["rows"]) // 2
    assert asyncio.run(_scalar("SELECT count(*) FROM information_schema.columns WHERE table_name = 'customers' AND column_name = 'company_id'")) == 1   # pre-existing column kept
    assert asyncio.run(_scalar("SELECT count(*) FROM information_schema.columns WHERE table_name = 'invoices' AND column_name = 'company_id'")) == 0     # added column removed
    assert asyncio.run(_scalar("SELECT count(*) FROM pg_policies WHERE policyname = 'tenant_isolation'")) == 0
    no_access = asyncio.run(_scalar("SELECT count(*) FROM users u WHERE NOT EXISTS (SELECT 1 FROM user_company_access a WHERE a.user_id = u.id)"))
    _alembic("upgrade", "head")
    after = asyncio.run(_counts(SUPER_URL))
    grants = after["user_company_access"] - at_0087["user_company_access"]
    for t, n in at_0087.items():
        if t in ("user_company_access", "companies", "user_role", "system_configs"):   # roles merge, other companies' configs are archived
            continue
        assert after[t] == n, (t, n, after[t])                                   # zero rows lost, per table
    assert grants == no_access                                                   # 0088 grants the default company exactly to users without any access
    assert asyncio.run(_scalar("SELECT count(*) FROM customers WHERE company_id IS NULL")) == 0
    default = asyncio.run(_scalar("SELECT id FROM companies ORDER BY is_default DESC, created_at LIMIT 1"))
    assert asyncio.run(_scalar(f"SELECT count(DISTINCT company_id) FROM invoices")) == 1
    assert str(asyncio.run(_scalar("SELECT company_id FROM invoices LIMIT 1"))) == str(default)
    assert asyncio.run(_scalar("SELECT count(*) FROM pg_policies WHERE policyname = 'tenant_isolation'")) > 900
    _alembic("stamp", "20261202_0087")                                           # idempotent: the upgrade body on an already upgraded database
    _alembic("upgrade", "head")
    again = asyncio.run(_counts(SUPER_URL))
    skip = ("user_company_access", "companies", "user_role", "system_configs")
    assert {t: n for t, n in again.items() if t not in skip} == {t: n for t, n in after.items() if t not in skip}
    assert asyncio.run(_scalar("SELECT count(*) FROM pg_policies WHERE policyname = 'tenant_isolation'")) > 900


async def _dispose_app_engine():
    from app.db.session import engine
    await engine.dispose()


async def _scalar(sql):
    eng = create_async_engine(SUPER_URL)
    async with eng.connect() as c:
        v = (await c.execute(text(sql))).scalar()
    await eng.dispose()
    return v


async def _run_sql(sql):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        await c.execute(text(sql))
    await eng.dispose()
