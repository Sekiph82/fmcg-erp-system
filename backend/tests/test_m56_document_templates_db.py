"""M56.S01.T001 document templates + the real pdf-render sidecar (services/pdf-render, node) on a disposable DB (ECO_DB=1).

The app runs as a NON-superuser role (row level security applies). Two companies: A (default, holds the records) and B. Synthetic
POVU data only. Covers: rendering an invoice / delivery note / POS receipt through internal_client(), the eTIMS QR taken from the
invoice's eTIMS submission, a DRAFT never used, approval only by a second person, company B cannot list or render A's templates and
records, the record's own right (sales.view) is required, a template the renderer refuses is 422, no token -> no call.
"""
import asyncio
import json
import os
import socket
import subprocess
import tempfile
import time
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m56dt_app", "m56app"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import
SIDECAR = Path(__file__).resolve().parents[2] / "services" / "pdf-render"
TOKEN = "svc-token-povu-" + uuid.uuid4().hex[:8]
QR = "https://etims.povu-demo.test/verify?inv=POVU-INV-1"
MARK = "POVU LAYOUT MARK " + uuid.uuid4().hex[:8].upper()


def _extract(pdf: bytes) -> dict:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(pdf)
    try:
        out = subprocess.run(["node", "test/extract.mjs", f.name], cwd=SIDECAR, capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert out.returncode == 0, out.stderr[-500:]
        return json.loads(out.stdout)
    finally:
        os.unlink(f.name)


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
    from app.models.company import Company, UserCompanyAccess
    from app.models.master import Product, Warehouse, WarehouseType
    from app.models.pos import POSSale, POSSaleLine, POSSession
    from app.models.role import Permission, Role
    from app.models.sales import Customer, Invoice, InvoiceLine, SalesOrder, Shipment, ShipmentLine
    from app.models.tax_regulatory import ETimsSubmission
    from app.models.user import User
    from app.db.base import Base
    T.install_orm_defaults(Base.metadata)   # rows below go to the default company A, as in the app
    s = uuid.uuid4().hex[:6]
    w = {}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        A.tax_pin = A.tax_pin or "P000000001A"
        B = Company(name=f"POVU Coast {s}", short_code=f"PC{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)
        perms = {}
        for code in ("document_templates.view", "document_templates.manage", "document_templates.approve", "sales.view"):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            perms[code] = p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        role_all = Role(name=f"m56-doc-admin-{s}", description="synthetic", permissions=list(perms.values()))
        role_view = Role(name=f"m56-doc-view-{s}", description="synthetic", permissions=[perms["document_templates.view"]])
        users = {}
        for key, role, comp in (("drafter", role_all, A), ("approver", role_all, A), ("viewer", role_view, A), ("coast", role_all, B)):
            u = User(email=f"m56-{key}-{s}@example.com", username=f"m56{key}{s}", full_name=f"POVU {key}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[role])
            db.add(u)
            users[key] = (u, comp)
        await db.flush()
        for u, comp in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=comp.id, is_default=True))
        cust = (await db.execute(select(Customer).limit(1))).scalar_one()
        cust.tax_id = cust.tax_id or "P051234567Z"
        prod = (await db.execute(select(Product).limit(1))).scalar_one()
        wh = Warehouse(code=f"WH-M56-{s}", name="POVU Nairobi depot", warehouse_type=WarehouseType.FINISHED_GOODS, is_active=True)
        db.add(wh)
        so = SalesOrder(order_no=f"SO-M56-{s}", customer_id=cust.id, order_date=date(2026, 12, 5), requested_delivery_date=date(2026, 12, 6),
                        currency="KES")
        db.add_all([so])
        await db.flush()
        sh = Shipment(shipment_no=f"SH-M56-{s}", so_id=so.id, warehouse_id=wh.id, scheduled_date=date(2026, 12, 6))
        db.add(sh)
        await db.flush()
        db.add(ShipmentLine(shipment_id=sh.id, product_id=prod.id, quantity=Decimal("12"), unit="PCS"))
        inv = Invoice(invoice_no=f"POVU-INV-{s}", so_id=so.id, shipment_id=sh.id, customer_id=cust.id, invoice_date=date(2026, 12, 6),
                      due_date=date(2027, 1, 5), currency="KES", subtotal=Decimal("1440"), tax_amount=Decimal("230.40"),
                      total_amount=Decimal("1670.40"))
        db.add(inv)
        await db.flush()
        db.add(InvoiceLine(invoice_id=inv.id, product_id=prod.id, description="POVU Safi dish soap 500 ml", quantity=Decimal("12"),
                           unit_price=Decimal("120"), tax_rate=Decimal("16"), line_total=Decimal("1440")))
        db.add(ETimsSubmission(invoice_id=inv.id, invoice_qr_data=QR))
        ses = POSSession(session_no=f"SES-M56-{s}", opened_at=datetime.now(timezone.utc))
        db.add(ses)
        await db.flush()
        sale = POSSale(sale_no=f"POS-M56-{s}", session_id=ses.id, subtotal=Decimal("482.76"), tax_total=Decimal("77.24"),
                       sale_total=Decimal("560"), amount_paid=Decimal("600"), change_given=Decimal("40"))
        db.add(sale)
        await db.flush()
        db.add(POSSaleLine(sale_id=sale.id, line_no=1, product_id=prod.id, qty=Decimal("2"), unit_price=Decimal("241.38"),
                           line_total=Decimal("560")))
        await db.flush()
        await db.execute(text("UPDATE user_role SET company_id = :b WHERE user_id = :u"), {"b": B.id, "u": users["coast"][0].id})   # role held in B
        await db.commit()
        w.update(A=A.id, B=B.id, invoice=inv.id, shipment=sh.id, sale=sale.id, invoice_no=inv.invoice_no,
                 **{k: u.id for k, (u, _) in users.items()})
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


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
async def _env(monkeypatch, sidecar):
    from app.core import provider_http
    from app.core.config import settings
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_MODE", "local")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_HOSTS", sidecar.split("//")[1])
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "PDF_RENDER_URL", sidecar)
    provider_http.set_test_transport(None)
    yield
    from app.db.session import engine
    await engine.dispose()


