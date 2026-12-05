"""M56.S02.T001 POS completion on a disposable DB (ECO_DB=1), app as a NON-superuser role (row level security applies).

Behaviours re-specified clean-room from opensourcepos (no code copied). Synthetic POVU data only; M-Pesa runs against the local
Daraja simulator (tests/provider_sim). Covers: a return restores stock and reverses the GL once (second attempt 409), partial returns,
hold / resume keeps prices and an expired hold is released, a 60/40 cash / M-Pesa split sums exactly with change on cash only, a
discount above the threshold needs pos.discount_override, barcode / GS1 scan, and company isolation of the POS tables.
"""
import asyncio
import os
import uuid
from datetime import date
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m56pos_app", "m56app"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import


def D(v) -> Decimal:
    return Decimal(str(v))


def _gtin(body13: str) -> str:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body13)))
    return body13 + str((10 - total % 10) % 10)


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
    from app.models.finance import AccountingPostingRule, AccountType, ChartOfAccount
    from app.models.gs1 import ProductGS1Config
    from app.models.inventory import Stock, StockType
    from app.models.master import Product, ProductCategory, Warehouse, WarehouseType
    from app.models.role import Permission, Role
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)   # rows below go to the default company A
    s = uuid.uuid4().hex[:6]
    w = {"s": s}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        B = Company(name=f"POVU Coast {s}", short_code=f"PC{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)

        async def perm(code):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            return p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        cashier_p = [await perm(c) for c in ("sales.view", "sales.create", "products.view", "inventory.view", "mpesa.initiate_payment")]
        manager_p = cashier_p + [await perm("pos.void"), await perm("pos.discount_override")]
        r_cash = Role(name=f"m56-pos-cashier-{s}", description="synthetic", permissions=cashier_p)
        r_mgr = Role(name=f"m56-pos-manager-{s}", description="synthetic", permissions=manager_p)
        users = {}
        for key, role, comp in (("cashier", r_cash, A), ("cashier2", r_cash, A), ("manager", r_mgr, A), ("coast", r_mgr, B)):
            u = User(email=f"m56pos-{key}-{s}@example.com", username=f"m56pos{key}{s}", full_name=f"POVU {key}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[role])
            db.add(u)
            users[key] = (u, comp)
        wh = Warehouse(code=f"WH-POS-{s}", name="POVU shop floor", warehouse_type=WarehouseType.FINISHED_GOODS, is_active=True)
        gtin = _gtin("0616" + str(uuid.uuid4().int)[:9])
        soap = Product(sku=f"POVU-DISH-500-{s}", name="POVU Safi dish soap 500 ml", category=ProductCategory.HOUSEHOLD,
                       barcode=f"61640{uuid.uuid4().int % 10 ** 8:08d}", selling_price=Decimal("100"))
        floor = Product(sku=f"POVU-FLOOR-1L-{s}", name="POVU Usafi floor cleaner 1 l", category=ProductCategory.HOUSEHOLD,
                        selling_price=Decimal("500"), etims_tax_type="A")      # exempt: the server takes VAT from here
        till, rev, vat = (ChartOfAccount(code=f"TIL{s}", name="Till", account_type=AccountType.ASSET, currency="KES"),
                          ChartOfAccount(code=f"REV{s}", name="Counter sales", account_type=AccountType.REVENUE, currency="KES"),
                          ChartOfAccount(code=f"VAT{s}", name="Output VAT", account_type=AccountType.LIABILITY, currency="KES"))
        db.add_all([wh, soap, floor, till, rev, vat])
        await db.flush()
        for u, comp in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=comp.id, is_default=True))
        db.add(ProductGS1Config(product_id=floor.id, gtin=gtin))
        for p in (soap, floor):
            db.add(Stock(stock_type=StockType.PRODUCT, warehouse_id=wh.id, product_id=p.id, quantity_on_hand=Decimal("50"),
                         quantity_available=Decimal("50"), quantity_reserved=Decimal("0")))
        await db.execute(text("UPDATE accounting_posting_rules SET is_active = false WHERE source_module = 'pos'"))
        db.add(AccountingPostingRule(source_module="pos", source_event="POS_SALE", rule_name=f"POS {s}", debit_account_id=till.id,
                                     credit_account_id=rev.id, tax_account_id=vat.id, priority=1, is_active=True))
        await db.flush()
        await db.execute(text("UPDATE user_role SET company_id = :b WHERE user_id = :u"), {"b": B.id, "u": users["coast"][0].id})
        await db.commit()
        w.update(A=A.id, B=B.id, wh=wh.id, soap=soap.id, soap_barcode=soap.barcode, floor=floor.id, gtin=gtin, till=till.id,
                 rev=rev.id, vat=vat.id, **{k: u.id for k, (u, _) in users.items()})
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


