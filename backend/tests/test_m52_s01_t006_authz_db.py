"""M52.S01.T006 adversarial authorization checks through the real app on disposable PostgreSQL.

Two synthetic companies (POVU Alpha / POVU Beta) and a set of users who each hold only part of the rights:
* company isolation: a user of company A cannot read, change, list or summarise company B or its branches;
* van sales: van data, stock, visits, sales, reconciliations, reports and AI are limited to the van's driver / route rep or a
  supervisor / logistics manager, van administration and fleet reports to managers only; every change is audited;
* global search only returns categories the caller has a right in; audit export needs the export right;
* payroll_ke writes, marketplace connector tests and number-series increments need more than a view right;
* calendar resource bookings are cancelled only by the booker or a calendar administrator;
* AI agent tools run as the owner and refuse a user without the underlying right.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.core.deps import get_current_user
from app.db.session import AsyncSessionLocal, engine

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    await engine.dispose()


def _as(user, *codes, superuser=False):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=user.id, username=user.username, email=user.email, full_name=user.full_name, is_superuser=superuser,
                           is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms,
                                                                                    access_scopes=[])])


class _Client:
    def __init__(self, app, users):
        self.app, self.users = app, users

    async def __aenter__(self):
        self.c = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://t")
        return self

    async def __aexit__(self, *a):
        self.app.dependency_overrides.pop(get_current_user, None)
        await self.c.aclose()

    def who(self, key):
        self.app.dependency_overrides[get_current_user] = lambda: self.users[key]
        return self.c


PERMS = {
    "a": ("company.view", "company.edit"), "b": ("company.view", "company.edit"),
    "drv": ("field.edit",), "rep": ("field.edit",), "other": ("field.edit", "sales.view"), "nobody": ("field.view",),
    "sup": ("field.supervise",), "log": ("logistics.edit",),
    "audit_view": ("audit.view",), "audit_exp": ("audit.view", "audit.export"),
    "pk_view": ("payroll_ke.view",), "pk_create": ("payroll_ke.view", "payroll_ke.create"),
    "int_view": ("integrations.view",), "int_edit": ("integrations.view", "integrations.edit"),
    "util_view": ("utilities.view",), "util_manage": ("utilities.view", "utilities.manage"),
    "field_only": ("field.view",), "sales_view": ("sales.view",),
    "cal1": ("company.view",), "cal2": ("company.view",), "caladm": ("company.edit",),
    "datasync_view": ("sales.view",), "crm_admin": ("crm.view_all",),
    "bare": (),   # a van driver with no module right at all
}


async def _setup():
    from app.models.company import Branch, Company, UserCompanyAccess
    from app.models.field_sales import SalesRep, SalesRoute
    from app.models.master import Product, ProductCategory
    from app.models.sales import Customer, CustomerChannel
    from app.models.user import User
    from app.models.van_sales import Van

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        assert engine.url.host in {"127.0.0.1", "localhost", "::1"} and engine.url.port != 5432
        users = {k: User(email=f"{k}-{s}@example.com", username=f"{k}{s}", full_name=k.title(), hashed_password="x") for k in PERMS}
        db.add_all(users.values())
        alpha, beta = Company(name=f"POVU Alpha {s}", short_code=f"PA{s}"), Company(name=f"POVU Beta {s}", short_code=f"PB{s}")
        db.add_all([alpha, beta])
        await db.flush()
        ba, bb = (Branch(company_id=alpha.id, name="Alpha plant", branch_code=f"A{s}"[:20]),
                  Branch(company_id=beta.id, name="Beta plant", branch_code=f"B{s}"[:20]))
        db.add_all([ba, bb, UserCompanyAccess(user_id=users["a"].id, company_id=alpha.id),
                    UserCompanyAccess(user_id=users["b"].id, company_id=beta.id)])
        rep = SalesRep(code=f"R-{s}", name="Van Rep", user_id=users["rep"].id)
        cust = Customer(code=f"C-{s}", name=f"POVU Outlet Mwangaza {s}", channel=CustomerChannel.RETAIL, currency="KES")
        product = Product(sku=f"POVU-DISH-500-{s}", name=f"POVU Dish Liquid 500 ml {s}", category=ProductCategory.HOUSEHOLD,
                          selling_price=Decimal("120"))
        db.add_all([rep, cust, product])
        await db.flush()
        route = SalesRoute(code=f"RT-{s}", name="Route", assigned_rep_id=rep.id)
        db.add(route)
        await db.flush()
        van = Van(van_code=f"VAN-{s}", driver_id=users["drv"].id, route_id=route.id)
        van2 = Van(van_code=f"VAN2-{s}", driver_id=users["other"].id)
        db.add_all([van, van2])
        await db.commit()
        return SimpleNamespace(s=s, U={k: _as(u, *PERMS[k]) for k, u in users.items()}, alpha=alpha.id, beta=beta.id,
                               ba=ba.id, bb=bb.id, van=van.id, van2=van2.id, cust=cust.name, cust_id=cust.id, product=product.id)


@pytest.mark.asyncio
async def test_company_isolation_between_two_companies():
    from app.main import app
    d = await _setup()
    async with _Client(app, d.U) as k:
        c = k.who("a")
        assert (await c.get(f"/api/v1/companies/{d.alpha}")).status_code == 200
        assert (await c.get(f"/api/v1/companies/{d.beta}")).status_code == 403
        assert (await c.get(f"/api/v1/companies/{d.beta}/branches")).status_code == 403
        assert (await c.get(f"/api/v1/companies/{d.beta}/summary")).status_code == 403
        assert (await c.get(f"/api/v1/companies/{d.beta}/users")).status_code == 403
        assert (await c.patch(f"/api/v1/companies/{d.beta}", json={"name": "Hijacked"})).status_code == 403
        assert (await c.patch(f"/api/v1/companies/branches/{d.bb}", json={"name": "Hijacked", "branch_code": "HJ"})).status_code == 403
        assert (await c.post(f"/api/v1/companies/{d.beta}/set-default")).status_code == 403
        listed = {x["id"] for x in (await c.get("/api/v1/companies/")).json()}
        assert str(d.alpha) in listed and str(d.beta) not in listed
        c = k.who("b")
        assert (await c.get(f"/api/v1/companies/{d.alpha}")).status_code == 403
        assert str(d.alpha) not in {x["id"] for x in (await c.get("/api/v1/companies/")).json()}
    from app.models.company import Branch, Company
    async with AsyncSessionLocal() as db:
        assert (await db.get(Company, d.beta)).name.startswith("POVU Beta")
        assert (await db.get(Branch, d.bb)).name == "Beta plant"


@pytest.mark.asyncio
async def test_van_data_admin_reports_and_ai_are_limited_and_audited():
    from app.main import app
    from app.models.audit_log import AuditLog
    d = await _setup()
    V = "/api/v1/van-sales"
    async with _Client(app, d.U) as k:
        # a user with a field/sales right who is not this van's driver or rep, and a read-only field user
        for who in ("other", "nobody"):
            c = k.who(who)
            for path in (f"/vans/{d.van}", f"/vans/{d.van}/stock", f"/vans/{d.van}/visits", f"/vans/{d.van}/transactions",
                         f"/vans/{d.van}/reconciliations", f"/reports/van/{d.van}/summary"):
                assert (await c.get(V + path)).status_code == 403, (who, path)
        c = k.who("other")
        assert (await c.get(f"{V}/reports/route-performance")).status_code == 403
        assert (await c.get(f"{V}/reports/driver-performance")).status_code == 403
        assert (await c.post(f"{V}/ai/run")).status_code == 403
        assert (await c.get(f"{V}/ai/recommendations")).status_code == 403
        assert (await c.post(f"{V}/vans", json={"van_code": f"X-{d.s}"})).status_code == 403
        assert (await c.patch(f"{V}/vans/{d.van}", json={"notes": "mine now"})).status_code == 403
        assert (await c.post(f"{V}/vans/{d.van}/stock/load", json={"lines": []})).status_code == 403
        assert (await c.post(f"{V}/vans/{d.van}/visits", json={"customer_id": str(uuid.uuid4()), "route_date": date.today().isoformat(),
                                                               "sequence_no": 1})).status_code == 403
        assert (await c.post(f"{V}/reconciliations/{uuid.uuid4()}/approve")).status_code == 403
        # the list holds only the caller's own vans
        mine = {v["id"] for v in (await c.get(f"{V}/vans")).json()}
        assert str(d.van2) in mine and str(d.van) not in mine
        # day-log GPS trails of other reps are for supervisors; everyone else sees their own only
        assert all(r["rep_user_id"] in (None, str(d.U["other"].id)) for r in (await c.get(f"{V}/rep-day-log")).json())

        # driver and route rep see the van; a rep is no fleet manager
        for who in ("drv", "rep"):
            c = k.who(who)
            for path in (f"/vans/{d.van}", f"/vans/{d.van}/stock", f"/vans/{d.van}/visits", f"/reports/van/{d.van}/summary"):
                assert (await c.get(V + path)).status_code == 200, (who, path)
            assert str(d.van) in {v["id"] for v in (await c.get(f"{V}/vans")).json()}
            assert (await c.get(f"{V}/reports/route-performance")).status_code == 403
            assert (await c.patch(f"{V}/vans/{d.van}", json={"notes": "x"})).status_code == 403

        # supervisor and logistics manager do everything, and the change leaves an audit entry
        for who in ("sup", "log"):
            c = k.who(who)
            assert (await c.get(f"{V}/reports/route-performance")).status_code == 200
            assert (await c.get(f"{V}/reports/driver-performance")).status_code == 200
            assert {str(d.van), str(d.van2)} <= {v["id"] for v in (await c.get(f"{V}/vans")).json()}
        r = await k.who("sup").patch(f"{V}/vans/{d.van}", json={"notes": f"checked {d.s}"})
        assert r.status_code == 200, r.text
        r = await k.who("log").post(f"{V}/vans", json={"van_code": f"NEW-{d.s}"})
        assert r.status_code == 201, r.text
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(AuditLog).where(AuditLog.module == "van_sales"))).scalars().all()
        mine = [x for x in rows if x.actor_email in (f"sup-{d.s}@example.com", f"log-{d.s}@example.com")]
        assert {x.event_type for x in mine} >= {"VAN_UPDATED", "VAN_CREATED"}
        upd = next(x for x in mine if x.event_type == "VAN_UPDATED")
        assert upd.target_id == str(d.van) and upd.actor_id is not None and upd.details == {"fields": ["notes"], "outcome": "SUCCESS"}


@pytest.mark.asyncio
async def test_van_driver_without_module_rights_sells_from_own_van_only():
    """Owner 2026-12-07: a van driver uses their own van (stock, sale, payment, day-end) with no sales right; loading,
    other vans and fleet reports stay closed. The Field app flag van_driver opens the POS screen."""
    from app.api.v1.endpoints.auth import _work_links
    from app.main import app
    from app.models.van_sales import Van, VanStock
    d = await _setup()
    async with AsyncSessionLocal() as db:
        own = Van(van_code=f"VAN3-{d.s}", driver_id=d.U["bare"].id)
        db.add(own)
        await db.flush()
        db.add(VanStock(van_id=own.id, item_id=d.product, quantity=Decimal("5")))
        await db.commit()
        own_id = own.id
        flags = await _work_links(db, d.U["bare"])
        assert flags["van_driver"] is True and flags["field_app"] is True
        assert (await _work_links(db, d.U["nobody"]))["van_driver"] is False
    V = "/api/v1/van-sales"
    sale = {"customer_id": str(d.cust_id), "txn_type": "SALE", "txn_datetime": "2026-12-07T09:00:00.000Z",
            "offline_id": f"bare-{d.s}", "lines": [{"item_id": str(d.product), "quantity": "1", "unit_price": "120"}]}
    async with _Client(app, d.U) as k:
        c = k.who("bare")
        assert [v["id"] for v in (await c.get(f"{V}/vans")).json()] == [str(own_id)]
        assert (await c.get(f"{V}/vans/{own_id}/stock")).status_code == 200
        # the POS picks from the van: its customers by name/code (no sales list right needed), products on the van only
        assert (await c.get("/api/v1/sales/customers/", params={"search": d.s})).status_code == 403
        picked = (await c.get(f"{V}/vans/{own_id}/pick/customer", params={"search": f"C-{d.s}"})).json()
        assert picked == [{"id": str(d.cust_id), "label": d.cust, "sub": f"C-{d.s}"}]
        assert [p["sub"] for p in (await c.get(f"{V}/vans/{own_id}/pick/product")).json()] == [f"POVU-DISH-500-{d.s}"]
        assert (await c.get(f"{V}/vans/{d.van}/pick/customer")).status_code == 403     # someone else's van
        assert (await c.get(f"{V}/vans/{d.van}/pick/product")).status_code == 403
        r = await c.post(f"{V}/vans/{own_id}/transactions", json=sale)
        assert r.status_code == 201, r.text
        pay = {"method": "MPESA", "amount": "120", "collected_at": "2026-12-07T09:05:00Z", "offline_id": f"bpay-{d.s}"}
        assert (await c.post(f"{V}/transactions/{r.json()['id']}/payments", json=pay)).status_code == 201
        assert (await c.post(f"{V}/vans/{own_id}/reconciliations", json={"route_date": "2026-12-07"})).status_code == 201
        assert (await c.get(f"{V}/vans/{d.van}/stock")).status_code == 403          # someone else's van
        assert (await c.post(f"{V}/vans/{d.van}/transactions", json={**sale, "offline_id": f"x-{d.s}"})).status_code == 403
        assert (await c.post(f"{V}/vans/{own_id}/stock/load", json={"lines": []})).status_code == 403   # loading is a supervisor task
        assert (await c.get(f"{V}/reports/route-performance")).status_code == 403
        assert (await k.who("nobody").get(f"{V}/vans/{own_id}/stock")).status_code == 403


@pytest.mark.asyncio
async def test_van_sale_and_payment_are_audited_for_the_driver_only():
    from app.main import app
    from app.models.audit_log import AuditLog
    d = await _setup()
    V = "/api/v1/van-sales"
    sale = {"customer_id": str(d.cust_id), "txn_type": "SALE", "txn_datetime": "2026-11-26T09:00:00.000Z",
            "offline_id": f"pos-{d.s}", "lines": [{"item_id": str(d.product), "quantity": "2", "unit_price": "120"}]}
    from app.models.van_sales import VanStock
    async with AsyncSessionLocal() as db:      # the van holds the goods it sells (a sale above van stock is refused)
        db.add(VanStock(van_id=d.van, item_id=d.product, quantity=Decimal("5")))
        await db.commit()
    async with _Client(app, d.U) as k:
        assert (await k.who("other").post(f"{V}/vans/{d.van}/transactions", json=sale)).status_code == 403
        assert (await k.who("other").post(f"{V}/vans/{d.van}/sync", json={"transactions": []})).status_code == 403
        r = await k.who("drv").post(f"{V}/vans/{d.van}/transactions", json=sale)
        assert r.status_code == 201, r.text
        txn = r.json()["id"]
        assert (await k.who("other").get(f"{V}/transactions/{txn}")).status_code == 403
        assert (await k.who("drv").get(f"{V}/transactions/{txn}")).status_code == 200
        pay = {"method": "CASH", "amount": "10", "collected_at": "2026-11-26T09:05:00Z", "offline_id": f"pay-{d.s}"}
        assert (await k.who("other").post(f"{V}/transactions/{txn}/payments", json=pay)).status_code == 403
        assert (await k.who("drv").post(f"{V}/transactions/{txn}/payments", json=pay)).status_code == 201
        assert (await k.who("drv").post(f"{V}/vans/{d.van}/sync", json={"transactions": []})).status_code == 201
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(AuditLog).where(AuditLog.module == "van_sales", AuditLog.target_id == str(d.van)))).scalars().all()
        mine = [x for x in rows if x.actor_email == f"drv-{d.s}@example.com"]
        assert sorted(x.event_type for x in mine) == ["VAN_PAYMENT_ADDED", "VAN_SALE_CREATED", "VAN_SYNC"]
        assert not [x for x in rows if x.actor_email == f"other-{d.s}@example.com"]   # refused attempts leave no entry


@pytest.mark.asyncio
async def test_global_search_only_returns_categories_the_caller_has_a_right_in():
    from app.main import app
    d = await _setup()
    async with _Client(app, d.U) as k:
        q = {"q": d.cust}
        assert (await k.who("field_only").get("/api/v1/search/", params=q)).json()["records"] == []
        hits = (await k.who("sales_view").get("/api/v1/search/", params=q)).json()["records"]
        assert [h["type"] for h in hits] == ["customer"]
        assert (await k.who("field_only").get("/api/v1/search/", params={"q": f"POVU-DISH-500-{d.s}"})).json()["records"] == []


@pytest.mark.asyncio
async def test_exports_writes_and_counters_need_more_than_view():
    from app.main import app
    d = await _setup()
    async with _Client(app, d.U) as k:
        assert (await k.who("audit_view").get("/api/v1/audit/export")).status_code == 403
        assert (await k.who("audit_exp").get("/api/v1/audit/export")).status_code == 200
        tier = {"tier_name": "T", "contribution_rate_pct": 2.75, "min_contribution": 300, "effective_date": "2026-01-01"}
        assert (await k.who("pk_view").post("/api/v1/payroll-ke/shif-tiers", json=tier)).status_code == 403
        assert (await k.who("pk_view").post("/api/v1/payroll-ke/shif-tiers/seed-defaults")).status_code == 403
        assert (await k.who("int_view").post("/api/v1/integrations/marketplace/any/test")).status_code == 403
        assert (await k.who("int_edit").post("/api/v1/integrations/marketplace/any/test")).status_code == 404   # allowed, unknown connector
        assert (await k.who("util_view").post("/api/v1/utilities/number-series/next/sales_order")).status_code == 403


@pytest.mark.asyncio
async def test_calendar_booking_is_cancelled_only_by_the_booker_or_an_administrator():
    from app.main import app
    from app.models.calendar import BookingStatus, CalendarResource, ResourceBooking
    d = await _setup()
    rid, bid = str(uuid.uuid4()), str(uuid.uuid4())
    start = datetime.utcnow() + timedelta(days=3)
    async with AsyncSessionLocal() as db:
        db.add(CalendarResource(resource_id=rid, name=f"POVU Meeting Room {d.s}", resource_type="room"))
        await db.flush()
        db.add(ResourceBooking(booking_id=bid, resource_id=rid, start_datetime=start, end_datetime=start + timedelta(hours=1),
                               booked_by=d.U["cal1"].username))
        await db.commit()
    async with _Client(app, d.U) as k:
        assert (await k.who("cal2").delete(f"/api/v1/calendar/bookings/{bid}")).status_code == 404
        async with AsyncSessionLocal() as db:
            assert (await db.get(ResourceBooking, bid)).status != BookingStatus.CANCELLED
        assert (await k.who("cal1").delete(f"/api/v1/calendar/bookings/{bid}")).status_code == 200
        async with AsyncSessionLocal() as db:
            assert (await db.get(ResourceBooking, bid)).status == BookingStatus.CANCELLED
        # a new booking records the session user, whatever the request body says
        r = await k.who("cal2").post("/api/v1/calendar/bookings", json={
            "resource_id": rid, "start_datetime": (start + timedelta(days=1)).isoformat(),
            "end_datetime": (start + timedelta(days=1, hours=1)).isoformat(), "booked_by": "someone-else"})
        assert r.status_code == 200, r.text
        assert r.json()["booked_by"] == d.U["cal2"].username


@pytest.mark.asyncio
async def test_agent_tools_refuse_a_user_without_the_underlying_right():
    from app.services import agent_service as ags
    d = await _setup()
    async with AsyncSessionLocal() as db:
        for tool, ok_user in (("overdue_invoices", "sales_view"),):
            with pytest.raises(ags.AgentError):
                await ags.TOOLS[tool]["fn"](db, d.U["field_only"], {})
            assert isinstance(await ags.TOOLS[tool]["fn"](db, d.U[ok_user], {}), list)
        for tool in ("customer_health", "quote_content", "audience_brief"):
            with pytest.raises(ags.AgentError):
                await ags.TOOLS[tool]["fn"](db, d.U["field_only"], {})


@pytest.mark.asyncio
async def test_data_sync_definitions_are_for_crm_administrators():
    from app.main import app
    d = await _setup()
    async with _Client(app, d.U) as k:
        assert (await k.who("datasync_view").get("/api/v1/data-sync")).status_code == 403
        assert (await k.who("datasync_view").get("/api/v1/data-sync/quality")).status_code == 403
        assert (await k.who("crm_admin").get("/api/v1/data-sync")).status_code == 200