def client(user_id, company=None):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m56.test",
                             headers={"Origin": "http://localhost:3000", **({"X-Company-Id": str(company)} if company else {})},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


def _draft(mark: str = MARK) -> dict:
    from app.services.document_render_service import builtin
    t = builtin("SALES_INVOICE")
    t["schemas"][0].append({"name": "layout_mark", "type": "text", "content": mark, "readOnly": True,
                            "position": {"x": 15, "y": 85}, "width": 120, "height": 6, "fontSize": 8})
    return t


@DB
@pytest.mark.asyncio
async def test_render_invoice_delivery_note_and_receipt_through_the_sidecar(world):
    async with client(world["drafter"]) as c:
        r = await c.get(f"/api/v1/document-templates/render/SALES_INVOICE/{world['invoice']}")
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content[:5] == b"%PDF-", r.text[:300]
        x = _extract(r.content)
        page = " ".join(x["texts"])
        assert world["invoice_no"] in page and "POVU Safi dish soap 500 ml" in page and "KES 1,670.40" in page and "P051234567Z" in page
        assert x["qr"] == QR, "the QR carries the eTIMS submission's data"
        for loc, word in (("sw", "Ankara ya kodi"), ("tr", "Vergi faturası")):
            r = await c.get(f"/api/v1/document-templates/render/SALES_INVOICE/{world['invoice']}?locale={loc}")
            assert word in " ".join(_extract(r.content)["texts"])
        r = await c.get(f"/api/v1/document-templates/render/DELIVERY_NOTE/{world['shipment']}?locale=tr")
        assert r.status_code == 200 and "İrsaliye" in " ".join(_extract(r.content)["texts"])
        r = await c.get(f"/api/v1/document-templates/render/POS_RECEIPT/{world['sale']}?locale=sw")
        t = " ".join(_extract(r.content)["texts"])
        assert r.status_code == 200 and "Risiti" in t and "Chenji KES 40.00" in t
        assert (await c.get(f"/api/v1/document-templates/render/SALES_INVOICE/{uuid.uuid4()}")).status_code == 404
        assert (await c.get(f"/api/v1/document-templates/render/STOCK_CARD/{world['invoice']}")).status_code == 422
        assert (await c.get(f"/api/v1/document-templates/render/PAYSLIP/{world['invoice']}")).status_code == 403   # no payroll_ke.view