@pytest.fixture(autouse=True)
async def _env(monkeypatch):
    import tests.provider_sim.daraja_app as daraja_app
    from app.core import provider_http
    from app.core.config import settings
    sim = daraja_app.make_app()
    provider_http.set_test_transport(httpx.ASGITransport(app=sim))
    for k, v in {**daraja_app.sim_settings("http://daraja.test"), "PROVIDER_EGRESS": "local"}.items():
        monkeypatch.setattr(settings, k, v)
    yield
    provider_http.set_test_transport(None)
    from app.db.session import engine
    await engine.dispose()


def client(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m56pos.test",
                             headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


async def _stock(w, product):
    return (await _sql("SELECT quantity_on_hand FROM stocks WHERE warehouse_id = :w AND product_id = :p AND lot_id IS NULL",
                       w=w["wh"], p=product))[0][0]


async def _open(c, w, register="REG-A"):
    r = await c.get("/api/v1/pos/sessions/current")
    if r.json():
        return r.json()
    r = await c.post("/api/v1/pos/sessions", json={"register_id": register, "opening_float": "100", "warehouse_id": str(w["wh"])})
    assert r.status_code == 201, r.text[:300]
    return r.json()


def _line(product, qty, price, **kw):
    return {"product_id": str(product), "qty": str(qty), "unit_price": str(price), **{k: str(v) for k, v in kw.items()}}


@DB
@pytest.mark.asyncio
async def test_return_restores_stock_and_reverses_the_gl_once(world):
    w = world
    before = await _stock(w, w["soap"])
    async with client(w["cashier"]) as c:
        await _open(c, w)
        r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 3, 100)], "amount_paid": "400"})
        assert r.status_code == 201, r.text[:300]
        sale = r.json()
        assert D(sale["sale_total"]) == D("348.00") and D(sale["change_given"]) == D("52.00") and sale["payments"][0]["method"] == "CASH"
        assert await _stock(w, w["soap"]) == before - 3
        assert (await c.post(f"/api/v1/pos/sales/{sale['id']}/return", json={})).status_code == 403   # cashier: no pos.void
    async with client(w["manager"]) as c:
        await _open(c, w, "REG-M")
        r = await c.post(f"/api/v1/pos/sales/{sale['id']}/return", json={})
        assert r.status_code == 201, r.text[:300]
        ret = r.json()
        assert ret["sale_type"] == "RETURN" and ret["original_sale_id"] == sale["id"] and D(ret["sale_total"]) == D("348.00")
        assert await _stock(w, w["soap"]) == before, "the return puts the stock back"
        r2 = await c.post(f"/api/v1/pos/sales/{sale['id']}/return", json={})
        assert r2.status_code == 409, "a second return of the same lines is refused"
        assert (await c.post(f"/api/v1/pos/sales/{sale['id']}/void")).status_code == 409   # returned: no void on top
    rows = await _sql("SELECT entry_no, reversed_by_entry_id IS NOT NULL FROM journal_entries WHERE source_module = 'pos' "
                      "AND source_event = 'POS_SALE' AND source_id = :i", i=sale["id"])
    assert len(rows) == 1 and rows[0][1], "the sale's entry is reversed exactly once"
    revs = await _sql("SELECT count(*) FROM journal_entries WHERE entry_no = :e", e=f"REV-{rows[0][0]}"[:50])
    assert revs[0][0] == 1

    # partial return: 1 of 4 back, then asking for 4 more is 409
    async with client(w["cashier"]) as c:
        sale = (await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 4, 100)], "amount_paid": "464"})).json()
    async with client(w["manager"]) as c:
        line_id = sale["lines"][0]["id"]
        r = await c.post(f"/api/v1/pos/sales/{sale['id']}/return", json={"lines": [{"line_id": line_id, "qty": "1"}]})
        assert r.status_code == 201 and D(r.json()["sale_total"]) == D("116.00"), r.text[:300]
        part = r.json()
        r = await c.post(f"/api/v1/pos/sales/{sale['id']}/return", json={"lines": [{"line_id": line_id, "qty": "4"}]})
        assert r.status_code == 409
        r = await c.post(f"/api/v1/pos/sales/{sale['id']}/return", json={"lines": [{"line_id": line_id, "qty": "2"},
                                                                                   {"line_id": line_id, "qty": "2"}]})
        assert r.status_code == 422, "the same line twice in one return would refund it twice (M56 gate finding 1)"
    gl = await _sql("SELECT l.account_id, l.debit, l.credit FROM journal_entries e JOIN journal_lines l ON l.entry_id = e.id "
                    "WHERE e.source_event = 'POS_RETURN' AND e.source_id = :i", i=part["id"])
    assert {(a, d, cr) for a, d, cr in gl} == {
        (w["rev"], Decimal("100.00"), Decimal("0")), (w["vat"], Decimal("16.00"), Decimal("0")), (w["till"], Decimal("0"), Decimal("116.00"))}
    assert await _stock(w, w["soap"]) == before - 3


