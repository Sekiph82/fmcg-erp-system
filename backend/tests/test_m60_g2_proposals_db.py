"""M60 INT-018/019/020/022/034, INT-159: ecosystem proposals (needs ECO_DB=1). Mock FormuLab/PackLab/IdP, synthetic POVU data."""
import asyncio
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from tests.m60_g2_support import DB, mock_idp, seed  # noqa: F401

URL = "/api/v1/sync/commands"
DECIDE = "/api/v1/ecosystem-proposals/{}/decide"


async def _approver():
    from tests.m60_g2_support import make_user
    return SimpleNamespace(id=await make_user(superuser=True), username="approver", email="approver@povu.example", full_name="POVU approver", is_superuser=True,
                           is_active=True, access_scopes=[], roles=[])


async def _propose(c, env, type_, payload, **extra):
    r = await c.post(URL, json=env["cmd"](type_, payload, **extra), headers=env["hdr"])
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    return r.json()["command_id"], r


async def _price_fixture(env, uom, cost=180):
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.master import Material, MaterialType, Supplier
    from app.models.procurement_suggestion import SupplierItemPrice
    from app.services.ecosystem_feed import sequence_pending
    s = uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        sup = Supplier(code=f"SUP-{s}", name=f"POVU supplier {s}")
        mat = Material(code=f"RM-{s}", name=f"POVU raw {s}", material_type=MaterialType.RAW, uom=uom)
        db.add_all([sup, mat])
        await db.flush()
        price = SupplierItemPrice(supplier_id=sup.id, material_id=mat.id, unit_price=cost, currency="KES")
        db.add(price)
        await db.commit()
        co = (await db.execute(select(Company).limit(1))).scalar_one()
        await sequence_pending(db, co.id)
        await db.commit()
        return price.id


async def _unit_price(pid):
    from app.db.session import AsyncSessionLocal
    from app.models.procurement_suggestion import SupplierItemPrice
    async with AsyncSessionLocal() as db:
        p = await db.get(SupplierItemPrice, pid)
        return p.unit_price, p.currency, p.uom


