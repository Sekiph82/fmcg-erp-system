"""M60.G4 accountant package through the real API on a disposable PostgreSQL (ECO_DB=1), app as a NON-superuser role (RLS on).

Seeds synthetic POVU finance data, builds the package as Excel and as a CSV zip, checks what is in and what is left out (drafts,
other periods, other company), the balances and journal lines, the rights, the scheduled job (e-mail attachment + SFTP drop,
failure recorded, creator without the right refused) and tenancy."""
import asyncio
import io
import json
import os
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m60g4a_app", "m60g4aapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

import httpx  # noqa: E402

from tests.test_m60_g4_channels import MemRemote  # noqa: E402  (after the DATABASE_URL switch)

G = "/api/v1/accountant-export"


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
        P = {c: await perm(c) for c in ("finance.export", "finance.approve", "sales.view")}
        roles = {"fin": Role(name=f"m60a-fin-{s}", description="synthetic", permissions=[P["finance.export"], P["finance.approve"]]),
                 "exp": Role(name=f"m60a-exp-{s}", description="synthetic", permissions=[P["finance.export"]]),
                 "clerk": Role(name=f"m60a-clerk-{s}", description="synthetic", permissions=[P["sales.view"]]),
                 "finb": Role(name=f"m60a-finb-{s}", description="synthetic", permissions=[P["finance.export"], P["finance.approve"]])}
        users = {}
        for key, role, comp in (("fin", "fin", A), ("exp", "exp", A), ("clerk", "clerk", A), ("finb", "finb", B)):
            u = User(email=f"m60a-{key}-{s}@example.com", username=f"m60a{key}{s}", full_name=f"POVU {key.title()}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[roles[role]])
            db.add(u)
            users[key] = (u, comp)
        await db.flush()
        for u, comp in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=comp.id, is_default=True))
        from app.models.two_factor import TwoFAMethod, User2FASettings
        for key in ("fin", "exp", "finb"):        # finance roles must be enrolled for 2FA before the API answers (synthetic test seed)
            db.add(User2FASettings(user_id=users[key][0].id, is_enabled=True, method=TwoFAMethod.TOTP, secret_key="JBSWY3DPEHPK3PXP"))
        await db.flush()
        await db.execute(text("UPDATE user_role SET company_id = :b WHERE user_id = :u"), {"b": B.id, "u": users["finb"][0].id})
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


