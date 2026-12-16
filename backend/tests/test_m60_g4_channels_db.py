"""M60.G4 file import/export, Google Sheets and SFTP channels through the real API on a disposable PostgreSQL (ECO_DB=1), app as a
NON-superuser DB role (RLS on). Sheets: local mock of API v4; SFTP: in-memory remote (the paramiko transport itself needs the
package, see test_m60_g4_channels.py). Synthetic POVU data only."""
import asyncio
import io
import os
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m60g4c_app", "m60g4capp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

from tests.provider_sim import sheets_app as sim  # noqa: E402  (after the DATABASE_URL switch: these import the app)
from tests.test_m60_g4_channels import EMAIL, PRIV, PUB, MemRemote  # noqa: E402
G = "/api/v1/data-sync-io"


async def _setup():
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        await c.execute(text(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN "
                             f"CREATE ROLE {ROLE} LOGIN PASSWORD '{ROLE_PW}' NOSUPERUSER NOBYPASSRLS; END IF; END $$"))
        for g in ("GRANT USAGE ON SCHEMA public TO {r}", "GRANT ALL ON ALL TABLES IN SCHEMA public TO {r}",
                  "GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {r}", "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {r}"):
            await c.execute(text(g.format(r=ROLE)))
        from app.db import tenancy as T
        await c.run_sync(lambda b: T.revoke_app_role_writes(b, ROLE))
    from app.core.security import hash_password
    from app.db import tenancy as T
    from app.db.base import Base
    from app.models.company import Company, UserCompanyAccess
    from app.models.role import Permission, Role
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6]
    w = {"s": s.upper()}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        B = Company(name=f"POVU Coast {s}", short_code=f"PC{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)

        async def perm(code):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            return p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        P = {c: await perm(c) for c in ("crm.edit_all", "crm.view_all", "production.edit", "production.view", "procurement.create", "procurement.view",
                                        "sales.view", "sales.edit", "hr.approve", "hr.view", "inventory.view")}
        roles = {"admin": Role(name=f"m60c-admin-{s}", description="synthetic", permissions=[P["crm.edit_all"], P["crm.view_all"], P["production.edit"],
                                                                                            P["production.view"], P["procurement.create"], P["procurement.view"], P["sales.edit"]]),
                 "clerk": Role(name=f"m60c-clerk-{s}", description="synthetic", permissions=[P["sales.view"]]),
                 "hr": Role(name=f"m60c-hr-{s}", description="synthetic", permissions=[P["hr.approve"], P["hr.view"]]),
                 "adminb": Role(name=f"m60c-adminb-{s}", description="synthetic", permissions=[P["crm.edit_all"], P["crm.view_all"]])}
        users = {}
        for key, role, comp in (("admin", "admin", A), ("clerk", "clerk", A), ("hr", "hr", A), ("adminb", "adminb", B)):
            u = User(email=f"m60c-{key}-{s}@example.com", username=f"m60c{key}{s}", full_name=f"POVU {key.title()}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[roles[role]])
            db.add(u)
            users[key] = (u, comp)
        await db.flush()
        for u, comp in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=comp.id, is_default=True))
        await db.flush()
        await db.execute(text("UPDATE user_role SET company_id = :b WHERE user_id = :u"), {"b": B.id, "u": users["adminb"][0].id})
        await db.commit()
        w.update(A=A.id, B=B.id, **{k: u.id for k, (u, _) in users.items()}, uname={k: u.username for k, (u, _) in users.items()})
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


@pytest.fixture(autouse=True)
async def _env():
    yield
    if RUN:
        from app.db.session import engine
        await engine.dispose()


@pytest.fixture
def sheets():
    from app.core import provider_http
    from app.services import m60_sync_channels as ch
    sim.reset()
    ch._TOKEN_CACHE.clear()
    sim.register(EMAIL, PUB, {"sheet-ok"})
    provider_http.set_test_transport(httpx.ASGITransport(app=sim.app))
    yield sim
    provider_http.set_test_transport(None)


