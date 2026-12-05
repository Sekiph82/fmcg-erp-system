"""M56.S03.T001 receipt / supplier-invoice OCR on a disposable DB (ECO_DB=1), app as a NON-superuser role.

Synthetic POVU supplier invoices are rendered with pdfme (real pdf-render sidecar, node), rasterised to PNG (pdfjs, dev helper)
and read by the real RapidOCR engine. Covers: 5 lines, totals, VAT 16 %, KRA PIN, eTIMS CU and M-Pesa code extracted in
EN/SW/TR as a DRAFT and nothing posted; oversized bytes and pixels refused; a blank picture gives "no text"; values the LLM
invents are dropped (only quotes of the OCR text kept); review; own-scope and cross-company isolation; no file written.
"""
import asyncio
import io
import json
import os
import random
import socket
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
ROLE, ROLE_PW = "m56ocr_app", "m56ocrapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

O = "/api/v1/receipt-ocr"
SIDECAR = Path(__file__).resolve().parents[2] / "services" / "pdf-render"
TOKEN = "m56-ocr-" + uuid.uuid4().hex
ROWS = [["1", "POVU 500 ml PET bottle", "1,000", "12.00", "12,000.00"], ["2", "POVU 1 l HDPE bottle", "500", "18.50", "9,250.00"],
        ["3", "Trigger spray cap 28 mm", "1,000", "6.40", "6,400.00"], ["4", "Shrink sleeve label POVU Safi", "2,000", "2.10", "4,200.00"],
        ["5", "Corrugated carton 12 x 500 ml", "100", "45.00", "4,500.00"]]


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
    from app.models.role import Permission, Role
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6]
    w = {"s": s}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        B = Company(name=f"POVU Coast {s}", short_code=f"PO{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)
        async def perm(code):
            return (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none() \
                or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        buyer = await perm("procurement.create")                       # opens /receipt-ocr; own scans only
        r_fin = Role(name=f"m56-ocr-fin-{s}", description="synthetic", permissions=[await perm("finance.view"), buyer])
        r_none = Role(name=f"m56-ocr-staff-{s}", description="synthetic", permissions=[buyer])
        users = {}
        for key, role, comp in (("clerk", r_none, A), ("clerk2", r_none, A), ("fin", r_fin, A), ("coast", r_fin, B)):
            u = User(email=f"m56ocr-{key}-{s}@example.com", username=f"m56ocr{key}{s}", full_name=f"POVU {key}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[role])
            db.add(u)
            users[key] = (u, comp)
        await db.flush()
        for u, comp in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=comp.id, is_default=True))
        from app.models.two_factor import TwoFAMethod, User2FASettings
        for key in ("fin", "coast"):                                   # finance rights require an enrolled authenticator app
            db.add(User2FASettings(user_id=users[key][0].id, is_enabled=True, method=TwoFAMethod.TOTP, secret_key="JBSWY3DPEHPK3PXP"))
        await db.flush()
        await db.execute(text("UPDATE user_role SET company_id = :b WHERE user_id = :u"), {"b": B.id, "u": users["coast"][0].id})
        await db.commit()
        w.update(A=A.id, B=B.id, **{k: u.id for k, (u, _) in users.items()})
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
async def _env(monkeypatch, tmp_path):
    from app.core.config import settings
    from app.services import ai_provider
    monkeypatch.setattr(settings, "DOCUMENT_STORAGE_PATH", str(tmp_path))
    monkeypatch.setattr(settings, "OCR_ENGINE", "rapidocr")
    monkeypatch.setattr(ai_provider, "get_ai_provider", lambda: ai_provider.MockProvider())   # no LLM unless a test sets one
    yield
    assert not any(tmp_path.iterdir()), "the picture is never written to disk"
    from app.db.session import engine
    await engine.dispose()


def client(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m56ocr.test", timeout=120,
                             headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


def invoice_png(url: str, locale: str, totals: bool = True) -> bytes:
    """A synthetic POVU supplier invoice rendered with pdfme and rasterised (no real supplier)."""
    from app.services import document_render_service as d
    L = d.LABELS[locale]
    tpl = d.builtin("SALES_INVOICE")
    d._localize_builtin(tpl, "SALES_INVOICE", L)
    inp = {"company_name": "POVU Packaging Supplies Ltd", "company_address": f"Baba Dogo Road, Nairobi\n{L['kra_pin']} P051234567Q",
           "title": L["SALES_INVOICE"], "invoice_number": "SINV-POVU-0042", "invoice_date": "2026-12-03", "customer_label": L["bill_to"],
           "customer": "POVU Demo Ltd\nIndustrial Area, Nairobi", "due_label": L["due"], "due_date": "2027-01-02", "kra_pin": "",
           "lines": json.dumps(ROWS),
           "totals": f"{L['subtotal']} KES 36,350.00\n{L['vat']} 16% KES 5,816.00\n{L['total']} KES 42,166.00" if totals else " ",
           "etims_qr": "https://etims-sim.povu-demo.example.com/verify?inv=SINV-POVU-0042",
           "footer": "M-Pesa SLK4H7Q2XZ paybill 400200 | CU No KRACU0300004211"}
    names = {x["name"] for pg in tpl["schemas"] for x in pg}
    r = httpx.post(f"{url}/render", headers={"x-internal-token": TOKEN}, timeout=60,
                   json={"template": tpl, "inputs": [{k: v for k, v in inp.items() if k in names}]})
    assert r.status_code == 200, r.text
    with tempfile.TemporaryDirectory() as td:
        Path(td, "i.pdf").write_bytes(r.content)
        subprocess.run(["node", "test/topng.mjs", str(Path(td, "i.pdf")), str(Path(td, "i.png")), "2"], cwd=SIDECAR, check=True, timeout=120)
        return Path(td, "i.png").read_bytes()


def _png(w, h, fill=None) -> bytes:
    from PIL import Image
    im = Image.new("RGB", (w, h), "white")
    if fill == "noise":
        rnd = random.Random(7)
        im.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(w * h)])
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["en", "sw", "tr"])
async def test_supplier_invoice_becomes_a_grounded_draft_that_is_not_posted(world, sidecar, locale):
    w = world
    png = invoice_png(sidecar, locale)
    journals = (await _sql("SELECT count(*) FROM journal_entries"))[0][0]
    async with client(w["clerk"]) as c:
        r = await c.post(f"{O}/scan", data={"kind": "SUPPLIER_INVOICE"}, files={"file": (f"sinv-{locale}.png", png, "image/png")})
        assert r.status_code == 201, r.text
        d = r.json()
    f = {k: v["value"] for k, v in d["fields"].items()}
    assert d["review_status"] == "DRAFT" and d["doc_kind"] == "SUPPLIER_INVOICE"
    assert f["vendor"] == "POVU Packaging Supplies Ltd" and f["document_no"] == "SINV-POVU-0042" and f["date"] == "2026-12-03"
    assert f["kra_pin"] == "P051234567Q" and f["etims_cu"] == "KRACU0300004211" and f["mpesa_codes"] == ["SLK4H7Q2XZ"]
    assert (f["subtotal"], f["vat_rate"], f["vat_amount"], f["total"]) == ("36,350.00", "16%", "5,816.00", "42,166.00")
    assert [i["amount"] for i in d["line_items"]] == [r[4] for r in ROWS], "the 5 table lines"
    assert [i["qty"] for i in d["line_items"]] == [r[2] for r in ROWS] and all(i["arithmetic_ok"] for i in d["line_items"])
    assert d["checks"] == {"lines_add_up_to_subtotal": True, "subtotal_plus_vat_is_total": True, "vat_matches_rate": True}
    text_all = d["raw_extracted_text"]
    for k, v in d["fields"].items():                                   # every value is quoted from the OCR text
        for val in (v["value"] if isinstance(v["value"], list) else [v["value"]]):
            assert val in text_all and val in v["quote"] and v["box"], (k, val)
    assert d["extracted_amount"] == 42166.0 and d["extracted_tax_amount"] == 5816.0
    assert (await _sql("SELECT count(*) FROM journal_entries"))[0][0] == journals, "nothing is posted"