@DB
@pytest.mark.asyncio
async def test_hold_resume_keeps_prices_and_an_expired_hold_is_released(world):
    w = world
    async with client(w["cashier"]) as c:
        await _open(c, w)
        r = await c.post("/api/v1/pos/sales/hold", json={"lines": [_line(w["soap"], 2, 100, discount_pct=5)]})
        assert r.status_code == 201, r.text[:300]
        held = r.json()
        assert held["status"] == "HELD" and D(held["sale_total"]) == D("220.40")
    async with client(w["cashier2"]) as c:          # another cashier at the same register sees and resumes it
        await _open(c, w)
        assert held["id"] in [h["id"] for h in (await c.get("/api/v1/pos/sales/held")).json()]
        r = await c.post("/api/v1/pos/sales", json={"held_sale_id": held["id"], "lines": [_line(w["soap"], 2, 1, discount_pct=10)], "amount_paid": "300"})
        assert r.status_code == 201 and D(r.json()["sale_total"]) == D("208.80"), "the held price is kept, the cart's discount applies"
        assert held["id"] not in [h["id"] for h in (await c.get("/api/v1/pos/sales/held")).json()]
        # expiry
        h2 = (await c.post("/api/v1/pos/sales/hold", json={"lines": [_line(w["soap"], 1, 100)]})).json()
        await _sql("UPDATE pos_sales SET held_until = now() - interval '1 minute' WHERE id = :i", i=h2["id"])
        r = await c.post("/api/v1/pos/sales", json={"held_sale_id": h2["id"], "lines": [], "amount_paid": "200"})
        assert r.status_code == 409, "an expired hold cannot be resumed"
    from app.api.v1.endpoints.pos import release_expired_holds
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    with company_context(w["A"]):
        async with AsyncSessionLocal() as db:
            assert await release_expired_holds(db) >= 1
    assert (await _sql("SELECT status::text FROM pos_sales WHERE id = :i", i=h2["id"]))[0][0] == "RELEASED"
    async with client(w["cashier2"]) as c:
        assert (await c.post("/api/v1/pos/sales", json={"held_sale_id": h2["id"], "lines": []})).status_code == 404
        assert h2["id"] not in [x["id"] for x in (await c.get("/api/v1/pos/sales")).json()], "a released hold is not a sale"
    async with client(w["manager"]) as c:            # another register does not see REG-A holds
        await _open(c, w, "REG-M")
        h3 = (await c.post("/api/v1/pos/sales/hold", json={"lines": [_line(w["soap"], 1, 100)]})).json()
    async with client(w["cashier"]) as c:
        assert h3["id"] not in [h["id"] for h in (await c.get("/api/v1/pos/sales/held")).json()]
        assert (await c.post("/api/v1/pos/sales", json={"held_sale_id": h3["id"], "lines": []})).status_code == 409


async def _paid_stk(c, amount):
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationMpesaTransaction
    from app.services.mpesa_daraja_service import handle_callback
    r = await c.post("/api/v1/pos/mpesa/stk", json={"phone": "0700000001", "amount": str(amount)})
    assert r.status_code == 201, r.text[:300]
    tx_id = r.json()["id"]
    from app.core.tenant_context import company_context
    with company_context(world_A[0]):
        async with AsyncSessionLocal() as db:
            tx = await db.get(IntegrationMpesaTransaction, uuid.UUID(tx_id))
            await handle_callback(db, {"Body": {"stkCallback": {"CheckoutRequestID": tx.checkout_request_id, "ResultCode": 0,
                                                                 "ResultDesc": "ok", "CallbackMetadata": {"Item": [
                                                                     {"Name": "Amount", "Value": int(amount)},
                                                                     {"Name": "MpesaReceiptNumber", "Value": f"POVU{uuid.uuid4().hex[:6].upper()}"}]}}}})
            await db.commit()
    assert (await c.get(f"/api/v1/pos/mpesa/{tx_id}")).json()["status"] == "SUCCESS"
    return tx_id