@pytest.fixture
def mem(monkeypatch):
    from app.services import m60_sync_channels as ch
    MemRemote.FILES, MemRemote.DIRS = {}, set()
    monkeypatch.setattr(ch, "REMOTE_FACTORY", MemRemote)
    return MemRemote


def client(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m60c.test", headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


def _S():
    from app.db.session import engine
    return async_sessionmaker(engine, expire_on_commit=False)()


async def _mk_sync(w, name, target, key, fields, direction="IN", **kw):
    """A sync created through the API (the same path the UI uses)."""
    body = {"name": f"{name} {w['s']}", "direction": direction, "source_kind": "UPLOAD", "target": target, "key_field": key,
            "mapping": [{"target": f, "source": f, "transforms": []} for f in fields], **kw}
    async with client(w["admin"]) as c:
        r = await c.post("/api/v1/data-sync", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _xlsx(headers, rows):
    from app.services import m60_sync_channels as ch
    return ch.write_xlsx([("S", headers, rows)])


# ── files ────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_template_export_and_xlsx_import_with_a_validation_report(world):
    from app.models.machine_operator import Machine
    from app.services import m60_sync_channels as ch
    s = world["s"]
    sid = await _mk_sync(world, "files", "machines", "machine_code", ["machine_code", "machine_name", "machine_family", "status"])
    async with client(world["admin"]) as c:
        t = await c.get(f"{G}/targets/machines/template?format=xlsx")
        assert t.status_code == 200 and ch.read_xlsx(t.content)[0][:3] == ["machine_code", "machine_name", "machine_type"]
        tc = await c.get(f"{G}/targets/machines/template?format=csv")
        assert tc.content.decode("utf-8-sig").startswith("machine_code,machine_name,machine_type")
        # a missing mapped column is refused before any row is read, with the report
        r = await c.post(f"{G}/syncs/{sid}/file-import", files={"file": ("m.xlsx", _xlsx(["machine_code", "machine_name"], [["X", "Y"]]))}, data={"dry_run": "true"})
        assert r.status_code == 422 and r.json()["detail"]["missing_columns"] == ["machine_family", "status"]
        data = _xlsx(["Machine_Code ", "machine_name", "machine_family", "status", "extra"],
                     [[f"FM-{s}-1", "POVU Filler 1", "filling", "active", "n/a"], [f"FM-{s}-2", "Bad family", "teleporter", "active", ""],
                      [f"FM-{s}-3", "Mixer 3", "mixing", "maintenance", ""]])
        dry = await c.post(f"{G}/syncs/{sid}/file-import", files={"file": ("m.xlsx", data)}, data={"dry_run": "true"})
        assert dry.status_code == 200, dry.text
        j = dry.json()
        assert j["file_rows"] == 3 and j["unused_columns"] == ["extra"] and j["run"]["counts"]["create"] == 2 and j["run"]["counts"]["error"] == 1
        assert any("teleporter" in e["error"] for e in j["run"]["errors"]) and j["run"]["errors"][0]["row"] == 2
    async with _S() as db:
        assert (await db.execute(select(Machine).where(Machine.machine_code.like(f"FM-{s}-%")))).first() is None      # dry run wrote nothing
    async with client(world["admin"]) as c:
        real = await c.post(f"{G}/syncs/{sid}/file-import", files={"file": ("m.xlsx", data)}, data={"dry_run": "false"})
        assert real.status_code == 200 and real.json()["run"]["status"] == "PARTIAL_SUCCESS"      # G3: one row errored, the rest landed
        ex = await c.get(f"{G}/targets/machines/export?format=csv")
        assert f"FM-{s}-1" in ex.content.decode("utf-8-sig") and f"FM-{s}-2" not in ex.content.decode("utf-8-sig")
        fx = await c.get(f"{G}/syncs/{sid}/file-export?format=xlsx")
        assert fx.status_code == 200 and any(r_[0] == f"FM-{s}-3" for r_ in ch.read_xlsx(fx.content))


@DB
@pytest.mark.asyncio
async def test_file_import_respects_modes_and_permissions(world):
    s = world["s"]
    ro = await _mk_sync(world, "ro", "production_orders", "order_no", ["order_no"], direction="OUT")
    async with client(world["admin"]) as c:
        r = await c.post(f"{G}/syncs/{ro}/file-import", files={"file": ("a.csv", b"order_no\nX\n")}, data={"dry_run": "true"})
        assert r.status_code == 409                                              # an export sync takes no file
        bad = await c.post("/api/v1/data-sync", json={"name": f"ro-in {s}", "direction": "IN", "source_kind": "UPLOAD", "target": "production_orders",
                                                     "key_field": "order_no", "mapping": [{"target": "order_no", "source": "o"}]})
        assert bad.status_code == 409 and "read-only" in bad.text                  # inbound for a read target cannot even be defined
    sid = await _mk_sync(world, "perm", "machines", "machine_code", ["machine_code", "machine_name", "machine_family"])
    async with client(world["clerk"]) as c:
        assert (await c.post(f"{G}/syncs/{sid}/file-import", files={"file": ("a.csv", b"machine_code,machine_name,machine_family\nA,B,filling\n")},
                             data={"dry_run": "true"})).status_code == 403
        assert (await c.get(f"{G}/targets/machines/export")).status_code == 403
        assert (await c.get(f"{G}/targets/machines/template")).status_code == 403
        assert (await c.get(f"{G}/channels")).status_code == 403
        assert (await c.post(f"{G}/channels", json={"name": "x", "kind": "SFTP", "config": {"host": "a.test", "username": "u"}})).status_code == 403


@DB
@pytest.mark.asyncio
async def test_employee_export_gate_and_file_export_needs_hr_right(world):
    s = world["s"]
    async with _S() as db:
        from app.core.tenant_context import company_context
        from datetime import date
        from app.models.hr import Employee
        with company_context(world["A"]):
            db.add(Employee(employee_code=f"CE-{s}", full_name="POVU Channel Operator", department="Production", role="Operator", hire_date=date(2026, 1, 5)))
            await db.commit()
    async with client(world["hr"]) as c:
        assert (await c.put(f"{G}/employees-gate", json={"enabled": False})).json() == {"enabled": False}
        assert (await c.get(f"{G}/targets/employees/export?format=csv")).status_code == 403            # switched off
        assert (await c.put(f"{G}/employees-gate", json={"enabled": True})).json() == {"enabled": True}
        ex = await c.get(f"{G}/targets/employees/export?format=csv")
        assert ex.status_code == 200 and f"CE-{s}" in ex.text and "bank" not in ex.text.lower()
    async with client(world["clerk"]) as c:
        assert (await c.get(f"{G}/targets/employees/export?format=csv")).status_code == 403            # no HR right
        assert (await c.put(f"{G}/employees-gate", json={"enabled": False})).status_code == 403
    async with client(world["hr"]) as c:
        await c.put(f"{G}/employees-gate", json={"enabled": False})


# ── Google Sheets ────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_sheets_channel_credentials_test_bind_in_and_out_runs(world, sheets):
    from app.models.machine_operator import Machine
    s = world["s"]
    sim.SHEETS["sheet-ok"] = {"Machines": [["machine_code", "machine_name", "machine_family"], [f"SH-{s}-1", "Sheet Filler", "filling"], [f"SH-{s}-2", "Bad", "x"]],
                              "Out": []}
    sim.SHEETS["sheet-no"] = {"Sheet1": []}
    cfg = {"spreadsheet_id": "sheet-ok", "client_email": EMAIL, "token_uri": "http://sheets.test/token", "api_base": "http://sheets.test"}
    async with client(world["admin"]) as c:
        r = await c.post(f"{G}/channels", json={"name": f"sheets {s}", "kind": "SHEETS", "config": cfg, "secret": {"private_key": PRIV}})
        assert r.status_code == 201, r.text
        cid = r.json()["id"]
        assert r.json()["has_secret"] is True and "PRIVATE" not in r.text and "private_key" not in r.text
        assert "PRIVATE" not in (await c.get(f"{G}/channels")).text
        assert (await c.post(f"{G}/channels", json={"name": f"sheets {s}", "kind": "SHEETS", "config": cfg})).status_code == 409
        t = await c.post(f"{G}/channels/{cid}/test")
        assert t.json() == {"ok": True, "detail": "POVU sheet sheet-ok"}
        bad = await c.post(f"{G}/channels", json={"name": f"sheets-no {s}", "kind": "SHEETS", "config": {**cfg, "spreadsheet_id": "sheet-no"}, "secret": {"private_key": PRIV}})
        tb = await c.post(f"{G}/channels/{bad.json()['id']}/test")
        assert tb.json()["ok"] is False and "share the spreadsheet" in tb.json()["detail"]
        # IN: sheet rows -> machines
        sid = await _mk_sync(world, "sheet-in", "machines", "machine_code", ["machine_code", "machine_name", "machine_family"])
        assert (await c.put(f"{G}/syncs/{sid}/channel", json={"channel_id": cid, "path": "Machines"})).status_code == 200
        dry = await c.post(f"{G}/syncs/{sid}/channel-run?dry_run=true")
        assert dry.status_code == 200 and dry.json()[0]["counts"]["create"] >= 1 and dry.json()[0]["counts"]["error"] == 1
        run = await c.post(f"{G}/syncs/{sid}/channel-run?dry_run=false")
        assert run.status_code == 200 and run.json()[0]["status"] == "PARTIAL_SUCCESS"      # G3: the bad row is reported, the rest landed
        # OUT: machines -> sheet "Out", with a mapped header
        out = await _mk_sync(world, "sheet-out", "machines", "machine_code", ["machine_code", "machine_name"], direction="OUT")
        await c.put(f"{G}/syncs/{out}/channel", json={"channel_id": cid, "path": "Out"})
        ro = await c.post(f"{G}/syncs/{out}/channel-run?dry_run=false")
        assert ro.status_code == 200 and ro.json()[0]["counts"]["sent"] >= 1
        assert sim.SHEETS["sheet-ok"]["Out"][0] == ["machine_code", "machine_name"]
        assert any(r_[0] == f"SH-{s}-1" for r_ in sim.SHEETS["sheet-ok"]["Out"])
        # a channel in use cannot be deleted; unbind then delete
        assert (await c.delete(f"{G}/channels/{cid}")).status_code == 409
        await c.put(f"{G}/syncs/{sid}/channel", json={"channel_id": None})
        await c.put(f"{G}/syncs/{out}/channel", json={"channel_id": None})
        assert (await c.delete(f"{G}/channels/{cid}")).status_code == 204
    async with _S() as db:
        from app.core.tenant_context import company_context
        with company_context(world["A"]):
            m = (await db.execute(select(Machine).where(Machine.machine_code == f"SH-{s}-1"))).scalar_one()
            assert m.machine_name == "Sheet Filler"


@DB
@pytest.mark.asyncio
async def test_sheet_feeds_a_proposal_target_and_a_second_company_cannot_see_or_use_the_channel(world, sheets):
    from app.models.m50_data_sso import SyncProposal
    s = world["s"]
    async with _S() as db:
        from app.core.tenant_context import company_context
        from app.models.master import Material, Supplier
        with company_context(world["A"]):
            db.add_all([Supplier(code=f"CS-{s}", name="Chan supplier"), Material(code=f"CM-{s}", name="Chan film", material_type="PACKAGING")])
            await db.commit()
    sim.SHEETS["sheet-ok"] = {"Prices": [["supplier_code", "material_code", "unit_price"], [f"CS-{s}", f"CM-{s}", "9.5"]]}
    cfg = {"spreadsheet_id": "sheet-ok", "client_email": EMAIL, "token_uri": "http://sheets.test/token", "api_base": "http://sheets.test"}
    async with client(world["admin"]) as c:
        cid = (await c.post(f"{G}/channels", json={"name": f"ten {s}", "kind": "SHEETS", "config": cfg, "secret": {"private_key": PRIV}})).json()["id"]
        sid = await _mk_sync(world, "sheet-prices", "supplier_prices", "price_key", ["supplier_code", "material_code", "unit_price"])
        await c.put(f"{G}/syncs/{sid}/channel", json={"channel_id": cid, "path": "Prices"})
        r = await c.post(f"{G}/syncs/{sid}/channel-run?dry_run=false")
        assert r.status_code == 200 and r.json()[0]["counts"]["propose"] == 1
    async with _S() as db:
        from app.core.tenant_context import company_context
        with company_context(world["A"]):
            assert (await db.execute(select(SyncProposal).where(SyncProposal.key == f"CS-{s}|CM-{s}"))).scalar_one().status == "PENDING"
    async with client(world["adminb"]) as c:
        assert (await c.get(f"{G}/channels")).json() == []
        assert (await c.post(f"{G}/channels/{cid}/test")).status_code == 404
        assert (await c.put(f"{G}/syncs/{sid}/channel", json={"channel_id": cid})).status_code == 404


# ── SFTP ─────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_sftp_in_files_are_processed_then_moved_and_out_files_are_dropped(world, mem):
    from app.models.distribution import Distributor
    s = world["s"]
    mem.FILES.update({
        "/dealer/in/d1.csv": (f"code,name,email\nDLR-{s}-1,Nakuru Dealer,orders@povu-demo.test\n".encode(), 100),
        "/dealer/in/d2.csv": (f"code,name,email\nDLR-{s}-2,Bad Mail Dealer,nope\n".encode(), 200),
        "/dealer/in/d3.csv": (b"code,name\nONLY,Two columns\n", 300),
        "/dealer/in/readme.txt": (b"ignore", 50)})
    cfg = {"host": "sftp.povu-demo.test", "username": "povu", "remote_dir": "/dealer/in", "host_key_sha256": "SHA256:abc"}
    async with client(world["admin"]) as c:
        r = await c.post(f"{G}/channels", json={"name": f"sftp {s}", "kind": "SFTP", "config": {**cfg, "junk": 1}, "secret": {"password": "pw-secret"}})
        assert r.status_code == 201 and "pw-secret" not in r.text and "junk" not in r.json()["config"]
        cid = r.json()["id"]
        assert (await c.post(f"{G}/channels/{cid}/test")).json()["ok"] is True
        sid = await _mk_sync(world, "dealer-in", "distributors", "code", ["code", "name", "email"])
        await c.put(f"{G}/syncs/{sid}/channel", json={"channel_id": cid, "path": "*.csv"})
        runs = (await c.post(f"{G}/syncs/{sid}/channel-run?dry_run=false")).json()
        assert [x["status"] for x in runs] == ["SUCCESS", "FAILED", "FAILED"]      # G3: d2 has only a bad row -> FAILED
        assert runs[0]["counts"]["create"] == 1 and runs[1]["counts"]["error"] == 1 and "missing column" in runs[2]["errors"][0]["error"]
        names = set(mem.FILES)
        assert any(n.startswith("/dealer/in/processed/") and n.endswith("-d1.csv") for n in names)      # clean file moved to processed
        assert any(n.startswith("/dealer/in/failed/") and n.endswith("-d2.csv") for n in names)         # file with a bad row -> failed
        assert any(n.startswith("/dealer/in/failed/") and n.endswith("-d3.csv") for n in names)         # file without a mapped column -> failed
        assert "/dealer/in/readme.txt" in names
        # a dry run reads but moves nothing
        mem.FILES["/dealer/in/d4.csv"] = (f"code,name,email\nDLR-{s}-4,Dry,a@povu-demo.test\n".encode(), 400)
        dry = (await c.post(f"{G}/syncs/{sid}/channel-run?dry_run=true")).json()
        assert dry[0]["counts"]["create"] == 1 and "/dealer/in/d4.csv" in mem.FILES
        # OUT to the accountant's drop folder as a dated file, written atomically
        cfg2 = {**cfg, "remote_dir": "/acct/out"}
        cid2 = (await c.post(f"{G}/channels", json={"name": f"sftp-out {s}", "kind": "SFTP", "config": cfg2, "secret": {"password": "pw"}})).json()["id"]
        out = await _mk_sync(world, "dealer-out", "distributors", "code", ["code", "name"], direction="OUT")
        await c.put(f"{G}/syncs/{out}/channel", json={"channel_id": cid2, "format": "xlsx"})
        ro = (await c.post(f"{G}/syncs/{out}/channel-run?dry_run=false")).json()
        assert ro[0]["counts"]["sent"] >= 1
        dropped = [n for n in mem.FILES if n.startswith("/acct/out/distributors_")]
        assert len(dropped) == 1 and dropped[0].endswith(".xlsx") and not dropped[0].endswith(".part")
    async with _S() as db:
        from app.core.tenant_context import company_context
        with company_context(world["A"]):
            assert (await db.execute(select(Distributor).where(Distributor.code == f"DLR-{s}-1"))).scalar_one().name == "Nakuru Dealer"
            assert (await db.execute(select(Distributor).where(Distributor.code == f"DLR-{s}-2"))).first() is None


@DB
@pytest.mark.asyncio
async def test_scheduled_channel_sync_runs_as_its_creator_and_is_refused_when_the_creator_lost_access(world, mem):
    from app.models.data_sync import SyncDefinition, SyncRun
    from app.models.m60_channels import SyncChannel
    from app.services import m60_sync_channels as ch
    from app.core.tenant_context import company_context
    s = world["s"]
    cfg = {"host": "sftp.povu-demo.test", "username": "povu", "remote_dir": "/sched", "host_key_sha256": "SHA256:abc"}
    async with client(world["admin"]) as c:
        cid = (await c.post(f"{G}/channels", json={"name": f"sched {s}", "kind": "SFTP", "config": cfg, "secret": {"password": "pw"}})).json()["id"]
        sid = await _mk_sync(world, "sched", "distributors", "code", ["code", "name"], every_minutes=15)
        await c.put(f"{G}/syncs/{sid}/channel", json={"channel_id": cid, "path": "*.csv"})
    mem.FILES["/sched/a.csv"] = (f"code,name\nSCH-{s}-1,Scheduled Dealer\n".encode(), 1)
    async with _S() as db:
        with company_context(world["A"]):
            assert await ch.tick(db) == 1
            run = (await db.execute(select(SyncRun).where(SyncRun.sync_id == uuid.UUID(sid)).order_by(SyncRun.started_at.desc()))).scalars().first()
            assert run.trigger == "SCHEDULED" and run.status == "SUCCESS" and run.run_by == "scheduler"
            assert await ch.tick(db) == 0                                              # claimed: not due again for 15 minutes
            # the creator loses the right: the next due run is refused and recorded
            sync = await db.get(SyncDefinition, uuid.UUID(sid))
            sync.next_run_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            sync.created_by = world["uname"]["clerk"]
            await db.commit()
            mem.FILES["/sched/b.csv"] = (f"code,name\nSCH-{s}-2,Refused Dealer\n".encode(), 2)
            assert await ch.tick(db) == 1
            run = (await db.execute(select(SyncRun).where(SyncRun.sync_id == uuid.UUID(sid)).order_by(SyncRun.started_at.desc()))).scalars().first()
            assert run.status == "FAILED" and "may no longer run" in run.errors[0]["error"]
            assert "/sched/b.csv" in mem.FILES                                         # untouched