@pytest.mark.asyncio
async def test_oversized_blank_and_hostile_pictures(world):
    w = world
    async with client(w["clerk"]) as c:
        big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (8 * 1024 * 1024 + 10)
        assert (await c.post(f"{O}/scan", files={"file": ("big.png", big, "image/png")})).status_code == 413
        assert (await c.post(f"{O}/scan", files={"file": ("wide.png", _png(6000, 4000), "image/png")})).status_code == 413
        assert (await c.post(f"{O}/scan", files={"file": ("x.gif", b"GIF89a....", "image/gif")})).status_code == 415
        r = await c.post(f"{O}/scan", files={"file": ("blank.png", _png(800, 600), "image/png")})
        assert r.status_code == 422 and "No text" in r.json()["detail"]
        r = await c.post(f"{O}/scan", files={"file": ("noise.png", _png(400, 300, "noise"), "image/png")})
        if r.status_code == 201:                                       # whatever was read, nothing is invented
            d = r.json()
            for v in d["fields"].values():
                assert all(x in d["raw_extracted_text"] for x in (v["value"] if isinstance(v["value"], list) else [v["value"]]))
        else:
            assert r.status_code == 422


@pytest.mark.asyncio
async def test_llm_values_not_in_the_ocr_text_are_dropped(world, sidecar, monkeypatch):
    from app.services import ai_provider
    w = world
    reply = json.dumps({"subtotal": "36,350.00", "vat_amount": "5,816.00", "total": "12,000.00"})
    sim = ai_provider.ScriptedProvider(reply=lambda _p: reply)
    monkeypatch.setattr(ai_provider, "get_ai_provider", lambda: sim)
    png = invoice_png(sidecar, "en", totals=False)                     # the totals block is empty on this picture
    async with client(w["clerk"]) as c:
        r = await c.post(f"{O}/scan", data={"kind": "SUPPLIER_INVOICE"}, files={"file": ("nototals.png", png, "image/png")})
        assert r.status_code == 201, r.text
        d = r.json()
    assert sim.calls == 1
    assert {x["field"] for x in d["rejected"]} == {"subtotal", "vat_amount"}, "invented totals are dropped"
    assert "subtotal" not in d["fields"] and "vat_amount" not in d["fields"]
    assert d["fields"]["total"]["value"] == "12,000.00" and d["fields"]["total"]["source"] == "llm"   # a quote (line 1 amount)
    assert "12,000.00" in d["fields"]["total"]["quote"]