@DB
@pytest.mark.asyncio
async def test_record_right_is_required(world):
    async with client(world["viewer"]) as c:          # templates.view only, no sales.view
        assert (await c.get(f"/api/v1/document-templates/render/SALES_INVOICE/{world['invoice']}")).status_code == 403
        assert (await c.post("/api/v1/document-templates", json={"doc_type": "SALES_INVOICE", "name": "x",
                                                                  "template_json": _draft()})).status_code == 403


@DB
@pytest.mark.asyncio
async def test_draft_is_never_used_and_approval_needs_a_second_person(world):
    url = f"/api/v1/document-templates/render/SALES_INVOICE/{world['invoice']}"
    async with client(world["drafter"]) as c:
        r = await c.post("/api/v1/document-templates", json={"doc_type": "SALES_INVOICE", "locale": "en", "name": "POVU invoice v1",
                                                              "template_json": _draft()})
        assert r.status_code == 201 and r.json()["status"] == "DRAFT", r.text[:300]
        tid = r.json()["id"]
        assert MARK not in " ".join(_extract((await c.get(url)).content)["texts"]), "a DRAFT is not used"
        r = await c.post(f"/api/v1/document-templates/{tid}/approve")
        assert r.status_code == 409 and "someone other" in r.text
        bad = _draft()
        bad["schemas"][0].append({"name": "sig", "type": "signature", "position": {"x": 0, "y": 0}, "width": 5, "height": 5})
        assert (await c.post("/api/v1/document-templates", json={"doc_type": "SALES_INVOICE", "name": "bad",
                                                                  "template_json": bad})).status_code == 422
    async with client(world["approver"]) as c:
        r = await c.post(f"/api/v1/document-templates/{tid}/approve")
        assert r.status_code == 200 and r.json()["status"] == "APPROVED" and r.json()["approved_by_id"] == str(world["approver"])
        assert MARK in " ".join(_extract((await c.get(url)).content)["texts"]), "the approved template is used"
        assert (await c.post(f"/api/v1/document-templates/{tid}/approve")).status_code == 409
        listed = (await c.get("/api/v1/document-templates")).json()
        assert [t["status"] for t in listed if t["id"] == tid] == ["APPROVED"]
    sup = create_async_engine(SUPER_URL)
    async with sup.connect() as c:
        assert str((await c.execute(text("SELECT company_id FROM document_templates WHERE id = :i"), {"i": tid})).scalar()) == str(world["A"])
    await sup.dispose()


@DB
@pytest.mark.asyncio
async def test_company_b_cannot_read_or_render_a(world):
    async with client(world["coast"]) as c:          # all rights, company B
        r = await c.get("/api/v1/document-templates")
        assert r.status_code == 200, r.text[:300]
        assert not any(t["name"] == "POVU invoice v1" for t in r.json())
        for dt, rid in (("SALES_INVOICE", world["invoice"]), ("DELIVERY_NOTE", world["shipment"]), ("POS_RECEIPT", world["sale"])):
            assert (await c.get(f"/api/v1/document-templates/render/{dt}/{rid}")).status_code == 404
        r = await c.post("/api/v1/document-templates", json={"doc_type": "SALES_INVOICE", "name": "coast", "template_json": _draft("B")})
        assert r.status_code == 201
        assert (await c.post(f"/api/v1/document-templates/{r.json()['id']}/approve")).status_code == 409   # own draft
    async with client(world["approver"]) as c:       # an A approver cannot see or approve B's draft
        assert (await c.post(f"/api/v1/document-templates/{r.json()['id']}/approve")).status_code == 404


@DB
@pytest.mark.asyncio
async def test_no_token_no_call(world, sidecar, monkeypatch):
    assert httpx.post(f"{sidecar}/render", json={"template": {}, "inputs": [{}]}).status_code == 401
    from app.core.config import settings
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", "")
    async with client(world["drafter"]) as c:
        assert (await c.get(f"/api/v1/document-templates/render/SALES_INVOICE/{world['invoice']}")).status_code == 503