def client(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m60a.test", headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


def _S():
    from app.db.session import engine
    return async_sessionmaker(engine, expire_on_commit=False)()


async def _seed(w):
    """Company A finance data for November 2026 (+ one December invoice and one draft that must stay out)."""
    from app.core.tenant_context import company_context
    from app.models.finance import (AccountType, ChartOfAccount, JournalEntry, JournalLine, JournalStatus, PurchaseInvoice,
                                    PurchaseInvoiceStatus, PurchasePayment)
    from app.models.master import Supplier
    from app.models.sales import Customer, Invoice, InvoiceStatus, Payment, SalesOrder
    s = w["s"]
    async with _S() as db:
        with company_context(w["A"]):
            cust, sup = Customer(code=f"AC-{s}", name="Duka Moja", tax_id="P000111222A"), Supplier(code=f"AS-{s}", name="Pack Supplies", tax_id="P000333444B")
            db.add_all([cust, sup])
            await db.flush()
            so = SalesOrder(order_no=f"ASO-{s}", customer_id=cust.id, order_date=date(2026, 11, 2), requested_delivery_date=date(2026, 11, 5))
            db.add(so)
            await db.flush()

            def inv(no, d, status, total, paid):
                return Invoice(invoice_no=f"{no}-{s}", so_id=so.id, customer_id=cust.id, invoice_date=d, due_date=d + timedelta(days=30), status=status,
                               currency="KES", subtotal=Decimal(total) / Decimal("1.16"), tax_amount=Decimal(total) - Decimal(total) / Decimal("1.16"),
                               total_amount=Decimal(total), paid_amount=Decimal(paid))
            i1, i2, i3, i4 = (inv("INV-N1", date(2026, 11, 3), InvoiceStatus.PARTIALLY_PAID, "1160", "500"), inv("INV-N2", date(2026, 11, 20), InvoiceStatus.ISSUED, "2320", "0"),
                              inv("INV-DRAFT", date(2026, 11, 21), InvoiceStatus.DRAFT, "999", "0"), inv("INV-DEC", date(2026, 12, 2), InvoiceStatus.ISSUED, "100", "0"))
            db.add_all([i1, i2, i3, i4])
            await db.flush()
            db.add_all([Payment(invoice_id=i1.id, payment_date=date(2026, 11, 10), amount=Decimal("500"), method="MPESA", reference="QK123"),
                        Payment(invoice_id=i1.id, payment_date=date(2026, 12, 5), amount=Decimal("100"), method="CASH")])
            p1 = PurchaseInvoice(invoice_no=f"PINV-1-{s}", supplier_id=sup.id, invoice_date=date(2026, 11, 8), due_date=date(2026, 12, 8),
                                 status=PurchaseInvoiceStatus.PARTIALLY_PAID, currency="KES", subtotal=Decimal("862.0690"), tax_amount=Decimal("137.9310"),
                                 total_amount=Decimal("1000"), paid_amount=Decimal("400"))
            db.add(p1)
            await db.flush()
            db.add(PurchasePayment(invoice_id=p1.id, payment_date=date(2026, 11, 25), amount=Decimal("400"), method="BANK"))
            a1, a2 = ChartOfAccount(code=f"1{s[:3]}", name="Cash at bank", account_type=AccountType.ASSET), ChartOfAccount(code=f"4{s[:3]}", name="Sales", account_type=AccountType.REVENUE)
            db.add_all([a1, a2])
            await db.flush()
            je = JournalEntry(entry_no=f"JE-{s}-1", entry_date=date(2026, 11, 10), description="Receipt INV-N1", source_module="sales", status=JournalStatus.POSTED, is_posted=True)
            jd = JournalEntry(entry_no=f"JE-{s}-2", entry_date=date(2026, 11, 11), description="Draft entry", status=JournalStatus.DRAFT, is_posted=False)
            db.add_all([je, jd])
            await db.flush()
            db.add_all([JournalLine(entry_id=je.id, account_id=a1.id, debit=Decimal("500"), credit=Decimal("0"), currency="KES"),
                        JournalLine(entry_id=je.id, account_id=a2.id, debit=Decimal("0"), credit=Decimal("500"), currency="KES"),
                        JournalLine(entry_id=jd.id, account_id=a1.id, debit=Decimal("7"), credit=Decimal("0"), currency="KES")])
            await db.commit()


@DB
@pytest.mark.asyncio
async def test_package_content_filters_balances_and_rights(world):
    from app.services import m60_sync_channels as ch
    await _seed(world)
    s = world["s"]
    q = "date_from=2026-11-01&date_to=2026-11-30"
    async with client(world["exp"]) as c:
        ds = await c.get(f"{G}/datasets")
        assert ds.status_code == 200 and "gl_journal" in ds.json()["datasets"]
        zr = await c.get(f"{G}/download?{q}&format=zip")
        assert zr.status_code == 200 and zr.headers["content-type"] == "application/zip"
        z = zipfile.ZipFile(io.BytesIO(zr.content))
        assert set(z.namelist()) == {f"{d}.csv" for d in ds.json()["datasets"]} | {"manifest.json"}
        man = json.loads(z.read("manifest.json"))
        assert man["period_from"] == "2026-11-01" and man["datasets"]["invoices"]["rows"] == 2
        inv = ch.parse_file("invoices.csv", z.read("invoices.csv"))[1]
        assert sorted(r["invoice_no"] for r in inv) == [f"INV-N1-{s}", f"INV-N2-{s}"]            # draft and December excluded
        n1 = next(r for r in inv if r["invoice_no"] == f"INV-N1-{s}")
        assert n1["customer_code"] == f"AC-{s}" and n1["customer_tax_id"] == "P000111222A" and n1["balance"] == "660"
        rec = ch.parse_file("receipts.csv", z.read("receipts.csv"))[1]
        assert [r["reference"] for r in rec] == ["QK123"]                                          # the December payment is outside
        cb = ch.parse_file("customer_balances.csv", z.read("customer_balances.csv"))[1]
        mine = next(r for r in cb if r["customer_code"] == f"AC-{s}")
        assert (mine["invoiced"], mine["paid"], mine["balance"], mine["as_of"]) == ("3480", "500", "2980", "2026-11-30")
        pu = ch.parse_file("purchases.csv", z.read("purchases.csv"))[1]
        sb = next(r for r in ch.parse_file("supplier_balances.csv", z.read("supplier_balances.csv"))[1] if r["supplier_code"] == f"AS-{s}")
        assert pu[0]["supplier_tax_id"] == "P000333444B" and sb["balance"] == "600"
        gl = ch.parse_file("gl_journal.csv", z.read("gl_journal.csv"))[1]
        assert sorted((r["entry_no"], r["debit"], r["credit"]) for r in gl) == [(f"JE-{s}-1", "0", "500"), (f"JE-{s}-1", "500", "0")]   # the draft entry stays out
        sp = ch.parse_file("supplier_payments.csv", z.read("supplier_payments.csv"))[1]
        assert sp[0]["amount"] == "400"
        # Excel: Summary + one sheet per dataset, same rows
        xr = await c.get(f"{G}/download?{q}&format=xlsx&datasets=invoices,receipts")
        assert xr.status_code == 200
        summ = ch.read_xlsx(xr.content)
        assert summ[0] == ["dataset", "rows", "totals"] and summ[1][1] == "2026-11-01 to 2026-11-30" and summ[2][:2] == ["invoices", "2"]
        assert [r[0] for r in ch.read_xlsx(xr.content, 1)[1:]] == [f"INV-N1-{s}", f"INV-N2-{s}"]
        assert (await c.get(f"{G}/download?{q}&datasets=nope")).status_code == 422
        assert (await c.get(f"{G}/download?date_from=2026-11-30&date_to=2026-11-01")).status_code == 422
        assert (await c.get(f"{G}/download?date_from=2024-01-01&date_to=2026-11-01")).status_code == 422
        assert (await c.post(f"{G}/jobs", json={"name": "x"})).status_code == 403                  # export right is not enough to set up a job
    async with client(world["clerk"]) as c:
        assert (await c.get(f"{G}/download?{q}")).status_code == 403
        assert (await c.get(f"{G}/datasets")).status_code == 403
    async with client(world["finb"]) as c:                                                         # the other company's package is empty
        r = await c.get(f"{G}/download?{q}&format=zip")
        z = zipfile.ZipFile(io.BytesIO(r.content))
        assert json.loads(z.read("manifest.json"))["datasets"]["invoices"]["rows"] == 0
        assert all(v["rows"] == (1 if k == "vat_summary" else 0) for k, v in json.loads(z.read("manifest.json"))["datasets"].items())   # the VAT return is always one (zero) row
        assert json.loads(z.read("manifest.json"))["datasets"]["vat_summary"]["totals"]["net_vat_payable"] == "0"


@DB
@pytest.mark.asyncio
async def test_scheduled_job_delivers_by_sftp_and_email_records_failures_and_checks_the_creator(world, monkeypatch):
    from app.models.m60_accountant import AccountantExportJob
    from app.services import m60_accountant_package as pk
    from app.services import m60_sync_channels as ch
    from app.core.tenant_context import company_context
    s = world["s"]
    MemRemote.FILES, MemRemote.DIRS = {}, set()
    monkeypatch.setattr(ch, "REMOTE_FACTORY", MemRemote)
    sent = []
    import app.services.email_sender as es
    monkeypatch.setattr(es, "send_email", lambda to, subject, body, headers=None, html=None, attachments=None: sent.append((to, subject, attachments)) or "ok")
    cfg = {"host": "sftp.povu-demo.test", "username": "acc", "remote_dir": "/accountant", "host_key_sha256": "SHA256:abc"}
    async with client(world["fin"]) as c:
        # the SFTP channel is set up through the data-sync admin API (crm.edit_all): use a superuser-free path -> insert directly
        pass
    async with _S() as db:
        from app.models.m60_channels import SyncChannel
        with company_context(world["A"]):
            chn = SyncChannel(name=f"acct-sftp {s}", kind="SFTP", config=ch.clean_config("SFTP", cfg), secret=ch.secret_json("SFTP", {"password": "pw"}),
                              created_by="t")
            db.add(chn)
            await db.commit()
            cid = str(chn.id)
    async with client(world["fin"]) as c:
        bad = await c.post(f"{G}/jobs", json={"name": f"bad {s}", "delivery": {"emails": ["not-an-email"]}})
        assert bad.status_code == 422
        assert (await c.post(f"{G}/jobs", json={"name": f"bad2 {s}", "datasets": ["nope"]})).status_code == 422
        assert (await c.post(f"{G}/jobs", json={"name": f"bad3 {s}", "delivery": {"channel_id": str(uuid.uuid4())}})).status_code == 404
        r = await c.post(f"{G}/jobs", json={"name": f"monthly {s}", "file_format": "xlsx", "period": "previous_month", "frequency": "monthly",
                                            "delivery": {"emails": ["accountant@povu-demo.test"], "channel_id": cid}})
        assert r.status_code == 201, r.text
        job = r.json()
        assert job["next_run_at"].startswith(("2026-", "2027-")) and job["last_status"] is None
        assert (await c.post(f"{G}/jobs", json={"name": f"monthly {s}"})).status_code == 409
        # run now for November 2026 by pinning the period through today's date: run the service directly with a fixed 'today'
    async with _S() as db:
        with company_context(world["A"]):
            j = await db.get(AccountantExportJob, uuid.UUID(job["id"]))
            res = await pk.run_job(db, j, today=date(2026, 12, 3))
            await db.commit()
            assert res["status"] == "DONE" and res["period"] == "2026-11-01..2026-11-30" and res["summary"]["invoices"]["rows"] == 2
            assert j.last_files[0].startswith("sftp:/accountant/povu_accountant_2026-11-01_2026-11-30.xlsx") and j.last_files[1] == "email:accountant@povu-demo.test"
    assert "/accountant/povu_accountant_2026-11-01_2026-11-30.xlsx" in MemRemote.FILES and "/accountant/povu_accountant_2026-11-01_2026-11-30.xlsx.part" not in MemRemote.FILES
    to, subject, atts = sent[0]
    assert to == "accountant@povu-demo.test" and atts[0][0].endswith(".xlsx") and atts[0][1][:2] == b"PK" and "2026-11-01" in subject
    # a delivery outage is recorded, never raised
    monkeypatch.setattr(MemRemote, "write", lambda self, p, d: (_ for _ in ()).throw(OSError("connection reset")))
    async with client(world["fin"]) as c:
        r = await c.post(f"{G}/jobs/{job['id']}/run")
        assert r.status_code == 200 and r.json()["status"] == "FAILED" and "connection reset" in r.json()["detail"]
        assert (await c.post(f"{G}/jobs/{job['id']}/run?deliver=false")).json()["status"] == "DONE"
    monkeypatch.undo()
    # the schedule: due job runs once (next run moves), a creator who lost the right is refused
    MemRemote.FILES, MemRemote.DIRS = {}, set()
    monkeypatch.setattr(ch, "REMOTE_FACTORY", MemRemote)
    monkeypatch.setattr(es, "send_email", lambda *a, **k: "ok")
    async with _S() as db:
        with company_context(world["A"]):
            j = await db.get(AccountantExportJob, uuid.UUID(job["id"]))
            j.next_run_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            await db.commit()
            assert await pk.tick(db) == 1
            await db.refresh(j)
            assert j.last_status == "DONE" and j.next_run_at > datetime.now(timezone.utc)
            assert await pk.tick(db) == 0
            j.next_run_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            j.created_by = world["uname"]["clerk"]
            await db.commit()
            assert await pk.tick(db) == 1
            await db.refresh(j)
            assert j.last_status == "FAILED" and "may no longer export" in j.last_detail
    # a second company does not see the job
    async with client(world["finb"]) as c:
        assert (await c.get(f"{G}/jobs")).json() == []
        assert (await c.post(f"{G}/jobs/{job['id']}/run")).status_code == 404
    async with client(world["fin"]) as c:
        assert (await c.patch(f"{G}/jobs/{job['id']}", json={"frequency": "manual"})).json()["next_run_at"] is None
        assert (await c.delete(f"{G}/jobs/{job['id']}")).status_code == 204


@DB
@pytest.mark.asyncio
async def test_kenya_package_columns_come_from_real_erp_data_and_reconcile(world):
    """The six standard Kenya datasets over real rows: eTIMS CU number, KRA PINs, FX, withholding, cost centre/branch, M-Pesa/bank
    references; journal debits = credits, trial balance closes, the VAT summary is the sum of the invoices."""
    from decimal import Decimal as D

    from app.core.tenant_context import company_context
    from app.models.company import Branch
    from app.models.dimensions import CostCenter
    from app.models.finance import (AccountType, ChartOfAccount, ExchangeRate, JournalEntry, JournalLine, JournalStatus, PurchaseInvoice,
                                    PurchaseInvoiceStatus, PurchasePayment)
    from app.models.master import Product, Supplier
    from app.models.procurement import PurchaseOrder
    from app.models.sales import Customer, Invoice, InvoiceLine, InvoiceStatus, Payment, SalesOrder
    from app.models.tax_regulatory import ETimsStatus, ETimsSubmission, WithholdingTaxRecord
    from app.services import m60_sync_channels as ch
    s = world["s"]
    k = f"K{s}"
    async with _S() as db:
        with company_context(world["A"]):
            br = Branch(company_id=world["A"], name="POVU Nairobi", branch_code=f"NB{s[:4]}")
            cc = CostCenter(cost_center_code=f"CC-{k}", cost_center_name="Distribution")
            cust, sup = Customer(code=f"KC-{s}", name="Duka Kenya", tax_id="P051111111K", currency="KES"), Supplier(code=f"KS-{s}", name="Pack Kenya", tax_id="P052222222L")
            std, zero, ex = (Product(sku=f"POVU-ALC-1L-{s}-{n}", name=f"POVU AllClean {n}", category="HOUSEHOLD", selling_price=D("100"), etims_tax_type=tt)
                             for n, tt in (("B", "B"), ("C", "C"), ("A", "A")))
            db.add_all([br, cc, cust, sup, std, zero, ex])
            if not (await db.execute(select(ExchangeRate.id).where(ExchangeRate.currency == "USD", ExchangeRate.rate_date == date(2026, 11, 1)))).first():
                db.add(ExchangeRate(currency="USD", rate_date=date(2026, 11, 1), rate_to_kes=D("129.500000")))
            await db.flush()
            usd = (await db.execute(select(ExchangeRate.rate_to_kes).where(ExchangeRate.currency == "USD", ExchangeRate.rate_date <= date(2026, 11, 12))
                                    .order_by(ExchangeRate.rate_date.desc()).limit(1))).scalar_one()
            so = SalesOrder(order_no=f"KSO-{s}", customer_id=cust.id, order_date=date(2026, 11, 2), requested_delivery_date=date(2026, 11, 5), branch_id=br.id)
            db.add(so)
            await db.flush()

            def inv(no, d, net, vat, prod, cur="KES", paid="0", status=InvoiceStatus.ISSUED):
                i = Invoice(invoice_no=f"{no}-{s}", so_id=so.id, customer_id=cust.id, invoice_date=d, due_date=d + timedelta(days=30), status=status, currency=cur,
                            subtotal=D(net), tax_amount=D(vat), total_amount=D(net) + D(vat), paid_amount=D(paid))
                i.lines = [InvoiceLine(product_id=prod.id, quantity=D("1"), unit_price=D(net), tax_rate=D(vat) / D(net) if D(net) else D("0"), line_total=D(net))]
                return i
            i_std, i_zero, i_ex, i_usd = (inv("KINV-STD", date(2026, 11, 4), "1000", "160", std, paid="1160", status=InvoiceStatus.PAID), inv("KINV-ZERO", date(2026, 11, 5), "500", "0", zero),
                                          inv("KINV-EX", date(2026, 11, 6), "300", "0", ex), inv("KINV-USD", date(2026, 11, 12), "100", "16", std, cur="USD"))
            db.add_all([i_std, i_zero, i_ex, i_usd])
            await db.flush()
            db.add_all([ETimsSubmission(invoice_id=i_std.id, status=ETimsStatus.ACCEPTED, control_unit_invoice_no=f"KRACU{s}0001"),
                        Payment(invoice_id=i_std.id, payment_date=date(2026, 11, 7), amount=D("1160"), method="mpesa", reference=f"QKM{s}"),
                        PurchaseOrder(po_no=f"KPO-{s}", supplier_id=sup.id, order_date=date(2026, 11, 1), expected_delivery_date=date(2026, 11, 9), currency="KES")])
            await db.flush()
            po = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.po_no == f"KPO-{s}"))).scalar_one()
            p1 = PurchaseInvoice(invoice_no=f"KPINV-1-{s}", supplier_id=sup.id, po_id=po.id, invoice_date=date(2026, 11, 8), due_date=date(2026, 12, 8),
                                 status=PurchaseInvoiceStatus.PARTIALLY_PAID, currency="KES", subtotal=D("2000"), tax_amount=D("320"), total_amount=D("2320"), paid_amount=D("1000"))
            db.add(p1)
            await db.flush()
            db.add_all([PurchasePayment(invoice_id=p1.id, payment_date=date(2026, 11, 15), amount=D("1000"), method="bank", reference=f"BNK{s}"),
                        WithholdingTaxRecord(direction="DEDUCTED", entity_type="SUPPLIER", entity_id=sup.id, invoice_id=p1.id, payment_date=date(2026, 11, 15),
                                             gross_amount=D("1000"), wht_rate=D("5"), wht_amount=D("50"), net_amount=D("950"), period_ym="2026-11")])
            a1, a2 = ChartOfAccount(code=f"{k}1", name="Bank KES", account_type=AccountType.ASSET), ChartOfAccount(code=f"{k}2", name="Sales KES", account_type=AccountType.REVENUE)
            db.add_all([a1, a2])
            await db.flush()
            e_old = JournalEntry(entry_no=f"KJE-{s}-0", entry_date=date(2026, 10, 15), description="Opening sale", status=JournalStatus.POSTED, is_posted=True)
            e_new = JournalEntry(entry_no=f"KJE-{s}-1", entry_date=date(2026, 11, 7), description="Receipt", source_module="sales", source_event="PAYMENT", source_ref=f"KINV-STD-{s}",
                                 status=JournalStatus.POSTED, is_posted=True, branch_id=br.id, cost_center_id=cc.id, posted_by_id=world["fin"])
            db.add_all([e_old, e_new])
            await db.flush()
            db.add_all([JournalLine(entry_id=e_old.id, account_id=a1.id, debit=D("300"), credit=D("0")), JournalLine(entry_id=e_old.id, account_id=a2.id, debit=D("0"), credit=D("300")),
                        JournalLine(entry_id=e_new.id, account_id=a1.id, debit=D("1160"), credit=D("0"), description="MPESA receipt"),
                        JournalLine(entry_id=e_new.id, account_id=a2.id, debit=D("0"), credit=D("1160"), currency="USD")])
            await db.commit()
    q = "date_from=2026-11-01&date_to=2026-11-30&format=zip&datasets=general_ledger_journal,sales_invoices,purchase_invoices,receipts_payments,vat_summary,trial_balance"
    async with client(world["exp"]) as c:
        r = await c.get(f"{G}/download?{q}")
        assert r.status_code == 200, r.text
        z = zipfile.ZipFile(io.BytesIO(r.content))
        man = json.loads(z.read("manifest.json"))

        def rows(name):
            return ch.parse_file(f"{name}.csv", z.read(f"{name}.csv"))[1]
        for ds, cols in {"general_ledger_journal": 16, "sales_invoices": 16, "purchase_invoices": 16, "receipts_payments": 11, "vat_summary": 7, "trial_balance": 8}.items():
            assert z.read(f"{ds}.csv").decode("utf-8-sig").splitlines()[0].count(",") == cols - 1, ds          # header row = the agreed columns
        gl = rows("general_ledger_journal")
        mine = [r for r in gl if r["journal_no"] == f"KJE-{s}-1"]
        assert len(mine) == 2 and {r["cost_centre"] for r in mine} == {f"CC-{k}"} and {r["branch"] for r in mine} == {f"NB{s[:4]}"}
        assert {r["posted_by"] for r in mine} == {world["uname"]["fin"]} and {r["document_type"] for r in mine} == {"PAYMENT"} and {r["document_no"] for r in mine} == {f"KINV-STD-{s}"}
        usd_line = next(r for r in mine if r["currency"] == "USD")
        assert D(usd_line["fx_rate"]) == usd and D(usd_line["amount_fcy"]) == (D("1160") / usd).quantize(D("0.01")) and D(usd_line["credit_kes"]) == D("1160")
        assert sum(D(r["debit_kes"]) for r in gl) == sum(D(r["credit_kes"]) for r in gl)                       # the journal balances
        sales = {r["invoice_no"]: r for r in rows("sales_invoices")}
        sd = sales[f"KINV-STD-{s}"]
        assert (sd["etims_cu_invoice_no"], sd["customer_kra_pin"], D(sd["vat_rate"]), sd["payment_status"], sd["sales_order_no"], sd["branch"]) == (
            f"KRACU{s}0001", "P051111111K", D("16"), "PAID", f"KSO-{s}", f"NB{s[:4]}")
        su = sales[f"KINV-USD-{s}"]
        assert D(su["fx_rate"]) == usd and D(su["net_kes"]) == (D("100") * usd).quantize(D("0.01")) and D(su["vat_kes"]) == (D("16") * usd).quantize(D("0.01"))
        pu = next(r for r in rows("purchase_invoices") if r["supplier_invoice_no"] == f"KPINV-1-{s}")
        assert (pu["supplier_kra_pin"], pu["purchase_order_no"], D(pu["withholding_tax_kes"]), pu["payment_status"], D(pu["total_kes"])) == (
            "P052222222L", f"KPO-{s}", D("50"), "PARTIAL", D("2320"))
        rp = {r["direction"]: r for r in rows("receipts_payments") if r["allocated_invoice_nos"] in (f"KINV-STD-{s}", f"KPINV-1-{s}")}
        assert rp["RECEIPT"]["method"] == "MPESA" and rp["RECEIPT"]["mpesa_receipt_no"] == f"QKM{s}" and rp["RECEIPT"]["bank_reference"] == ""
        assert rp["PAYMENT"]["method"] == "BANK" and rp["PAYMENT"]["bank_reference"] == f"BNK{s}" and rp["PAYMENT"]["party_code"] == f"KS-{s}"
        # the VAT summary is the sum of the invoices; zero-rated and exempt are the net values of the VAT-free invoices
        vat = rows("vat_summary")[0]
        sl, pl = rows("sales_invoices"), rows("purchase_invoices")
        assert vat["period"] == "2026-11"
        assert D(vat["output_vat_standard"]) == sum(D(r["vat_kes"]) for r in sl) == D(man["datasets"]["sales_invoices"]["totals"]["vat_kes"])
        assert D(vat["input_vat"]) == sum(D(r["vat_kes"]) for r in pl)
        assert D(vat["net_vat_payable"]) == D(vat["output_vat_standard"]) - D(vat["input_vat"])
        assert D(vat["output_vat_zero_rated"]) >= D("500") and D(vat["output_vat_exempt"]) >= D("300") and vat["withholding_vat_credits"] == ""
        # trial balance: opening from before the period, closing = opening + period, debits = credits
        tb = rows("trial_balance")
        t1 = next(r for r in tb if r["account_code"] == f"{k}1")
        assert (D(t1["opening_debit"]), D(t1["opening_credit"]), D(t1["period_debit"]), D(t1["period_credit"]), D(t1["closing_debit"]), D(t1["closing_credit"])) == (
            D("300"), D("0"), D("1160"), D("0"), D("1460"), D("0"))
        t2 = next(r for r in tb if r["account_code"] == f"{k}2")
        assert (D(t2["opening_credit"]), D(t2["period_credit"]), D(t2["closing_credit"]), D(t2["closing_debit"])) == (D("300"), D("1160"), D("1460"), D("0"))
        for col_d, col_c in (("opening_debit", "opening_credit"), ("period_debit", "period_credit"), ("closing_debit", "closing_credit")):
            assert sum(D(r[col_d]) for r in tb) == sum(D(r[col_c]) for r in tb), col_d
