"""M56.S02.T002 POS cash-up, X/Z reports, receipt and eTIMS on a disposable DB (ECO_DB=1), app as a NON-superuser role.

Behaviours re-specified clean-room from opensourcepos Cashups (no code copied). Synthetic POVU data only; eTIMS runs on the
simulation connector, the receipt through the real pdf-render sidecar (node), e-mail through a fake SMTP. Covers: a tampered client
total is recomputed, X/Z totals equal the tenders per method, a variance over the limit needs a second approver, the receipt PDF
carries the eTIMS QR and the KES breakdown in EN/SW/TR, the e-mailed receipt attaches the PDF, company isolation of the new tables.
"""
import asyncio
import json
import os
import socket
import subprocess
import tempfile
import time
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m56cu_app", "m56cuapp"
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
        manager_p = cashier_p + [await perm("pos.void"), await perm("pos.discount_override"), await perm("pos.cashup_approve")]
        r_cash = Role(name=f"m56-cu-cashier-{s}", description="synthetic", permissions=cashier_p)
        r_mgr = Role(name=f"m56-cu-manager-{s}", description="synthetic", permissions=manager_p)
        users = {}
        for key, role, comp in (("cashier", r_cash, A), ("cashier2", r_cash, A), ("manager", r_mgr, A), ("coast", r_mgr, B)):
            u = User(email=f"m56cu-{key}-{s}@example.com", username=f"m56cu{key}{s}", full_name=f"POVU {key}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[role])
            db.add(u)
            users[key] = (u, comp)
        wh = Warehouse(code=f"WH-POS-{s}", name="POVU shop floor", warehouse_type=WarehouseType.FINISHED_GOODS, is_active=True)
        gtin = _gtin("0616" + str(uuid.uuid4().int)[:9])
        soap = Product(sku=f"POVU-DISH-500-{s}", name="POVU Safi dish soap 500 ml", category=ProductCategory.HOUSEHOLD,
                       barcode=f"61640{uuid.uuid4().int % 10 ** 8:08d}", selling_price=Decimal("100"))
        floor = Product(sku=f"POVU-FLOOR-1L-{s}", name="POVU Usafi floor cleaner 1 l", category=ProductCategory.HOUSEHOLD,
                        selling_price=Decimal("500"))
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


SIDECAR = Path(__file__).resolve().parents[2] / "services" / "pdf-render"
TOKEN = "m56-cashup-" + uuid.uuid4().hex


@pytest.fixture(scope="module")
def sidecar():
    if not RUN:
        pytest.skip("ECO_DB not set")
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    proc = subprocess.Popen(["node", "server.mjs"], cwd=SIDECAR, env={**os.environ, "INTERNAL_SERVICE_TOKEN": TOKEN, "PORT": str(port),
                                                                         "HOST": "127.0.0.1"}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for _ in range(100):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    proc.terminate()
    proc.wait(10)


@pytest.fixture(autouse=True)
async def _env(monkeypatch, request):
    from app.core import provider_http
    from app.core.config import settings
    monkeypatch.setattr(settings, "ETIMS_PROVIDER", "simulation")
    if "sidecar" in request.fixturenames:
        url = request.getfixturevalue("sidecar")
        monkeypatch.setattr(settings, "INTERNAL_SERVICE_MODE", "local")
        monkeypatch.setattr(settings, "INTERNAL_SERVICE_HOSTS", url.split("//")[1])
        monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", TOKEN)
        monkeypatch.setattr(settings, "PDF_RENDER_URL", url)
    provider_http.set_test_transport(None)
    yield
    from app.db.session import engine
    await engine.dispose()


def client(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m56cu.test",
                             headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


def _extract(pdf: bytes) -> dict:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(pdf)
    try:
        out = subprocess.run(["node", "test/extract.mjs", f.name], cwd=SIDECAR, capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert out.returncode == 0, out.stderr[-500:]
        return json.loads(out.stdout)
    finally:
        os.unlink(f.name)


def _line(product, qty, price, **kw):
    return {"product_id": str(product), "qty": str(qty), "unit_price": str(price), **{k: str(v) for k, v in kw.items()}}


async def _session(c, w, register, float_="1000"):
    r = await c.post("/api/v1/pos/sessions", json={"register_id": register, "opening_float": float_, "warehouse_id": str(w["wh"])})
    assert r.status_code == 201, r.text[:300]
    return r.json()


async def _sale(c, w, payments, qty=3, **disc):
    r = await c.post("/api/v1/pos/sales", json={"lines": [_line(w["soap"], qty, 100, **disc)], "payments": payments})
    assert r.status_code == 201, r.text[:300]
    return r.json()


@DB
@pytest.mark.asyncio
async def test_z_report_equals_tender_sums_and_tampered_totals_are_recomputed(world):
    w = world
    async with client(w["manager"]) as c:
        s = await _session(c, w, "REG-Z")
        a = await _sale(c, w, [{"method": "CASH", "amount": "400"}])                                     # 348.00, change 52
        b = await _sale(c, w, [{"method": "CASH", "amount": "200"}, {"method": "CARD", "amount": "148", "reference": "SLIP-1"}])
        r = await c.post(f"/api/v1/pos/sales/{b['id']}/return", json={"lines": [{"line_id": b["lines"][0]["id"], "qty": "1"}],
                                                                       "refund_method": "CASH"})
        assert r.status_code == 201, r.text[:300]
        refund = D(r.json()["sale_total"])
        for kind, amount in (("DROP", "300"), ("PAYOUT", "25")):
            assert (await c.post(f"/api/v1/pos/sessions/{s['id']}/cash-movements",
                                 json={"kind": kind, "amount": amount, "reason": "POVU safe"})).status_code == 201
        x = await c.post(f"/api/v1/pos/sessions/{s['id']}/x-report")
        assert x.status_code == 201, x.text[:300]
        cash_net = D("400") - D("52") + D("200") - refund
        assert D(x.json()["totals"]["tenders"]["CASH"]["net"]) == cash_net
        expected_cash = D("1000") + cash_net - D("325")
        assert D(x.json()["totals"]["tenders"]["CASH"]["expected"]) == expected_cash
        # the client lies about the totals: ignored, the server recomputes from the tenders
        r = await c.post(f"/api/v1/pos/sessions/{s['id']}/close", json={
            "closing_cash": str(expected_cash), "counted_card": "148", "expected_cash": "1", "total_sales": "999999",
            "totals": {"tenders": {"CASH": {"expected": "1"}}}})
        assert r.status_code == 200, r.text[:300]
        assert D(r.json()["expected_cash"]) == expected_cash and D(r.json()["cash_difference"]) == 0
        reps = (await c.get(f"/api/v1/pos/sessions/{s['id']}/reports")).json()
    z = next(r for r in reps if r["kind"] == "Z")
    assert z["status"] == "PENDING_APPROVAL" and D(z["variance"]) == 0 and [r["kind"] for r in reps] == ["X", "Z"]   # own drop/paid-out: a second person checks (M56 gate finding 3)
    db_sum = dict(await _sql("""SELECT p.method, sum(CASE WHEN s.sale_type = 'RETURN' THEN -p.amount ELSE p.amount END)
                                FROM pos_payments p JOIN pos_sales s ON s.id = p.sale_id
                                WHERE s.session_id = :s AND s.status = 'COMPLETED' GROUP BY p.method""", s=s["id"]))
    assert D(z["totals"]["tenders"]["CARD"]["net"]) == D(db_sum["CARD"]) == D("148")
    assert D(z["totals"]["tenders"]["CASH"]["net"]) == D(db_sum["CASH"]) - D("52"), "cash net = cash tenders - change - refunds"
    assert z["totals"]["sales_count"] == 2 and z["totals"]["returns_count"] == 1
    assert D(z["totals"]["drops"]) == D("300") and D(z["totals"]["payouts"]) == D("25")
    assert D(z["totals"]["gross_sales"]) == D(a["sale_total"]) + D(b["sale_total"])


@DB
@pytest.mark.asyncio
async def test_variance_over_the_limit_needs_a_second_approver(world):
    w = world
    async with client(w["cashier"]) as c:
        s = await _session(c, w, "REG-V", "500")
        await _sale(c, w, [{"method": "CASH", "amount": "348"}])
        assert (await c.post(f"/api/v1/pos/sessions/{s['id']}/x-report")).status_code == 403, "X shows expected cash: not for a blind count"
        r = await c.post(f"/api/v1/pos/sessions/{s['id']}/close", json={"closing_cash": str(D("848") - D("350"))})
        assert r.status_code == 200 and D(r.json()["cash_difference"]) == D("-350")
        z = (await c.get(f"/api/v1/pos/sessions/{s['id']}/reports")).json()
        assert [r["kind"] for r in z] == ["Z"] and z[0]["status"] == "PENDING_APPROVAL" and D(z[0]["variance"]) == D("350")
        assert (await c.post(f"/api/v1/pos/reports/{z[0]['id']}/approve")).status_code == 403
    async with client(w["manager"]) as c:
        assert z[0]["id"] in [r["id"] for r in (await c.get("/api/v1/pos/reports/pending")).json()]
        r = await c.post(f"/api/v1/pos/reports/{z[0]['id']}/approve")
        assert r.status_code == 200 and r.json()["status"] == "APPROVED" and r.json()["approved_by"] == str(w["manager"])
        assert (await c.post(f"/api/v1/pos/reports/{z[0]['id']}/approve")).status_code == 409
        own = await _session(c, w, "REG-M2", "0")                        # the approver's own short cash-up
        await _sale(c, w, [{"method": "CASH", "amount": "348"}])
        await c.post(f"/api/v1/pos/sessions/{own['id']}/close", json={"closing_cash": "0"})
        mine = (await c.get(f"/api/v1/pos/sessions/{own['id']}/reports")).json()[-1]
        assert mine["status"] == "PENDING_APPROVAL"
        assert (await c.post(f"/api/v1/pos/reports/{mine['id']}/approve")).status_code == 409, "a second person approves"
    async with client(w["cashier"]) as c:                               # within the limit: final at once
        s = await _session(c, w, "REG-V", "0")
        await _sale(c, w, [{"method": "CASH", "amount": "348"}])
        await c.post(f"/api/v1/pos/sessions/{s['id']}/close", json={"closing_cash": "300"})
        assert (await c.get(f"/api/v1/pos/sessions/{s['id']}/reports")).json()[0]["status"] == "FINAL"
        s = await _session(c, w, "REG-V", "0")                          # M56 gate finding 3: a self-recorded paid-out
        await _sale(c, w, [{"method": "CASH", "amount": "348"}])
        r = await c.post(f"/api/v1/pos/sessions/{s['id']}/cash-movements", json={"kind": "PAYOUT", "amount": "300", "reason": "supplier"})
        assert r.status_code == 201, r.text[:300]
        await c.post(f"/api/v1/pos/sessions/{s['id']}/close", json={"closing_cash": "48"})   # counted = expected, variance 0
        assert (await c.get(f"/api/v1/pos/sessions/{s['id']}/reports")).json()[0]["status"] == "PENDING_APPROVAL"


@DB
@pytest.mark.asyncio
async def test_receipt_pdf_has_the_etims_qr_and_kes_breakdown_in_en_sw_tr(world, sidecar):
    w = world
    async with client(w["manager"]) as c:
        s = await _session(c, w, "REG-R", "0")
        sale = await _sale(c, w, [{"method": "CASH", "amount": "100"}, {"method": "CARD", "amount": "230.60", "reference": "SLIP-9"}],
                           qty=3, discount_pct=5)                                          # 300 - 15 = 285 + 45.60 VAT = 330.60
        assert D(sale["sale_total"]) == D("330.60")
        r = await c.post(f"/api/v1/pos/sales/{sale['id']}/receipt?locale=en")
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content[:5] == b"%PDF-", r.text[:300]
        qr, no = (await _sql("SELECT etims_qr, etims_receipt_no FROM pos_sales WHERE id = :i", i=sale["id"]))[0]
        assert qr and qr.startswith(f"https://etims-sim.povu-demo.example.com/verify?inv={sale['sale_no']}&") and no, "the eTIMS submission stored its QR and receipt number"
        x = _extract(r.content)
        page = " ".join(x["texts"])
        for want in ("KES 330.60", "Discount 5%", "-15.00", "VAT 16% on KES 285.00: KES 45.60", "CASH KES 100.00",
                     "CARD KES 230.60 (SLIP-9)", f"eTIMS {no}", sale["sale_no"]):
            assert want in page, (want, page[:800])
        assert page.count("330.60") == 1 and "300.00" in page, "the line shows its gross; only the total carries VAT, so it adds up"
        assert x["qr"] == qr, "the QR carries the eTIMS receipt data"
        again = await c.post(f"/api/v1/pos/sales/{sale['id']}/receipt?locale=sw")
        assert (await _sql("SELECT etims_qr FROM pos_sales WHERE id = :i", i=sale["id"]))[0][0] == qr, "submitted to eTIMS once"
        page = " ".join(_extract(again.content)["texts"])
        assert "Risiti" in page and "Punguzo 5%" in page and "VAT 16% juu ya KES 285.00: KES 45.60" in page and "Chenji" not in page
        page = " ".join(_extract((await c.post(f"/api/v1/pos/sales/{sale['id']}/receipt?locale=tr")).content)["texts"])
        assert "Fiş" in page and "İndirim 5%" in page and "KDV 16% matrah KES 285.00: KES 45.60" in page and "KES 330.60" in page
        await c.post(f"/api/v1/pos/sessions/{s['id']}/close", json={"closing_cash": "100"})


@DB
@pytest.mark.asyncio
async def test_receipt_by_email_attaches_the_pdf(world, sidecar, monkeypatch):
    import smtplib

    from app.core.config import settings
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def ehlo(self): pass
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, msg): sent.append(msg)

    w = world
    async with client(w["manager"]) as c:
        s = await _session(c, w, "REG-E", "0")
        sale = await _sale(c, w, [{"method": "CASH", "amount": "348"}])
        monkeypatch.setattr(settings, "SMTP_HOST", "")
        assert (await c.post(f"/api/v1/pos/sales/{sale['id']}/receipt/email", json={"to": "mteja@povu-demo.example.com"})).status_code == 503
        monkeypatch.setattr(settings, "SMTP_HOST", "smtp.povu-demo.test")
        monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
        assert (await c.post(f"/api/v1/pos/sales/{sale['id']}/receipt/email", json={"to": "not-an-address"})).status_code == 422
        r = await c.post(f"/api/v1/pos/sales/{sale['id']}/receipt/email", json={"to": "mteja@povu-demo.example.com", "locale": "sw"})
        assert r.status_code == 202, r.text[:300]
        await c.post(f"/api/v1/pos/sessions/{s['id']}/close", json={"closing_cash": "348"})
    assert len(sent) == 1 and sent[0]["To"] == "mteja@povu-demo.example.com"
    att = [p for p in sent[0].walk() if p.get_filename() == f"{sale['sale_no']}.pdf"]
    assert att and att[0].get_payload(decode=True)[:5] == b"%PDF-"


@DB
@pytest.mark.asyncio
async def test_company_isolation_on_cashup_tables(world):
    w = world
    async with client(w["manager"]) as c:
        s = await _session(c, w, "REG-I", "0")
        await c.post(f"/api/v1/pos/sessions/{s['id']}/cash-movements", json={"kind": "DROP", "amount": "10"})
        await c.post(f"/api/v1/pos/sessions/{s['id']}/close", json={"closing_cash": "999"})
        rep = (await c.get(f"/api/v1/pos/sessions/{s['id']}/reports")).json()[0]
        assert rep["status"] == "PENDING_APPROVAL"
    async with client(w["coast"]) as c:                                 # company B, every POS right
        assert (await c.get(f"/api/v1/pos/sessions/{s['id']}/reports")).status_code == 404
        assert rep["id"] not in [r["id"] for r in (await c.get("/api/v1/pos/reports/pending")).json()]
        assert (await c.post(f"/api/v1/pos/reports/{rep['id']}/approve")).status_code == 404
        assert (await c.post(f"/api/v1/pos/sessions/{s['id']}/cash-movements", json={"kind": "DROP", "amount": "1"})).status_code == 404
    for t in ("pos_cash_movements", "pos_session_reports"):
        forced = await _sql("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = :t", t=t)
        assert forced[0][0], f"{t} has forced row level security"
        assert (await _sql(f"SELECT count(*) FROM {t} WHERE company_id IS NULL"))[0][0] == 0