def _gtin(body13: str) -> str:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body13)))
    return body13 + str((10 - total % 10) % 10)


async def _setup_t002():
    """M56.S01.T002: one quotation, PO, GRN, payslip and GS1-tracked lot in company A, a user holding the record rights."""
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.db import tenancy as T
    from app.db.base import Base
    from app.models.company import Company, UserCompanyAccess
    from app.models.gs1 import ProductGS1Config
    from app.models.hr import Employee
    from app.models.inventory import Lot
    from app.models.master import Product, ProductCategory, Supplier, Warehouse
    from app.models.payroll_ke import KePayrollLine, PayrollRun, Payslip
    from app.models.procurement import GoodsReceipt, GRNLine, POLine, PurchaseOrder
    from app.models.quotation import Quotation, QuotationLine
    from app.models.role import Permission, Role
    from app.models.sales import Customer
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6]
    eng = create_async_engine(SUPER_URL)
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        codes = ("document_templates.view", "sales.view", "procurement.view", "payroll_ke.view", "inventory.view")
        perms = []
        for code in codes:
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            perms.append(p or Permission(code=code, name=code, module=code.split(".")[0], action="view"))
        u = User(email=f"m56-clerk-{s}@example.com", username=f"m56clerk{s}", full_name="POVU clerk", hashed_password=hash_password(uuid.uuid4().hex),
                 is_active=True, roles=[Role(name=f"m56-doc-clerk-{s}", description="synthetic", permissions=perms)])
        db.add(u)
        prod = Product(sku=f"POVU-DISH-500-{s}", name="POVU Safi dish soap 500 ml", category=ProductCategory.HOUSEHOLD)
        sup = Supplier(code=f"SUP-M56-{s}", name="POVU Packaging Supplies")
        db.add_all([prod, sup])
        await db.flush()
        db.add(UserCompanyAccess(user_id=u.id, company_id=A.id, is_default=True))
        gtin = _gtin("0616" + str(uuid.uuid4().int)[:9])
        db.add(ProductGS1Config(product_id=prod.id, gtin=gtin))
        wh = (await db.execute(select(Warehouse).limit(1))).scalar_one()
        cust = (await db.execute(select(Customer).limit(1))).scalar_one()
        q = Quotation(quote_no=f"QT-M56-{s}", customer_id=cust.id, quote_date=date(2026, 12, 5), valid_until=date(2027, 1, 4),
                      total_amount=Decimal("1368"), tax_amount=Decimal("218.88"), grand_total=Decimal("1586.88"))
        po = PurchaseOrder(po_no=f"PO-M56-{s}", supplier_id=sup.id, order_date=date(2026, 12, 5), expected_delivery_date=date(2026, 12, 12),
                           currency="KES")
        db.add_all([q, po])
        await db.flush()
        db.add(QuotationLine(quote_id=q.id, line_no=1, product_id=prod.id, qty=Decimal("12"), unit_price=Decimal("120"),
                             discount_pct=Decimal("5"), line_total=Decimal("1368")))
        db.add(POLine(po_id=po.id, line_no=1, product_id=prod.id, ordered_quantity=Decimal("1000"), unit="PCS", unit_price=Decimal("12"),
                      tax_rate=Decimal("16")))
        grn = GoodsReceipt(grn_no=f"GRN-M56-{s}", po_id=po.id, received_date=date(2026, 12, 12), warehouse_id=wh.id, received_by_id=u.id)
        db.add(grn)
        await db.flush()
        db.add(GRNLine(grn_id=grn.id, product_id=prod.id, received_quantity=Decimal("1000"), accepted_quantity=Decimal("990"),
                       rejected_quantity=Decimal("10"), unit="PCS", lot_number=f"LOT-{s}", expiry_date=date(2028, 12, 1)))
        lot = Lot(lot_number=f"LOT-{s}", product_id=prod.id, manufacture_date=date(2026, 12, 1), expiry_date=date(2028, 12, 1))
        emp = Employee(employee_code=f"EMP-M56-{s}", full_name="Amina Wanjiru", department="Operations", role="Operator",
                       hire_date=date(2025, 1, 6))
        run = PayrollRun(run_no=f"PR-M56-{s}", period_month=uuid.uuid4().int % 12 + 1, period_year=2090 + uuid.uuid4().int % 9,
                         period_start=date(2026, 11, 1), period_end=date(2026, 11, 30))
        db.add_all([lot, emp, run])
        await db.flush()
        line = KePayrollLine(run_id=run.id, employee_id=emp.id, basic_salary=Decimal("50000"), gross_salary=Decimal("50000"),
                             taxable_income=Decimal("47000"), paye_amount=Decimal("6000"), total_deductions=Decimal("9000"),
                             net_salary=Decimal("41000"))
        db.add(line)
        await db.flush()
        slip = Payslip(payroll_line_id=line.id, employee_id=emp.id, run_id=run.id, issue_date=date(2026, 11, 30))
        db.add(slip)
        await db.commit()
        out = dict(clerk=u.id, quote=q.id, quote_no=q.quote_no, po=po.id, po_no=po.po_no, grn=grn.id, grn_no=grn.grn_no, slip=slip.id,
                   lot=lot.id, lot_no=lot.lot_number, gtin=gtin)
    await eng.dispose()
    return out