world_A: list = []


@DB
@pytest.mark.asyncio
async def test_split_tender_sixty_forty_and_change_on_cash_only(world):
    w = world
    world_A[:] = [w["A"]]
    async with client(w["cashier"]) as c:
        await _open(c, w)
        lines = [_line(w["floor"], 2, 500, tax_rate=0)]                     # 1,000.00
        pending = (await c.post("/api/v1/pos/mpesa/stk", json={"phone": "0700000002", "amount": "400"})).json()["id"]
        r = await c.post("/api/v1/pos/sales", json={"lines": lines, "payments": [
            {"method": "CASH", "amount": "600"}, {"method": "MPESA", "amount": "400", "mpesa_transaction_id": pending}]})
        assert r.status_code == 422, "an unconfirmed STK push is no tender"
        tx = await _paid_stk(c, 400)
        r = await c.post("/api/v1/pos/sales", json={"lines": lines, "payments": [
            {"method": "CASH", "amount": "600"}, {"method": "MPESA", "amount": "400", "mpesa_transaction_id": tx}]})
        assert r.status_code == 201, r.text[:300]
        sale = r.json()
        assert sale["payment_method"] == "SPLIT" and D(sale["sale_total"]) == D("1000.00") and D(sale["change_given"]) == D("0.00")
        assert sum(Decimal(p["amount"]) for p in sale["payments"]) == Decimal("1000.00")
        assert {(p["method"], D(p["amount"])) for p in sale["payments"]} == {("CASH", D("600")), ("MPESA", D("400"))}
        r = await c.post("/api/v1/pos/sales", json={"lines": lines, "payments": [
            {"method": "CASH", "amount": "600"}, {"method": "MPESA", "amount": "400", "mpesa_transaction_id": tx}]})
        assert r.status_code == 409, "an M-Pesa payment pays one sale only"
        r = await c.post("/api/v1/pos/sales", json={"lines": lines, "payments": [{"method": "CARD", "amount": "1100", "reference": "SLIP-1"}]})
        assert r.status_code == 422, "no change on a card"
        r = await c.post("/api/v1/pos/sales", json={"lines": lines, "payments": [
            {"method": "CASH", "amount": "700"}, {"method": "CARD", "amount": "400", "reference": "SLIP-2"}]})
        assert r.status_code == 201 and D(r.json()["change_given"]) == D("100.00")
        r = await c.post("/api/v1/pos/sales", json={"lines": lines, "payments": [{"method": "CASH", "amount": "999.99"}]})
        assert r.status_code == 422
    from app.core.tenant_context import company_context        # M56 gate finding 5: a pay-link M-Pesa payment is no POS tender
    from app.db.session import AsyncSessionLocal
    from app.models.integrations import IntegrationMpesaTransaction
    async with client(w["cashier"]) as c:
        other = await _paid_stk(c, 1000)
    with company_context(w["A"]):
        async with AsyncSessionLocal() as db:
            (await db.get(IntegrationMpesaTransaction, uuid.UUID(other))).related_entity_type = "payment_link"
            await db.commit()
    async with client(w["cashier"]) as c:
        r = await c.post("/api/v1/pos/sales", json={"lines": lines, "payments": [
            {"method": "MPESA", "amount": "1000", "mpesa_transaction_id": other}]})
        assert r.status_code == 422 and "not taken at a POS register" in r.text


