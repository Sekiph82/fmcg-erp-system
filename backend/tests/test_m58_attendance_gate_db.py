"""M58.S01.T001 attendance with the existing M42 business-card QR + a fresh GPS fix, on a disposable DB (ECO_DB=1), app as a
NON-superuser role (RLS on). Synthetic POVU employees and site only; the reader is simulated by API calls.

Covers: the same card URL works for public sharing (no attendance written) and at the reader; right/wrong site; stale, missing and
inaccurate location; wrong tenant / unknown / switched-off reader; malformed and foreign URLs; a copied QR without the owner's fresh
fix; consumed and expired evidence; a concurrent duplicate scan; replay by request id; revoked card and terminated employee;
cross-midnight and repeated in/out through approved exceptions; second-person approval; voiding a punch; HR + ESS daily rows;
absence/leave report; RBAC; timesheet fill -> approval -> payroll input.
"""
import asyncio
import math
import os
import random
import uuid
from datetime import date, datetime, time, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m58ag_app", "m58agapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

SITE = (-1.3050, 36.7800)          # synthetic POVU demo site, not a real factory
SITE2 = (-1.2000, 36.9000)         # second synthetic site ~17 km away
G = "/api/v1/attendance-gate"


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

    from sqlalchemy import select

    from app.core.security import hash_password
    from app.db import tenancy as T
    from app.db.base import Base
    from app.models.company import Company, UserCompanyAccess
    from app.models.hr import ApprovalStatus, Employee, EmployeeShiftAssignment, EmployeeStatus, LeaveRequest, LeaveType, ShiftTemplate
    from app.models.role import Permission, Role
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6]
    w = {"s": s}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        B = Company(name=f"POVU Coast {s}", short_code=f"PC{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)

        async def perm(code):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            return p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        scan, view, edit, approve, cards, create = [await perm(c) for c in ("hr.attendance_scan", "hr.view", "hr.edit",
                                                                            "hr.approve", "hr.cards_manage", "hr.create")]
        roles = {"guard": Role(name=f"m58-guard-{s}", description="synthetic", permissions=[scan]),
                 "hr1": Role(name=f"m58-hr1-{s}", description="synthetic", permissions=[view, edit, approve, cards, create]),
                 "hr2": Role(name=f"m58-hr2-{s}", description="synthetic", permissions=[view, approve]),
                 "staff": Role(name=f"m58-staff-{s}", description="synthetic", permissions=[])}
        users = {}
        for key, role, comp in (("guard", "guard", A), ("hr1", "hr1", A), ("hr2", "hr2", A), ("alice", "staff", A),
                                ("bob", "staff", A), ("tess", "staff", A), ("coastguard", "guard", B)):
            u = User(email=f"m58-{key}-{s}@example.com", username=f"m58{key}{s}", full_name=f"POVU {key.title()}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[roles[role]])
            db.add(u)
            users[key] = (u, comp)
        await db.flush()
        for u, comp in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=comp.id, is_default=True))
        day = ShiftTemplate(name=f"POVU Day {s}", start_time=time(8, 0), end_time=time(17, 0))
        night = ShiftTemplate(name=f"POVU Night {s}", start_time=time(22, 0), end_time=time(6, 0))
        db.add_all([day, night])
        emps = {}
        for key, st in (("alice", EmployeeStatus.ACTIVE), ("bob", EmployeeStatus.ACTIVE), ("tess", EmployeeStatus.ACTIVE)):
            e = Employee(employee_code=f"M58-{key}-{s}", full_name=f"POVU {key.title()} {s}", department="Production",
                         role="Operator", hire_date=date(2026, 1, 5), status=st, user_id=users[key][0].id)
            db.add(e)
            emps[key] = e
        await db.flush()
        db.add(EmployeeShiftAssignment(employee_id=emps["alice"].id, shift_template_id=day.id, effective_from=date(2026, 11, 1)))
        db.add(EmployeeShiftAssignment(employee_id=emps["bob"].id, shift_template_id=night.id, effective_from=date(2026, 11, 1)))
        db.add(LeaveRequest(employee_id=emps["alice"].id, leave_type=LeaveType.ANNUAL, start_date=date(2026, 11, 3),
                            end_date=date(2026, 11, 3), days_requested=1, approval_status=ApprovalStatus.APPROVED))
        await db.flush()
        await db.execute(text("UPDATE user_role SET company_id = :b WHERE user_id = :u"), {"b": B.id, "u": users["coastguard"][0].id})
        await db.commit()
        w.update(A=A.id, B=B.id, **{k: u.id for k, (u, _) in users.items()}, **{f"e_{k}": e.id for k, e in emps.items()})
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
    from app.db.session import engine
    await engine.dispose()