@DB
@pytest.mark.asyncio
async def test_price_is_normalized_per_quantity_and_stale_and_double_decisions_are_refused():
    from sqlalchemy import select

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.master import UnitOfMeasure
    from app.models.procurement_suggestion import SupplierItemPrice
    env = await seed()
    pid = await _price_fixture(env, UnitOfMeasure.KG)
    target = {"entity": "supplier_price", "id": str(pid)}

    def prop(amount, value, unit):
        return {"price": {"amount": amount, "currency": "USD"}, "per": {"value": value, "unit": unit}, "effective_from": "2027-01-01"}
    approver = await _approver()
    app.dependency_overrides[get_current_user] = lambda: approver
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
            # INT-020: 250 USD per 100 kg = 2.5 USD per kg
            a, _ = await _propose(c, env, "supplier_price.propose", prop("250", "100", "kg"), target=target, expected_version=1)
            r = await c.post(DECIDE.format(a), json={"approve": True})
            assert r.status_code == 200 and r.json()["decision"] == "approved", r.text
            assert await _unit_price(pid) == (Decimal("2.5000"), "USD", "KG")
            # a price per tonne converts too: 3000 USD per 1 t = 3 USD per kg (version is now 2)
            b, _ = await _propose(c, env, "supplier_price.propose", prop("3000", "1", "t"), target=target, expected_version=2)
            assert (await c.post(DECIDE.format(b), json={"approve": True})).status_code == 200
            assert (await _unit_price(pid))[0] == Decimal("3.0000")
            # an incompatible unit is refused and changes nothing
            d, _ = await _propose(c, env, "supplier_price.propose", prop("9", "1", "L"), target=target, expected_version=3)
            r = await c.post(DECIDE.format(d), json={"approve": True})
            assert r.status_code == 422 and r.json()["detail"]["code"] == "unit_mismatch" and (await _unit_price(pid))[0] == Decimal("3.0000")
            # INT-019/159: the target changed between submit and approval -> stale, price not changed
            e, _ = await _propose(c, env, "supplier_price.propose", prop("500", "1", "kg"), target=target, expected_version=3)
            async with AsyncSessionLocal() as db:
                row = (await db.execute(select(SupplierItemPrice).where(SupplierItemPrice.id == pid))).scalar_one()
                row.moq = 5                               # somebody else edits the price: a new feed version
                await db.commit()
            r = await c.post(DECIDE.format(e), json={"approve": True})
            assert r.status_code == 200 and r.json()["decision"] == "stale" and r.json()["needs_reevaluation"] is True, r.text
            assert r.json()["current_version"] == 4 and (await _unit_price(pid))[0] == Decimal("3.0000")
            again = await c.post(URL, json=env["cmd"]("supplier_price.propose", prop("500", "1", "kg")), headers=env["hdr"])
            assert again.status_code == 200
            # INT-022: two simultaneous decisions: exactly one wins, the other gets 409
            f, _ = await _propose(c, env, "supplier_price.propose", prop("4", "1", "kg"), target=target, expected_version=4)
            rs = await asyncio.gather(c.post(DECIDE.format(f), json={"approve": True}), c.post(DECIDE.format(f), json={"approve": True}))
            assert sorted(x.status_code for x in rs) == [200, 409], [x.text for x in rs]
            assert (await _unit_price(pid))[0] == Decimal("4.0000")
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@DB
@pytest.mark.asyncio
async def test_bom_approval_creates_a_real_draft_bom_and_returns_its_id_int018():
    from sqlalchemy import select

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.bom import AdvancedBOM, AdvancedBOMLine, BOMLifecycle, BOMType
    from app.models.master import Material, MaterialType, UnitOfMeasure
    env = await seed()
    s = env["s"]
    async with AsyncSessionLocal() as db:
        bottle = Material(code=f"PK-BTL-{s}", name="POVU bottle 500 ml", material_type=MaterialType.PACKAGING, uom=UnitOfMeasure.PCS)
        cap = Material(code=f"PK-CAP-{s}", name="POVU cap 28 mm", material_type=MaterialType.PACKAGING, uom=UnitOfMeasure.PCS)
        sles = Material(code=f"RM-SLES-{s}", name="SLES 70 %", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([bottle, cap, sles])
        await db.commit()
        ids = {"bottle": bottle.id, "cap": cap.id, "sles": sles.id}

    def payload(lines):
        return {"bom_kind": "packaging", "parent": {"id": str(env["ids"]["prod"]), "code": f"POVU-DW-500-{s}"},
                "basis": {"value": "1", "unit": "pcs"}, "lines": lines,
                "source": {"system": "packlab", "revision_id": f"packaging-asset:{'a' * 64}"}}

    def line(n, key, code, kind="packaging_item", qty="1", unit="pcs", **extra):
        return {"line_no": n, "item_kind": kind, "item": {"id": str(ids[key]), "code": code}, "quantity": {"value": qty, "unit": unit}, **extra}
    good = payload([line(1, "bottle", f"PK-BTL-{s}", scrap_percent="0.5"), line(2, "cap", f"PK-CAP-{s}")])
    approver = await _approver()
    app.dependency_overrides[get_current_user] = lambda: approver
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
            # refusals leave no BOM behind
            # contract 1.8.0: refused when it arrives, with the contract code; never queued for an approver
            for bad, code in ((payload([line(1, "bottle", f"PK-BTL-{s}", qty="2", unit="kg")]), "unit_mismatch"),
                              (payload([line(1, "sles", f"RM-SLES-{s}", kind="packaging_item", unit="kg")]), "validation_failed"),
                              (payload([line(1, "bottle", "PK-WRONG")]), "not_found")):
                r = await c.post(URL, json=env["cmd"]("bom.propose_draft", bad), headers=env["hdr"])
                assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["error"]["code"] == code, r.text
            async with AsyncSessionLocal() as db:
                assert (await db.execute(select(AdvancedBOM).where(AdvancedBOM.product_id == env["ids"]["prod"]))).first() is None
            doc = env["cmd"]("bom.propose_draft", good)
            r0 = await c.post(URL, json=doc, headers=env["hdr"])
            pid = r0.json()["command_id"]
            r = await c.post(DECIDE.format(pid), json={"approve": True})
            assert r.status_code == 200 and r.json()["decision"] == "approved", r.text
            replay = (await c.post(URL, json=doc, headers=env["hdr"])).json()
            assert replay["status"] == "applied" and replay["entity"] == "bom" and replay["record_id"], replay
            async with AsyncSessionLocal() as db:
                bom = await db.get(AdvancedBOM, __import__("uuid").UUID(replay["record_id"]))
                assert bom.lifecycle == BOMLifecycle.DRAFT and bom.bom_type == BOMType.PACKAGING and bom.product_id == env["ids"]["prod"]
                lines = (await db.execute(select(AdvancedBOMLine).where(AdvancedBOMLine.bom_id == bom.id)
                                          .order_by(AdvancedBOMLine.line_no))).scalars().all()
                assert [(x.line_no, x.item_code, x.required_qty, x.wastage_pct) for x in lines] == [
                    (1, f"PK-BTL-{s}", Decimal("1"), Decimal("0.5")), (2, f"PK-CAP-{s}", Decimal("1"), Decimal("0"))]
                assert "packlab" in bom.notes and not bom.is_default
            # list rights: BOM proposals need bom.view
            pid2, _ = await _propose(c, env, "bom.propose_draft", good)
            app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
                id=uuid4(), username="x", email="x@povu.example", full_name="x", is_superuser=False, is_active=True, access_scopes=[],
                roles=[SimpleNamespace(name="r", is_active=True, access_scopes=[], permissions=[
                    SimpleNamespace(code="products.view", module="products", action="view", is_active=True)])])
            assert pid2 not in {x["command_id"] for x in (await c.get("/api/v1/ecosystem-proposals")).json()}
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _spec(env, material_id, revision, status, sha):
    from datetime import datetime, timezone

    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.ecosystem_packaging import PackagingSpec
    async with AsyncSessionLocal() as db:
        sa = (await db.execute(select(ServiceAccount).where(ServiceAccount.client_id == f"packlab-{env['s']}"))).scalar_one()
        now = datetime.now(timezone.utc)
        db.add(PackagingSpec(release_id=uuid4(), material_id=material_id, source_asset_id=f"asset-{env['s']}", source_revision_id=revision,
                             family="bottle", dimensions={}, release_body={}, content_sha256=sha, status=status,
                             approver_subject=env["boss_sub"], source_approver_user_id=env["ids"]["boss"], released_at=now,
                             approved_by=env["ids"]["boss"] if status == "APPROVED" else None,
                             approved_at=now if status == "APPROVED" else None, service_account_id=sa.id))
        await db.commit()