@DB
@pytest.mark.asyncio
async def test_discount_above_threshold_needs_override(world):
    w = world
    async with client(w["cashier"]) as c:
        await _open(c, w)
        r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 1, 100, discount_pct=15)], "amount_paid": "100"})
        assert r.status_code == 403 and "pos.discount_override" in r.text
        r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 1, 100, discount_amount=20)], "amount_paid": "100"})
        assert r.status_code == 403, "a fixed discount counts too"
        r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 2, 100, discount_amount=10)], "amount_paid": "300"})
        assert r.status_code == 201 and D(r.json()["discount_total"]) == D("10.00") and D(r.json()["sale_total"]) == D("220.40")
    async with client(w["manager"]) as c:
        await _open(c, w, "REG-M")
        r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 1, 100, discount_pct=15)], "amount_paid": "100"})
        assert r.status_code == 201 and D(r.json()["sale_total"]) == D("98.60")
        r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 1, 100, discount_amount=101)], "amount_paid": "1"})
        assert r.status_code == 422
    async with client(w["cashier"]) as c:                       # M56 gate finding 4: price and VAT are the server's
        r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 1, 1)], "amount_paid": "116"})
        assert r.status_code == 403, "a price under the list price is a discount and needs the override"
        r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 1, 100, tax_rate=0)], "amount_paid": "116"})
        assert r.status_code == 201 and D(r.json()["tax_total"]) == D("16.00") and D(r.json()["sale_total"]) == D("116.00")


@DB
@pytest.mark.asyncio
async def test_barcode_and_gs1_scan(world):
    w = world
    async with client(w["cashier"]) as c:
        r = await c.get("/api/v1/pos/scan", params={"code": w["soap_barcode"]})
        assert r.status_code == 200 and r.json()["product_id"] == str(w["soap"]) and D(r.json()["unit_price"]) == D("100")
        r = await c.get("/api/v1/pos/scan", params={"code": f"(01){w['gtin']}(10)LOT-2612(17)281201"})
        assert r.status_code == 200, r.text[:300]
        assert r.json()["product_id"] == str(w["floor"]) and r.json()["lot_number"] == "LOT-2612" and r.json()["expiry"] == "2028-12-01"
        assert (await c.get("/api/v1/pos/scan", params={"code": f"01{w['gtin']}10LOT-9"})).json()["product_id"] == str(w["floor"])
        r = await c.get("/api/v1/pos/scan", params={"code": "0000000000000"})
        assert r.status_code == 404 and "No product matches this barcode" in r.text


@DB
@pytest.mark.asyncio
async def test_close_session_counts_cash_tenders_less_change_and_refunds(world):
    w = world
    async with client(w["cashier2"]) as c:
        sess = await _open(c, w)
        r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], 5, 100)], "amount_paid": "1000"})
        assert r.status_code == 201 and D(r.json()["change_given"]) == D("420.00")
        r = await c.post(f"/api/v1/pos/sessions/{sess['id']}/close", json={"closing_cash": "0"})
        assert r.status_code == 200
        exp = D(r.json()["expected_cash"]).quantize(Decimal("0.01"))
        assert exp >= Decimal("680.00"), "float 100 + the 580 sale stays in the drawer, change not taken twice (finding 2)"
    rows = await _sql("""
        SELECT coalesce(sum(p.amount) FILTER (WHERE s.sale_type = 'SALE'), 0) - coalesce(sum(p.amount) FILTER (WHERE s.sale_type = 'RETURN'), 0)
        FROM pos_payments p JOIN pos_sales s ON s.id = p.sale_id
        WHERE s.session_id = :i AND p.method = 'CASH' AND s.status = 'COMPLETED'""", i=sess["id"])
    change = await _sql("SELECT coalesce(sum(change_given), 0) FROM pos_sales WHERE session_id = :i AND status = 'COMPLETED' "
                        "AND sale_type = 'SALE'", i=sess["id"])
    assert exp == Decimal("100") + rows[0][0] - change[0][0]


@DB
@pytest.mark.asyncio
async def test_company_isolation_on_pos_tables(world):
    w = world
    async with client(w["cashier"]) as c:
        r = await c.get("/api/v1/pos/sales")
        assert r.status_code == 200, r.text[:300]
        sale = r.json()[0]
    async with client(w["coast"]) as c:              # company B, every POS right
        assert (await c.get(f"/api/v1/pos/sales/{sale['id']}")).status_code == 404
        assert sale["id"] not in [s["id"] for s in (await c.get("/api/v1/pos/sales")).json()]
        await _open(c, w, "REG-A")                    # same register name in B sees none of A's holds
        assert (await c.get("/api/v1/pos/sales/held")).json() == []
        assert (await c.post(f"/api/v1/pos/sales/{sale['id']}/return", json={})).status_code == 404
    for t in ("pos_sales", "pos_sale_lines", "pos_sessions", "pos_payments"):
        forced = await _sql("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = :t", t=t)
        assert forced[0][0], f"{t} has forced row level security"
    assert (await _sql("SELECT count(*) FROM pos_payments WHERE company_id IS NULL"))[0][0] == 0
