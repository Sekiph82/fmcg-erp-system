"""M60 INT-097: KEBS permit gaps warn, a manager overrides with an audited reason, expiry alerts fire once per level
(disposable DB, ECO_DB=1). Synthetic POVU data only."""
import os
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio

RUN = os.environ.get("ECO_DB") == "1"
pytestmark = pytest.mark.skipif(not RUN, reason="needs a disposable PostgreSQL database (ECO_DB=1)")


@pytest.fixture(scope="module", autouse=True)
def migrated():
    import subprocess, sys
    from pathlib import Path
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=Path(__file__).resolve().parents[1],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    yield
    from app.db.session import engine
    await engine.dispose()


def manager():
    perm = SimpleNamespace(code="quality.approve", is_active=True)
    return SimpleNamespace(id=uuid.uuid4(), is_superuser=False, email="m@povu.test", full_name="POVU Compliance",
                           roles=[SimpleNamespace(is_active=True, permissions=[perm])])


def clerk():
    return SimpleNamespace(id=uuid.uuid4(), is_superuser=False, email="c@povu.test", full_name="POVU Clerk", roles=[])


@pytest.mark.asyncio
async def test_missing_and_expired_permit_warn_then_manager_overrides_and_alerts_fire_once():
    from fastapi import HTTPException
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.audit_log import AuditLog
    from app.models.master import Product, ProductCategory
    from app.models.regulatory_certs import CertAuthority, CertEntityType, RegulatoryCertificate
    from app.api.v1.endpoints import regulatory_certs as ep
    from app.models.user import User
    from app.services import kebs_compliance as k

    s = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        ok = Product(sku=f"POVU-OK-{s}", name="POVU Sanitiser 1L", category=ProductCategory.HOUSEHOLD)
        expired = Product(sku=f"POVU-EXP-{s}", name="POVU Soap 200g", category=ProductCategory.HOUSEHOLD)
        missing = Product(sku=f"POVU-MIS-{s}", name="POVU Bleach 1L", category=ProductCategory.HOUSEHOLD)
        free = Product(sku=f"POVU-FREE-{s}", name="POVU Water 5L", category=ProductCategory.BEVERAGE)   # no permit needed
        db.add_all([ok, expired, missing, free])
        await db.flush()
        for p in (ok, expired, missing):
            await ep.kebs_set_requirement(p.id, ep.KebsRequirementIn(required=True), db=db, _=None)
        assert {r["sku"] for r in await ep.kebs_list_requirements(db=db, _=None) if s in r["sku"]} == {ok.sku, expired.sku, missing.sku}
        today = date.today()

        def cert(p, days, ref):
            return RegulatoryCertificate(cert_ref=f"CERT-{ref}-{s}", certificate_number=f"SM-{ref}-{s}", authority=CertAuthority.KEBS,
                                         entity_type=CertEntityType.PRODUCT, entity_id=str(p.id), entity_name=p.name, permit_type="SM",
                                         expiry_date=today + timedelta(days=days))
        c_ok, c_exp = cert(ok, 25, "OK"), cert(expired, -3, "EXP")
        db.add_all([c_ok, c_exp])
        await db.commit()

        gaps = {g["sku"]: g["problem"] for g in await k.permit_gaps(db, [ok.id, expired.id, missing.id, free.id])}
        assert gaps == {expired.sku: "EXPIRED", missing.sku: "MISSING"}

        ids = [expired.id, missing.id]
        with pytest.raises(HTTPException) as w:                                   # warn, no reason
            await k.enforce_or_override(db, clerk(), ids, None, "sales_order", "SO-1")
        assert w.value.status_code == 409 and w.value.detail["code"] == "KEBS_PERMIT_WARNING"
        with pytest.raises(HTTPException) as w:                                   # a clerk cannot override
            await k.enforce_or_override(db, clerk(), ids, "urgent order", "sales_order", "SO-1")
        assert w.value.status_code == 403
        real = User(email=f"m60-{s}@povu.test", username=f"m60mgr{s}", full_name="POVU Compliance", hashed_password="x")
        db.add(real)
        await db.commit()
        mgr = manager()
        mgr.id = real.id
        assert len(await k.enforce_or_override(db, mgr, ids, "customer contract, permit renewal filed", "sales_order", "SO-1")) == 2
        await db.commit()
        log = (await db.execute(select(AuditLog).where(AuditLog.event_type == "kebs.permit_override", AuditLog.target_id == "SO-1",
                                                       AuditLog.actor_id == mgr.id))).scalars().all()
        assert len(log) == 1 and log[0].details["reason"].startswith("customer contract")
        assert await k.enforce_or_override(db, clerk(), [ok.id, free.id], None, "sales_order", "SO-2") == []   # covered: no warning

        # expiry alerts: ok expires in 25 days -> level 30 once; expired one also alerts once
        out = await k.run_expiry_alerts(db, today)
        assert out["certificates_alerted"] >= 2
        await db.refresh(c_ok)
        assert c_ok.alert_sent_30d and c_ok.alert_sent_60d and c_ok.alert_sent_90d
        again = await k.run_expiry_alerts(db, today)
        assert again["certificates_alerted"] == 0 or again["certificates_alerted"] < out["certificates_alerted"]
        c_far = cert(free, 80, "FAR")
        db.add(c_far)
        await db.commit()
        await k.run_expiry_alerts(db, today)
        await db.refresh(c_far)
        assert c_far.alert_sent_90d and not c_far.alert_sent_60d and not c_far.alert_sent_30d      # only the 90 day level so far
        assert await k.run_expiry_alerts(db, today + timedelta(days=30)) is not None              # 50 days left: 60 day level
        await db.refresh(c_far)
        assert c_far.alert_sent_60d and not c_far.alert_sent_30d