def client(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m58ag.test",
                             headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


def _now(age=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat()


def _near(at=SITE, m=None):
    """A point 5-40 m from `at` in a random direction, like a real phone fix (no fix lands on the site centre)."""
    m = m if m is not None else random.uniform(5, 40)
    a = random.uniform(0, 2 * math.pi)
    return (round(at[0] + m * math.cos(a) / 111320, 7), round(at[1] + m * math.sin(a) / (111320 * math.cos(math.radians(at[0]))), 7))


async def _loc(user_id, at=None, acc=15.0, age=0):
    at = at or _near()
    async with client(user_id) as c:
        return await c.post(f"{G}/me/location", json={"lat": at[0], "lng": at[1], "accuracy_m": acc, "fix_at": _now(age)})


KEYS: dict = {}   # terminal id -> device key from pairing (M58.S01.T002: every reader is bound to one device)
_KEY = object()


async def _scan(user_id, terminal, code, rid=None, key=_KEY):
    key = KEYS.get(terminal) if key is _KEY else key
    async with client(user_id) as c:
        return await c.post(f"{G}/scan", json={"terminal_id": terminal, "code": code, "request_id": rid, "device_key": key})


async def _pair(w, terminal, label="GATE-01"):
    """HR makes a code, the gate device (guard account) types it and keeps the key."""
    async with client(w["hr1"]) as c:
        r = await c.post(f"{G}/terminals/{terminal}/pairing")
        assert r.status_code == 200, r.text
        code = r.json()["code"]
    async with client(w["guard"]) as c:
        r = await c.post(f"{G}/terminals/pair", json={"code": code, "device_label": label})
        assert r.status_code == 200, r.text
    KEYS[terminal] = r.json()["device_key"]
    return r.json()


async def _gate(w):
    """Sites and readers, created once by HR through the API."""
    if "t_in" in w:
        return w
    async with client(w["hr1"]) as c:
        s1 = (await c.post(f"{G}/sites", json={"name": f"POVU Demo Site {w['s']}", "lat": SITE[0], "lng": SITE[1], "radius_m": 200,
                                               "max_accuracy_m": 50, "timezone": "Africa/Nairobi"})).json()
        s2 = (await c.post(f"{G}/sites", json={"name": f"POVU Depot {w['s']}", "lat": SITE2[0], "lng": SITE2[1]})).json()
        t_in = (await c.post(f"{G}/terminals", json={"site_id": s1["id"], "name": "Main gate IN", "direction": "IN"})).json()
        t_out = (await c.post(f"{G}/terminals", json={"site_id": s1["id"], "name": "Main gate OUT", "direction": "OUT"})).json()
        t_dep = (await c.post(f"{G}/terminals", json={"site_id": s2["id"], "name": "Depot IN", "direction": "IN"})).json()
        t_off = (await c.post(f"{G}/terminals", json={"site_id": s1["id"], "name": "Old gate", "direction": "IN",
                                                      "is_active": False})).json()
    urls = {}
    for k in ("alice", "bob", "tess"):
        async with client(w[k]) as c:
            r = await c.get("/api/v1/hr/my-card")
            assert r.status_code == 200, r.text
            urls[k] = r.json()["url"]
            urls[k + "_slug"] = r.json()["slug"]
    w.update(site=s1["id"], site2=s2["id"], t_in=t_in["id"], t_out=t_out["id"], t_dep=t_dep["id"], t_off=t_off["id"], url=urls)
    for t in (t_in, t_out, t_dep, t_off):
        await _pair(w, t["id"], f"GATE {t['name']}")
    return w


async def _punches(emp_id):
    return (await _sql("SELECT count(*) FROM attendance_punches WHERE employee_id = :e AND voided_at IS NULL", e=emp_id))[0][0]


@DB
async def test_same_card_qr_public_share_and_gate_punch(world):
    w = await _gate(world)
    from app.core.config import settings
    # the reader reads exactly the M42 card URL; public sharing still works and never writes attendance
    assert w["url"]["alice"] == f"{settings.PUBLIC_APP_URL.rstrip('/')}/kartvizit/{w['url']['alice_slug']}"
    before = await _punches(w["e_alice"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=__import__("app.main").main.app), base_url="http://pub.test") as c:
        assert (await c.get(f"/api/v1/public/cards/{w['url']['alice_slug']}")).status_code == 200
        assert (await c.get(f"/api/v1/public/cards/{w['url']['alice_slug']}.vcf")).status_code == 200
        assert (await c.post(f"{G}/scan", json={"terminal_id": w["t_in"], "code": w["url"]["alice"]})).status_code in (401, 403)
    async with client(w["alice"]) as c:
        assert (await c.get("/api/v1/hr/my-card/qr.svg")).status_code == 200
    assert await _punches(w["e_alice"]) == before

    # no fresh fix -> refused (a copied/printed QR alone is never enough)
    r = await _scan(w["guard"], w["t_in"], w["url"]["alice"])
    assert r.status_code == 409 and "No fresh location" in r.json()["detail"]
    # fresh fix inside the geofence -> the reader records IN, shows the name
    r = await _loc(w["alice"])
    assert r.status_code == 200, r.text
    assert r.json()["site"].startswith("POVU Demo Site") and r.json()["seconds"] == 120
    r = await _scan(w["guard"], w["t_in"], w["url"]["alice"], rid="scan-1")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["direction"] == "IN" and p["employee"].startswith("POVU Alice") and not p["replay"] and p["photo"] is None
    assert p["gps_flags"] == []                                    # an ordinary phone fix carries no fake-GPS sign
    # replay by request id returns the same punch, nothing new
    r = await _scan(w["guard"], w["t_in"], w["url"]["alice"], rid="scan-1")
    assert r.status_code == 200 and r.json()["id"] == p["id"] and r.json()["replay"]
    # evidence is single use
    r = await _scan(w["guard"], w["t_in"], w["url"]["alice"], rid="scan-2")
    assert r.status_code == 409
    assert await _punches(w["e_alice"]) == before + 1
    # HR and ESS daily rows reconciled
    hr = await _sql("SELECT status, clock_in, notes FROM hr_attendance WHERE employee_id = :e AND attendance_date = :d",
                    e=w["e_alice"], d=date.fromisoformat(p["work_date"]))
    assert hr and hr[0][1] is not None and hr[0][2].startswith("gate: 1 punches")
    ev = await _sql("SELECT consumed_at IS NOT NULL, lat IS NOT NULL FROM attendance_location_checks WHERE employee_id = :e", e=w["e_alice"])
    assert ev == [(True, True)]
    audit = await _sql("SELECT count(*) FROM audit_logs WHERE event_type = 'ATTENDANCE_PUNCH' AND target_id = :t", t=p["id"])
    assert audit[0][0] == 1
    # the employee sees own days only
    async with client(w["alice"]) as c:
        me = (await c.get(f"{G}/me")).json()
    assert me["notice"].startswith("Your location is read once") and me["days"][0]["punches"] >= 1


@DB
async def test_location_and_reader_checks(world):
    w = await _gate(world)
    # stale, future, inaccurate, outside every site
    assert (await _loc(w["bob"], age=300)).status_code == 422
    assert (await _loc(w["bob"], age=-300)).status_code == 422
    r = await _loc(w["bob"], acc=500)
    assert r.status_code == 422 and "not accurate enough" in r.json()["detail"]
    r = await _loc(w["bob"], at=(-1.40, 36.60))
    assert r.status_code == 422 and "not at a registered" in r.json()["detail"]
    # missing time zone on the fix time / missing fields
    async with client(w["bob"]) as c:
        assert (await c.post(f"{G}/me/location", json={"lat": SITE[0], "lng": SITE[1], "accuracy_m": 10,
                                                       "fix_at": datetime.utcnow().isoformat()})).status_code == 422
        assert (await c.post(f"{G}/me/location", json={"lat": SITE[0], "lng": SITE[1]})).status_code == 422
    # fix at site 1, scanned at the depot reader -> wrong site
    assert (await _loc(w["bob"])).status_code == 200
    assert (await _scan(w["guard"], w["t_dep"], w["url"]["bob"])).status_code == 409
    # Bob's fix does not let anyone scan Alice's copied QR
    assert (await _scan(w["guard"], w["t_in"], w["url"]["alice"])).status_code == 409
    # malformed / foreign / tricky URLs are refused and never fetched
    for bad in ("https://evil.example.com/kartvizit/" + w["url"]["bob_slug"], w["url"]["bob"] + "/../x", w["url"]["bob"] + "?x=1",
                w["url"]["bob_slug"], "", "http://localhost:3000/kartvizit/", "x" * 400):
        r = await _scan(w["guard"], w["t_in"], bad)
        assert r.status_code == 422, (bad, r.text)
    assert (await _scan(w["guard"], w["t_in"], w["url"]["bob"].rsplit("/", 1)[0] + "/povu-nobody-xyz")).status_code == 404
    # switched-off and unknown readers; a reader of another company is invisible
    assert (await _scan(w["guard"], w["t_off"], w["url"]["bob"])).status_code == 409
    assert (await _scan(w["guard"], str(uuid.uuid4()), w["url"]["bob"])).status_code == 404
    assert (await _scan(w["coastguard"], w["t_in"], w["url"]["bob"])).status_code == 404
    # expired evidence
    await _sql("UPDATE attendance_location_checks SET expires_at = now() - interval '1 second' WHERE employee_id = :e "
               "AND consumed_at IS NULL", e=w["e_bob"])
    assert (await _scan(w["guard"], w["t_in"], w["url"]["bob"])).status_code == 409
    # concurrent duplicate scan: exactly one punch
    assert (await _loc(w["bob"])).status_code == 200
    rs = await asyncio.gather(_scan(w["guard"], w["t_in"], w["url"]["bob"]), _scan(w["guard"], w["t_in"], w["url"]["bob"]))
    assert sorted(r.status_code for r in rs) == [200, 409], [r.text for r in rs]
    # RBAC: employees cannot scan or read reports; the guard cannot read reports or manage sites
    assert (await _scan(w["alice"], w["t_in"], w["url"]["alice"])).status_code == 403
    async with client(w["guard"]) as c:
        assert (await c.get(f"{G}/report", params={"start": "2026-11-01", "end": "2026-11-02"})).status_code == 403
        assert (await c.post(f"{G}/sites", json={"name": "x", "lat": 0, "lng": 0})).status_code == 403
        assert (await c.get(f"{G}/terminals/active")).status_code == 200
    async with client(w["alice"]) as c:
        assert (await c.get(f"{G}/exceptions")).status_code == 403


@DB
async def test_revoked_card_and_terminated_employee(world):
    w = await _gate(world)
    assert (await _loc(w["tess"])).status_code == 200
    await _sql("UPDATE employee_business_cards SET status = 'REVOKED' WHERE employee_id = :e", e=w["e_tess"])
    assert (await _scan(w["guard"], w["t_in"], w["url"]["tess"])).status_code == 403
    assert (await _loc(w["tess"])).status_code == 403
    await _sql("UPDATE employee_business_cards SET status = 'PUBLISHED' WHERE employee_id = :e", e=w["e_tess"])
    await _sql("UPDATE hr_employees SET status = 'TERMINATED' WHERE id = :e", e=w["e_tess"])
    assert (await _scan(w["guard"], w["t_in"], w["url"]["tess"])).status_code == 403
    assert await _punches(w["e_tess"]) == 0


async def _exc(w, **body):
    async with client(w["hr1"]) as c:
        r = await c.post(f"{G}/exceptions", json={"employee_id": str(body.pop("emp")), "reason": "Phone battery flat at the gate",
                                                  **body})
        assert r.status_code == 200, r.text
        x = r.json()
        assert (await c.post(f"{G}/exceptions/{x['id']}/approve")).status_code == 403    # not by the requester
    async with client(w["hr2"]) as c:
        r = await c.post(f"{G}/exceptions/{x['id']}/approve")
        assert r.status_code == 200 and r.json()["status"] == "APPROVED", r.text
        assert (await c.post(f"{G}/exceptions/{x['id']}/approve")).status_code == 409
    return x


@DB
async def test_exceptions_overnight_repeated_breaks_report_and_payroll(world):
    w = await _gate(world)
    site = w["site"]
    # Alice, day shift 08:00-17:00 on Mon 2026-11-02: in late, lunch break, out with 30 min extra
    for d, t in (("IN", "08:10"), ("OUT", "12:00"), ("IN", "13:00"), ("OUT", "18:30")):
        await _exc(w, kind="ADD", emp=w["e_alice"], site_id=site, direction=d, punched_at=f"2026-11-02T{t}:00+03:00")
    # Bob, night shift 22:00-06:00 starting 2026-11-02: both punches belong to 2026-11-02
    for d, t in (("IN", "2026-11-02T22:05"), ("OUT", "2026-11-03T06:00")):
        await _exc(w, kind="ADD", emp=w["e_bob"], site_id=site, direction=d, punched_at=f"{t}:00+03:00")
    # a wrong punch for Alice on 11-05, then voided (history kept)
    await _exc(w, kind="ADD", emp=w["e_alice"], site_id=site, direction="IN", punched_at="2026-11-05T09:00:00+03:00")
    async with client(w["hr1"]) as c:
        ps = (await c.get(f"{G}/punches", params={"employee_id": str(w["e_alice"]), "start": "2026-11-05", "end": "2026-11-05"})).json()
    await _exc(w, kind="VOID", emp=w["e_alice"], punch_id=ps[0]["id"])
    # requests are validated
    async with client(w["hr1"]) as c:
        assert (await c.post(f"{G}/exceptions", json={"kind": "ADD", "employee_id": str(w["e_alice"]), "reason": "no phone today",
                                                      "site_id": site, "direction": "IN",
                                                      "punched_at": "2099-01-01T08:00:00+03:00"})).status_code == 422
        assert (await c.post(f"{G}/exceptions", json={"kind": "VOID", "employee_id": str(w["e_bob"]), "reason": "wrong person",
                                                      "punch_id": ps[0]["id"]})).status_code == 404
        rep = (await c.get(f"{G}/report", params={"start": "2026-11-02", "end": "2026-11-05"})).json()
        ps2 = (await c.get(f"{G}/punches", params={"employee_id": str(w["e_alice"]), "start": "2026-11-05", "end": "2026-11-05"})).json()
    assert ps2[0]["voided"] is True
    mine = {(r["employee_id"], r["work_date"]): r for r in rep}
    a2 = mine[(str(w["e_alice"]), "2026-11-02")]
    assert (a2["status"], a2["worked_minutes"], a2["break_minutes"], a2["late_minutes"], a2["overtime_candidate_minutes"]) == \
        ("WORKED", 560, 60, 10, 20), a2
    assert mine[(str(w["e_alice"]), "2026-11-03")]["status"] == "LEAVE"
    assert mine[(str(w["e_alice"]), "2026-11-04")]["status"] == "ABSENT"
    assert mine[(str(w["e_alice"]), "2026-11-05")]["status"] == "ABSENT"          # the only punch was voided
    b2 = mine[(str(w["e_bob"]), "2026-11-02")]
    assert (b2["worked_minutes"], b2["late_minutes"], b2["early_minutes"], b2["flags"]) == (475, 5, 0, [])
    assert (str(w["e_bob"]), "2026-11-03") not in mine or mine[(str(w["e_bob"]), "2026-11-03")]["status"] != "WORKED"
    hr = await _sql("SELECT status, clock_in, clock_out FROM hr_attendance WHERE employee_id = :e AND attendance_date = '2026-11-02'",
                    e=w["e_bob"])
    assert hr == [("LATE", time(22, 5), time(6, 0))]
    # the coast company sees none of it
    async with client(w["coastguard"]) as c:
        assert (await c.post(f"{G}/scan", json={"terminal_id": w["t_in"], "code": w["url"]["alice"]})).status_code == 404

    # payroll: gate hours -> draft timesheet -> existing approval -> payroll input (overtime only after approval)
    async with client(w["hr1"]) as c:
        r = await c.post("/api/v1/timesheets/", json={"employee_id": f"M58-alice-{w['s']}", "hr_employee_id": str(w["e_alice"]),
                                                     "employee_name": "POVU Alice", "period_start": "2026-11-02",
                                                     "period_end": "2026-11-08"})
        assert r.status_code == 201, r.text
        tid = r.json()["timesheet_id"]
        assert (await c.post(f"{G}/timesheets/{tid}/fill")).json() == {"lines_added": 2}
        assert (await c.post(f"{G}/timesheets/{tid}/fill")).json() == {"lines_added": 2}           # idempotent
        inp = (await c.get("/api/v1/timesheets/payroll-input", params={"period_start": "2026-11-02", "period_end": "2026-11-08"})).json()
        assert not [x for x in inp if x["employee_id"] == f"M58-alice-{w['s']}"]                     # not finalized yet
        assert (await c.post(f"/api/v1/timesheets/{tid}/submit", json={})).status_code == 200
        assert (await c.post(f"/api/v1/timesheets/{tid}/approve", json={"approver_name": "POVU HR"})).status_code == 200
        assert (await c.post(f"/api/v1/timesheets/{tid}/finalize", json={"finalized_by": "POVU HR"})).status_code == 200
        assert (await c.post(f"{G}/timesheets/{tid}/fill")).status_code == 409
        inp = (await c.get("/api/v1/timesheets/payroll-input", params={"period_start": "2026-11-02", "period_end": "2026-11-08"})).json()
    row = [x for x in inp if x["employee_id"] == f"M58-alice-{w['s']}"][0]
    assert (row["regular_hours"], row["overtime_hours"], row["total_hours"]) == (9.0, round(20 / 60, 2), round(9 + 20 / 60, 2))


@DB
async def test_review_fixes_void_manual_rows_fix_reuse_approver_and_timesheet(world):
    """M58.S01.T002 review fixes: a voided day loses the gate's HR row; a row HR wrote by hand is never overwritten; one GPS fix
    cannot mint two checks; the employee concerned never approves; a closed employee gets no manual punch; timesheet fill leaves
    hand-entered days alone."""
    w = await _gate(world)
    site = w["site"]
    # void: the gate-written HR row for the day goes away with its only punch (11-05 was voided in the test above)
    assert await _sql("SELECT 1 FROM hr_attendance WHERE employee_id = :e AND attendance_date = '2026-11-05'", e=w["e_alice"]) == []
    # a manual HR row (half day) is kept as HR wrote it when a gate punch lands on that day
    async with client(w["hr1"]) as c:
        r = await c.post("/api/v1/hr/attendance/", json={"employee_id": str(w["e_bob"]), "attendance_date": "2026-11-06",
                                                         "status": "HALF_DAY", "notes": "clinic visit, approved by supervisor"})
        assert r.status_code == 201, r.text
    await _exc(w, kind="ADD", emp=w["e_bob"], site_id=site, direction="IN", punched_at="2026-11-06T22:00:00+03:00")
    assert await _sql("SELECT status, notes FROM hr_attendance WHERE employee_id = :e AND attendance_date = '2026-11-06'",
                      e=w["e_bob"]) == [("HALF_DAY", "clinic visit, approved by supervisor")]
    # the same fix (same fix time) cannot be sent twice
    fix = {"lat": SITE[0], "lng": SITE[1], "accuracy_m": 12, "fix_at": _now(1)}
    async with client(w["alice"]) as c:
        assert (await c.post(f"{G}/me/location", json=fix)).status_code == 200
        r = await c.post(f"{G}/me/location", json=fix)
        assert r.status_code == 422 and "not fresh" in r.json()["detail"]
    # the approver may not be the employee the exception is about
    async with client(w["hr1"]) as c:
        x = (await c.post(f"{G}/exceptions", json={"kind": "ADD", "employee_id": str(w["e_bob"]), "reason": "Phone left at home",
                                                  "site_id": site, "direction": "IN", "punched_at": "2026-11-09T22:00:00+03:00"})).json()
        # Tess left (terminated above): no manual punch for her
        r = await c.post(f"{G}/exceptions", json={"kind": "ADD", "employee_id": str(w["e_tess"]), "reason": "Forgot the phone",
                                                  "site_id": site, "direction": "IN", "punched_at": "2026-11-09T08:00:00+03:00"})
        assert r.status_code == 409, r.text
    await _sql("UPDATE hr_employees SET user_id = :u WHERE id = :e", u=w["hr2"], e=w["e_bob"])
    try:
        async with client(w["hr2"]) as c:
            assert (await c.post(f"{G}/exceptions/{x['id']}/approve")).status_code == 403
    finally:
        await _sql("UPDATE hr_employees SET user_id = :u WHERE id = :e", u=w["bob"], e=w["e_bob"])
    # timesheet fill skips a day that already has hand-entered hours (no double count)
    async with client(w["hr1"]) as c:
        r = await c.post("/api/v1/timesheets/", json={"employee_id": f"M58-bob-{w['s']}", "hr_employee_id": str(w["e_bob"]),
                                                     "employee_name": "POVU Bob", "period_start": "2026-11-02", "period_end": "2026-11-02"})
        tid = r.json()["timesheet_id"]
        assert (await c.post(f"/api/v1/timesheets/{tid}/lines", json={"work_date": "2026-11-02", "hours_worked": "8",
                                                                     "notes": "typed by supervisor"})).status_code == 201
        assert (await c.post(f"{G}/timesheets/{tid}/fill")).json() == {"lines_added": 0}


async def _checks(emp_id):
    return [r[0] for r in await _sql("SELECT coalesce(flags, '') FROM attendance_location_checks WHERE employee_id = :e "
                                     "ORDER BY fix_at", e=emp_id)]


@DB
async def test_fake_gps_signs_and_site_network(world):
    """M58.S01.T002 (owner 2026-12-21): signs of a faked location are kept, shown to the reader and HR; a site may require its
    own network. A browser cannot read the phone's mock-location setting, so these are server-side signs only."""
    w = await _gate(world)
    # a fix typed in from the site's own coordinates with a 1 m accuracy: two signs, the punch still counts and carries them
    r = await _loc(w["alice"], at=SITE, acc=1.0)
    assert r.status_code == 200, r.text
    flags = (await _checks(w["e_alice"]))[-1]       # Alice sent this very point earlier too, so REPEATED_POSITION as well
    assert {"SITE_CENTRE_EXACT", "ACCURACY_TOO_GOOD"} <= set(flags.split(",")), flags
    r = await _scan(w["guard"], w["t_out"], w["url"]["alice"], rid="fake-1")
    assert r.status_code == 200 and r.json()["gps_flags"] == flags.split(","), r.text
    p = r.json()
    assert (await _sql("SELECT gps_flags FROM attendance_punches WHERE id = :i", i=p["id"])) == [(flags,)]
    audit = await _sql("SELECT details->>'gps_flags' FROM audit_logs WHERE event_type = 'ATTENDANCE_PUNCH' AND target_id = :t", t=p["id"])
    assert audit == [(flags,)]
    async with client(w["hr1"]) as c:
        rep = (await c.get(f"{G}/report", params={"start": p["work_date"], "end": p["work_date"]})).json()
    assert "GPS_CHECK" in next(x for x in rep if x["employee_id"] == str(w["e_alice"]))["flags"]

    # 17 km in a few seconds: impossible travel
    assert (await _loc(w["bob"], at=_near(SITE2))).status_code == 200
    assert (await _loc(w["bob"])).status_code == 200
    assert (await _checks(w["e_bob"]))[-1] == "IMPOSSIBLE_TRAVEL"
    # the very same position again, to the centimetre: repeated
    here = _near()
    assert (await _loc(w["bob"], at=here)).status_code == 200
    assert (await _loc(w["bob"], at=here)).status_code == 200
    assert (await _checks(w["e_bob"]))[-1] == "REPEATED_POSITION"
    # a slow, honest walk across the site carries no sign
    assert (await _loc(w["bob"])).status_code == 200
    assert (await _checks(w["e_bob"]))[-1] == ""

    # a site that requires its own network: a check from elsewhere is refused, from the site network accepted
    site2 = {"name": f"POVU Depot {w['s']}", "lat": SITE2[0], "lng": SITE2[1]}
    async with client(w["hr1"]) as c:
        assert (await c.post(f"{G}/sites", params={"site_id": w["site2"]}, json={**site2, "trusted_networks": "not-a-net"})).status_code == 422
        r = await c.post(f"{G}/sites", params={"site_id": w["site2"]}, json={**site2, "trusted_networks": "203.0.113.0/24, 2001:db8::/32"})
        assert r.status_code == 200 and r.json()["trusted_networks"] == "203.0.113.0/24, 2001:db8::/32", r.text
    await asyncio.sleep(1)   # a new fix after the last one
    r = await _loc(w["bob"], at=_near(SITE2))
    assert r.status_code == 422 and "site Wi-Fi" in r.json()["detail"], r.text      # the test client is 127.0.0.1
    async with client(w["hr1"]) as c:
        assert (await c.post(f"{G}/sites", params={"site_id": w["site2"]}, json={**site2, "trusted_networks": "127.0.0.0/8"})).status_code == 200
    assert (await _loc(w["bob"], at=_near(SITE2))).status_code == 200
    async with client(w["hr1"]) as c:
        r = await c.post(f"{G}/sites", params={"site_id": w["site2"]}, json={**site2, "trusted_networks": " "})
        assert r.status_code == 200 and r.json()["trusted_networks"] == ""


@DB
async def test_reader_is_bound_to_one_device(world):
    """M58.S01.T002 (owner 2026-12-21): a reader records only from the device paired with HR's one-time code."""
    w = await _gate(world)
    async with client(w["hr1"]) as c:
        t = (await c.post(f"{G}/terminals", json={"site_id": w["site"], "name": "Side gate IN", "direction": "IN"})).json()
    tid = t["id"]
    assert t["device_paired"] is False and "device_key_hash" not in t and "pairing_code_hash" not in t
    # not paired yet: nothing is recorded, whatever key is sent
    assert (await _loc(w["alice"])).status_code == 200
    r = await _scan(w["guard"], tid, w["url"]["alice"], key=None)
    assert r.status_code == 409 and "not paired" in r.json()["detail"], r.text
    # only HR makes codes; only a reader account pairs
    async with client(w["guard"]) as c:
        assert (await c.post(f"{G}/terminals/{tid}/pairing")).status_code == 403
    async with client(w["hr1"]) as c:
        code = (await c.post(f"{G}/terminals/{tid}/pairing")).json()
    assert len(code["code"]) == 9 and code["code"][4] == "-"
    async with client(w["alice"]) as c:
        assert (await c.post(f"{G}/terminals/pair", json={"code": code["code"], "device_label": "x"})).status_code == 403
    async with client(w["guard"]) as c:
        assert (await c.post(f"{G}/terminals/pair", json={"code": "AAAA-AAAA", "device_label": "x"})).status_code == 404
    # a reader account of another company cannot use this company's code
    async with client(w["coastguard"]) as c:
        assert (await c.post(f"{G}/terminals/pair", json={"code": code["code"], "device_label": "x"})).status_code == 404
    # pairing: lower case and without the dash is accepted; the code is single use
    async with client(w["guard"]) as c:
        r = await c.post(f"{G}/terminals/pair", json={"code": code["code"].replace("-", "").lower(), "device_label": " SIDE-01 "})
        assert r.status_code == 200, r.text
        key1 = r.json()["device_key"]
        assert r.json()["terminal"]["id"] == tid and r.json()["terminal"]["device_label"] == "SIDE-01" and len(key1) >= 40
        assert (await c.post(f"{G}/terminals/pair", json={"code": code["code"], "device_label": "x"})).status_code == 404
    assert (await _sql("SELECT device_key_hash <> :k FROM attendance_terminals WHERE id = :t", k=key1, t=tid)) == [(True,)]
    # a paired reader: no key or another key is refused, its own key records
    for bad in (None, "", "x" * 43, KEYS[w["t_in"]]):
        r = await _scan(w["guard"], tid, w["url"]["alice"], key=bad)
        assert r.status_code == 403 and "registered device" in r.json()["detail"], (bad, r.text)
    r = await _scan(w["guard"], tid, w["url"]["alice"], key=key1)
    assert r.status_code == 200, r.text
    # an expired code does nothing
    async with client(w["hr1"]) as c:
        late = (await c.post(f"{G}/terminals/{tid}/pairing")).json()
    await _sql("UPDATE attendance_terminals SET pairing_expires_at = now() - interval '1 second' WHERE id = :t", t=tid)
    async with client(w["guard"]) as c:
        assert (await c.post(f"{G}/terminals/pair", json={"code": late["code"], "device_label": "x"})).status_code == 404
    # re-pairing replaces the device: the old key stops working
    key2 = (await _pair(w, tid, "SIDE-02"))["device_key"]
    assert (await _loc(w["bob"])).status_code == 200
    assert (await _scan(w["guard"], tid, w["url"]["bob"], key=key1)).status_code == 403
    assert (await _scan(w["guard"], tid, w["url"]["bob"], key=key2)).status_code == 200
    async with client(w["hr1"]) as c:
        row = next(x for x in (await c.get(f"{G}/terminals")).json() if x["id"] == tid)
        assert row["device_paired"] and row["device_label"] == "SIDE-02" and row["device_bound_at"]
        # unpair: the reader refuses again until a new device is paired
        assert (await c.post(f"{G}/terminals/{tid}/unpair")).json()["device_paired"] is False
    r = await _scan(w["guard"], tid, w["url"]["bob"], key=key2)
    assert r.status_code == 409 and "not paired" in r.json()["detail"]
    events = await _sql("SELECT event_type, count(*) FROM audit_logs WHERE target_id = :t AND event_type LIKE 'ATTENDANCE_READER%' "
                        "GROUP BY event_type ORDER BY 1", t=tid)
    assert events == [("ATTENDANCE_READER_PAIRED", 2), ("ATTENDANCE_READER_PAIRING_CODE", 3), ("ATTENDANCE_READER_UNPAIRED", 1)]