@pytest.mark.asyncio
async def test_review_own_scope_and_company_isolation(world, sidecar):
    w = world
    png = invoice_png(sidecar, "en")
    async with client(w["clerk"]) as c:
        d = (await c.post(f"{O}/scan", data={"kind": "SUPPLIER_INVOICE"}, files={"file": ("a.png", png, "image/png")})).json()
        assert (await c.post(f"{O}/{d['id']}/link-expense", json={"expense_claim_id": "EXP-1"})).status_code == 409   # review first
    async with client(w["clerk2"]) as c:                               # same company, no finance.view: not their scan
        assert (await c.get(f"{O}/{d['id']}")).status_code == 404
        assert d["id"] not in [x["id"] for x in (await c.get(f"{O}/")).json()]
    async with client(w["coast"]) as c:                                # company B with finance.view
        assert (await c.get(f"{O}/{d['id']}")).status_code == 404
        assert d["id"] not in [x["id"] for x in (await c.get(f"{O}/")).json()]
        assert (await c.post(f"{O}/{d['id']}/review", json={"fields": {"total": "1.00"}})).status_code == 404
    async with client(w["fin"]) as c:                                  # finance of company A reviews it
        assert d["id"] in [x["id"] for x in (await c.get(f"{O}/?review_status=DRAFT")).json()]
        r = await c.post(f"{O}/{d['id']}/review", json={"fields": {"vendor": "POVU Packaging Supplies Ltd", "total": "42,166.00"}})
        assert r.status_code == 200 and r.json()["review_status"] == "REVIEWED" and r.json()["reviewed_by"]
        assert (await c.post(f"{O}/{d['id']}/review", json={"fields": {}})).status_code == 409
        assert (await c.post(f"{O}/{d['id']}/link-expense", json={"expense_claim_id": "EXP-1"})).json()["status"] == "LINKED"
    forced = await _sql("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = 'receipt_ocr_records'")
    assert forced[0][0]
    assert (await _sql("SELECT count(*) FROM receipt_ocr_records WHERE company_id IS NULL"))[0][0] == 0