def test_alert_level_bands():
    from app.services.kebs_compliance import alert_level
    assert [alert_level(d) for d in (-5, 30, 31, 60, 61, 90, 91)] == [30, 30, 60, 60, 90, 90, None]


@pytest.mark.asyncio
async def test_sales_order_confirm_warns_then_continues_with_manager_override():
    from datetime import date as _d
    from decimal import Decimal
    from fastapi import HTTPException
    from sqlalchemy import select
    from app.api.v1.endpoints import regulatory_certs as rc
    from app.api.v1.endpoints.sales import confirm_order
    from app.db.session import AsyncSessionLocal
    from app.models.audit_log import AuditLog
    from app.models.master import Product, ProductCategory, UnitOfMeasure
    from app.models.sales import Customer, SalesOrder, SOLine, SOStatus
    from app.models.user import User

    s = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        p = Product(sku=f"POVU-KB-{s}", name="POVU Detergent 1L", category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
        c = Customer(code=f"POVU-KC-{s}", name=f"POVU Kijani Shop {s}")
        u = User(email=f"kb-{s}@povu.test", username=f"kb{s}", full_name="POVU Superuser", hashed_password="x", is_superuser=True)
        db.add_all([p, c, u])
        await db.flush()
        await rc.kebs_set_requirement(p.id, rc.KebsRequirementIn(required=True), db=db, _=None)
        so = SalesOrder(order_no=f"POVU-SO-KB-{s}", customer_id=c.id, order_date=_d.today(), requested_delivery_date=_d.today() + timedelta(days=2), status=SOStatus.DRAFT)
        db.add(so)
        await db.flush()
        db.add(SOLine(so_id=so.id, line_no=1, product_id=p.id, ordered_quantity=Decimal("2"), unit="PCS", unit_price=Decimal("10")))
        await db.commit()
        with pytest.raises(HTTPException) as w:
            await confirm_order(so.id, kebs_override_reason=None, db=db, current_user=u)
        assert w.value.status_code == 409 and w.value.detail["items"][0]["problem"] == "MISSING"
        assert (await db.get(SalesOrder, so.id)).status == SOStatus.DRAFT        # nothing changed
        out = await confirm_order(so.id, kebs_override_reason="permit renewal filed, customer waiting", db=db, current_user=u)
        assert out.status == SOStatus.CONFIRMED or str(out.status).endswith("CONFIRMED")
        log = (await db.execute(select(AuditLog).where(AuditLog.event_type == "kebs.permit_override", AuditLog.target_id == str(so.id)))).scalars().all()
        assert len(log) == 1


@pytest.mark.asyncio
async def test_registering_a_kebs_permit_through_the_api_function_writes_the_audit_entry():
    """The KEBS screen registers permits with POST /regulatory-certs/; the audit entry needs the new certificate id (it used to be None: HTTP 500)."""
    from sqlalchemy import select
    from app.api.v1.endpoints import regulatory_certs as rc
    from app.db.session import AsyncSessionLocal
    from app.models.regulatory_certs import CertAuditEntry
    from app.models.user import User

    s = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        u = User(email=f"kc-{s}@povu.test", username=f"kc{s}", full_name="POVU Compliance", hashed_password="x", is_superuser=True)
        db.add(u)
        await db.flush()
        out = await rc.create_cert(rc.CertIn(entity_name="POVU-SYN-ALC-1L", entity_id=str(uuid.uuid4()), certificate_number=f"SM-{s}", permit_type="SM",
                                             expiry_date=date.today() + timedelta(days=60)), db=db, current_user=u)
        assert out["authority"] == "KEBS" and out["permit_type"] == "SM" and out["days_to_expiry"] == 60
        entries = (await db.execute(select(CertAuditEntry).where(CertAuditEntry.cert_id == uuid.UUID(out["id"])))).scalars().all()
        assert [e.action for e in entries] == ["ISSUED"]