@DB
@pytest.mark.asyncio
async def test_t002_quote_po_grn_payslip_and_gs1_lot_label(world):
    w = await _setup_t002()
    async with client(w["clerk"]) as c:
        def ok(r):
            assert r.status_code == 200 and r.content[:5] == b"%PDF-", r.text[:300]
            return " ".join(_extract(r.content)["texts"])
        t = ok(await c.get(f"/api/v1/document-templates/render/QUOTE/{w['quote']}"))
        assert w["quote_no"] in t and "KES 1,586.88" in t and "Valid until 2027-01-04" in t
        t = ok(await c.get(f"/api/v1/document-templates/render/PO/{w['po']}?locale=tr"))
        assert "Satın alma siparişi" in t and w["po_no"] in t and "KES 13,920.00" in t and "POVU Packaging Supplies" in t
        t = ok(await c.get(f"/api/v1/document-templates/render/GRN/{w['grn']}"))
        assert w["grn_no"] in t and w["po_no"] in t and "990" in t and "POVU clerk" in t
        t = ok(await c.get(f"/api/v1/document-templates/render/PAYSLIP/{w['slip']}?locale=sw"))
        assert "Hati ya mshahara" in t and "Amina Wanjiru" in t and "Mshahara halisi KES 41,000.00" in t and "50,000.00" in t
        r = await c.get(f"/api/v1/document-templates/render/LOT_LABEL/{w['lot']}")
        t = ok(r)
        assert w["lot_no"] in t and "POVU Safi dish soap 500 ml" in t and "2028-12-01" in t
        assert w["gtin"] not in t, "the GTIN is printed only inside the GS1 DataMatrix (rendered, not text)"
    async with client(world["viewer"]) as c:      # templates.view only: no record right
        for dt, rid in (("QUOTE", w["quote"]), ("PO", w["po"]), ("GRN", w["grn"]), ("PAYSLIP", w["slip"]), ("LOT_LABEL", w["lot"])):
            assert (await c.get(f"/api/v1/document-templates/render/{dt}/{rid}")).status_code == 403, dt
    async with client(world["drafter"]) as c:     # designer endpoints: built-in + sample preview, saved version preview
        r = await c.get("/api/v1/document-templates/builtin/LOT_LABEL?locale=tr")
        assert r.status_code == 200 and r.json()["sample_inputs"]["gs1"].startswith("(01)")
        tpl = r.json()["template_json"]
        r = await c.post("/api/v1/document-templates/preview", json={"doc_type": "PAYSLIP", "locale": "tr",
                                                                       "template_json": (await c.get("/api/v1/document-templates/builtin/PAYSLIP")).json()["template_json"]})
        assert "Maaş bordrosu" in ok(r)
        r = await c.post("/api/v1/document-templates", json={"doc_type": "LOT_LABEL", "name": "POVU lot label", "template_json": tpl})
        assert r.status_code == 201
        assert (await c.get(f"/api/v1/document-templates/{r.json()['id']}")).json()["template_json"]["basePdf"]["width"] == 100
        assert ok(await c.get(f"/api/v1/document-templates/{r.json()['id']}/preview"))