@DB
@pytest.mark.asyncio
async def test_packaging_bom_lines_link_the_erp_approved_packlab_spec_int125():
    """INT-125: an approved PackLab packaging proposal becomes a DRAFT packaging BOM whose packaging lines carry the ERP-approved
    spec revision and content sha256; a spec still in DRAFT, or a revision the ERP never approved, is refused and no BOM is made."""
    from sqlalchemy import select

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.bom import AdvancedBOM, AdvancedBOMLine, BOMLifecycle, BOMType
    from app.models.master import Material, MaterialType, UnitOfMeasure
    env = await seed()
    s = env["s"]
    async with AsyncSessionLocal() as db:
        bottle = Material(code=f"PK-BTL-{s}", name="POVU bottle 500 ml", material_type=MaterialType.PACKAGING, uom=UnitOfMeasure.PCS)
        cap = Material(code=f"PK-CAP-{s}", name="POVU cap 28 mm", material_type=MaterialType.PACKAGING, uom=UnitOfMeasure.PCS)
        label = Material(code=f"PK-LBL-{s}", name="POVU front label", material_type=MaterialType.PACKAGING, uom=UnitOfMeasure.PCS)
        db.add_all([bottle, cap, label])
        await db.commit()
        ids = {"bottle": bottle.id, "cap": cap.id, "label": label.id}
        codes = {"bottle": bottle.code, "cap": cap.code, "label": label.code}
    sha_ok, sha_old = "c" * 64, "d" * 64
    await _spec(env, ids["bottle"], f"bottle-rev-2-{s}", "APPROVED", sha_ok)
    await _spec(env, ids["bottle"], f"bottle-rev-3-{s}", "DRAFT", "e" * 64)
    await _spec(env, ids["cap"], f"cap-rev-1-{s}", "DRAFT", sha_old)

    def payload(lines):
        return {"bom_kind": "packaging", "parent": {"id": str(env["ids"]["prod"]), "code": f"POVU-DW-500-{s}"},
                "basis": {"value": "1", "unit": "pcs"}, "lines": lines,
                "source": {"system": "packlab", "revision_id": f"packaging-asset:{'a' * 64}"}}

    def line(n, key, ref=None):
        out = {"line_no": n, "item_kind": "packaging_item", "item": {"id": str(ids[key]), "code": codes[key]},
               "quantity": {"value": "1", "unit": "pcs"}}
        if ref:
            out["source_ref"] = ref
        return out
    approver = await _approver()
    app.dependency_overrides[get_current_user] = lambda: approver
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
            for bad in (payload([line(1, "bottle", f"bottle-rev-3-{s}")]),        # revision still DRAFT in the ERP
                        payload([line(1, "bottle", f"bottle-rev-9-{s}")]),        # revision the ERP never imported
                        payload([line(1, "bottle"), line(2, "cap")])):            # cap has PackLab specs, none approved
                # refused when it arrives (PackLab learns at once), never queued for an approver
                r = await c.post(URL, json=env["cmd"]("bom.propose_draft", bad), headers=env["hdr"])
                assert r.status_code == 200 and r.json()["status"] == "rejected", r.text
                assert r.json()["error"]["code"] == "packaging_spec_not_approved" and not r.json()["error"]["retryable"], r.text
            # approved when submitted, no longer approved when the approver decides: closed as rejected with the code
            from app.models.ecosystem_packaging import PackagingSpec

            async def _set(status):
                async with AsyncSessionLocal() as db:
                    sp = (await db.execute(select(PackagingSpec).where(PackagingSpec.source_revision_id == f"bottle-rev-2-{s}"))).scalar_one()
                    sp.status = status
                    await db.commit()
            late = env["cmd"]("bom.propose_draft", payload([line(1, "bottle", f"bottle-rev-2-{s}")]))
            lid = (await c.post(URL, json=late, headers=env["hdr"])).json()
            assert lid["status"] == "pending_approval", lid
            await _set("DRAFT")
            r = await c.post(DECIDE.format(lid["command_id"]), json={"approve": True})
            assert r.status_code == 422 and r.json()["detail"]["code"] == "packaging_spec_not_approved", r.text
            again = (await c.post(URL, json=late, headers=env["hdr"])).json()
            assert again["status"] == "rejected" and again["error"]["code"] == "packaging_spec_not_approved", again
            assert (await c.post(DECIDE.format(lid["command_id"]), json={"approve": True})).status_code in (404, 409)
            await _set("APPROVED")
            async with AsyncSessionLocal() as db:
                assert (await db.execute(select(AdvancedBOM).where(AdvancedBOM.product_id == env["ids"]["prod"]))).first() is None
            doc = env["cmd"]("bom.propose_draft", payload([line(1, "bottle", f"bottle-rev-2-{s}"), line(2, "label")]))
            pid = (await c.post(URL, json=doc, headers=env["hdr"])).json()["command_id"]
            r = await c.post(DECIDE.format(pid), json={"approve": True})
            assert r.status_code == 200 and r.json()["decision"] == "approved", r.text
            replay = (await c.post(URL, json=doc, headers=env["hdr"])).json()
            assert replay["status"] == "applied" and replay["entity"] == "bom", replay
            async with AsyncSessionLocal() as db:
                bom = await db.get(AdvancedBOM, __import__("uuid").UUID(replay["record_id"]))
                assert bom.lifecycle == BOMLifecycle.DRAFT and bom.bom_type == BOMType.PACKAGING
                lines = (await db.execute(select(AdvancedBOMLine).where(AdvancedBOMLine.bom_id == bom.id)
                                          .order_by(AdvancedBOMLine.line_no))).scalars().all()
                assert lines[0].item_id == ids["bottle"] and lines[0].notes == f"PackLab spec bottle-rev-2-{s}; sha256 {sha_ok}"
                assert lines[1].item_id == ids["label"] and lines[1].notes is None      # bought-in label: no PackLab spec
                assert len((await db.execute(select(AdvancedBOM).where(AdvancedBOM.product_id == env["ids"]["prod"]))).all()) == 1
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _wait_for_a_blocked_lock(timeout=15.0):
    """True once some backend waits on a lock (the decision is queued behind the uncommitted writer)."""
    from sqlalchemy import text

    from app.db.session import AsyncSessionLocal
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        async with AsyncSessionLocal() as probe:
            if (await probe.execute(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))).scalar():
                return True
        await asyncio.sleep(0.05)
    return False


@DB
@pytest.mark.asyncio
async def test_r007_approval_waits_for_an_uncommitted_change_of_the_target_and_then_sees_it():
    """INT-R007: an ERP user changes the supplier price but has not committed when the proposal is approved. The approval must wait
    for that writer and then judge against its version (stale), never overwrite a change it did not see."""
    from sqlalchemy import select

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.master import UnitOfMeasure
    from app.models.procurement_suggestion import SupplierItemPrice
    env = await seed()
    pid = await _price_fixture(env, UnitOfMeasure.KG)
    target = {"entity": "supplier_price", "id": str(pid)}
    prop = {"price": {"amount": "250", "currency": "USD"}, "per": {"value": "1", "unit": "kg"}, "effective_from": "2027-01-01"}
    approver = await _approver()
    app.dependency_overrides[get_current_user] = lambda: approver
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
            a, _ = await _propose(c, env, "supplier_price.propose", prop, target=target, expected_version=1)
            async with AsyncSessionLocal() as ui:
                row = (await ui.execute(select(SupplierItemPrice).where(SupplierItemPrice.id == pid))).scalar_one()
                row.unit_price = Decimal("199")                     # the UI user's change, flushed but not committed
                await ui.flush()
                decision = asyncio.create_task(c.post(DECIDE.format(a), json={"approve": True}))
                assert await _wait_for_a_blocked_lock()
                await ui.commit()
            r = await decision
            assert r.status_code == 200 and r.json()["decision"] == "stale" and r.json()["needs_reevaluation"] is True, r.text
            assert r.json()["current_version"] == 2
            assert (await _unit_price(pid))[0] == Decimal("199")             # the UI change stands; the proposal did not overwrite it
    finally:
        app.dependency_overrides.pop(get_current_user, None)
