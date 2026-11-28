"""M52 review finding MF-2: MRP shortfall -> procurement suggestions -> purchase requisition (DB part needs M52_DB=1).

An MRP run with PROCUREMENT suggestions (two lines for one resin, one for labels, one PRODUCTION line that must be ignored) feeds the
procurement suggestion engine (MRP source only: safety stock / reorder point switched off so no other material joins). The engine
accumulates the MRP lines per material, enforces MOQ / pack size, picks the supplier and builds ONE group for that supplier.
convert_group_to_pr then creates exactly one DRAFT purchase requisition with a line per suggestion (rejected lines skipped) and marks
group and lines CONVERTED. A repeat is refused ("already converted") and creates nothing. The code path ends at the requisition:
no purchase order is created from it, which the test pins. Synthetic POVU data only.
"""
import os
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_mrp_shortfall_becomes_one_purchase_requisition_and_conversion_is_idempotent():
    from sqlalchemy import func, select
    from app.db.session import AsyncSessionLocal
    from app.models.master import Material, MaterialType, Supplier, UnitOfMeasure
    from app.models.mrp import MRPRun, MRPSuggestion, SuggestionType
    from app.models.procurement import POLine, PRLine, PRStatus, PurchaseOrder, PurchaseRequisition
    from app.models.procurement_suggestion import (
        ProcurementSuggestionLine, PSGroupStatus, PSRunStatus, PSSuggestionStatus, SupplierItemPrice)
    from app.models.user import User
    from app.schemas.procurement_suggestion import ConvertGroupToPRRequest, PSRunCreate
    from app.services import procurement_suggestion_service as ps

    s = uuid4().hex[:6].upper()
    today = date.today()
    async with AsyncSessionLocal() as db:
        user = User(email=f"mf2-{s}@povu.example", username=f"mf2{s.lower()}", full_name="POVU buyer", hashed_password="x")
        sup = Supplier(code=f"MF2S-{s}", name="POVU Resin Supplies Ltd")
        resin = Material(code=f"MF2-RES-{s}", name="POVU cap resin", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        label = Material(code=f"MF2-LAB-{s}", name="POVU AllClean 1 L label roll", material_type=MaterialType.PACKAGING, uom=UnitOfMeasure.PCS)
        db.add_all([user, sup, resin, label])
        await db.flush()
        db.add_all([
            SupplierItemPrice(supplier_id=sup.id, material_id=resin.id, unit_price=Decimal("80.0000"), moq=Decimal("50"),
                              pack_size=Decimal("25"), lead_time_days=10),
            SupplierItemPrice(supplier_id=sup.id, material_id=label.id, unit_price=Decimal("2.5000"), moq=Decimal("100"), lead_time_days=5)])
        mrp = MRPRun(run_no=f"MRP-MF2-{s}", run_date=today)
        db.add(mrp)
        await db.flush()
        due = today + timedelta(days=40)
        db.add_all([
            MRPSuggestion(run_id=mrp.id, suggestion_type=SuggestionType.PROCUREMENT, material_id=resin.id, suggested_qty=Decimal("20"), required_date=due),
            MRPSuggestion(run_id=mrp.id, suggestion_type=SuggestionType.PROCUREMENT, material_id=resin.id, suggested_qty=Decimal("100"), required_date=due),
            MRPSuggestion(run_id=mrp.id, suggestion_type=SuggestionType.PROCUREMENT, material_id=label.id, suggested_qty=Decimal("1000"), required_date=due),
            MRPSuggestion(run_id=mrp.id, suggestion_type=SuggestionType.PRODUCTION, material_id=None, suggested_qty=Decimal("500"), required_date=due)])
        await db.commit()
        ids = dict(user=user.id, sup=sup.id, resin=resin.id, label=label.id, mrp=mrp.id)

    async def counts(db):
        pr_lines = (await db.execute(select(func.count()).select_from(PRLine).where(PRLine.material_id.in_([ids["resin"], ids["label"]])))).scalar_one()
        pos = (await db.execute(select(func.count()).select_from(PurchaseOrder))).scalar_one()
        po_lines = (await db.execute(select(func.count()).select_from(POLine).where(POLine.material_id.in_([ids["resin"], ids["label"]])))).scalar_one()
        return pr_lines, pos, po_lines

    async def new_run(db):
        run = await ps.create_run(db, PSRunCreate(mrp_run_id=ids["mrp"], include_safety_stock=False, include_reorder_point=False), ids["user"])
        run = await ps.execute_run(db, run.id)
        await db.commit()
        return run

    # ── run 1: whole group converted ─────────────────────────────────────────
    async with AsyncSessionLocal() as db:
        _, pos0, _ = await counts(db)
        run = await new_run(db)
        assert run.status == PSRunStatus.COMPLETED and run.suggestion_count == 2          # the PRODUCTION line is not a purchase
        lines = {l.material_id: l for l in (await db.execute(select(ProcurementSuggestionLine).where(ProcurementSuggestionLine.run_id == run.id))).scalars()}
        assert lines[ids["resin"]].required_qty == Decimal("120.000") and lines[ids["resin"]].shortage_qty == Decimal("120.000")   # 20 + 100 accumulated
        assert lines[ids["resin"]].adjusted_order_qty == Decimal("125.000")                                                     # 5 packs of 25 (MOQ 50)
        assert lines[ids["label"]].adjusted_order_qty == Decimal("1000.000")
        assert all(l.supplier_id == ids["sup"] for l in lines.values())
        groups = await ps.list_groups(db, run.id)
        assert len(groups) == 1 and groups[0].supplier_id == ids["sup"] and groups[0].line_count == 2
        assert groups[0].total_estimated_cost == Decimal("12500.0000") and groups[0].status == PSGroupStatus.DRAFT   # 125 x 80 + 1000 x 2.5
        gid = groups[0].id

        pr = await ps.convert_group_to_pr(db, ConvertGroupToPRRequest(group_id=gid, required_date=today + timedelta(days=30)), ids["user"])
        await db.commit()
        pr_id = pr.id
        assert pr.status == PRStatus.DRAFT and pr.requester_id == ids["user"]
        prl = (await db.execute(select(PRLine).where(PRLine.pr_id == pr_id))).scalars().all()
        assert {(l.material_id, l.quantity, l.preferred_supplier_id) for l in prl} == {
            (ids["resin"], Decimal("125.000"), ids["sup"]), (ids["label"], Decimal("1000.000"), ids["sup"])}
        g = (await ps.list_groups(db, run.id))[0]
        assert g.status == PSGroupStatus.CONVERTED and g.converted_pr_id == pr_id
        assert all(l.status == PSSuggestionStatus.CONVERTED and l.converted_pr_id == pr_id for l in g.lines)
        assert await counts(db) == (2, pos0, 0)                                   # one requisition, still no purchase order

        for _ in range(2):                                                        # double click / retry: refused, nothing new
            with pytest.raises(ValueError, match="already converted"):
                await ps.convert_group_to_pr(db, ConvertGroupToPRRequest(group_id=gid, required_date=today + timedelta(days=30)), ids["user"])
            await db.rollback()
        assert await counts(db) == (2, pos0, 0)
        n_pr = (await db.execute(select(func.count()).select_from(PurchaseRequisition).where(PurchaseRequisition.id == pr_id))).scalar_one()
        assert n_pr == 1

    # ── run 2: a rejected suggestion is not requisitioned ────────────────────
    async with AsyncSessionLocal() as db:
        run2 = await new_run(db)
        lines2 = {l.material_id: l for l in (await db.execute(select(ProcurementSuggestionLine).where(ProcurementSuggestionLine.run_id == run2.id))).scalars()}
        await ps.reject_line(db, lines2[ids["label"]].id, "enough labels on hand")
        gid2 = (await ps.list_groups(db, run2.id))[0].id
        await db.commit()
        pr2 = await ps.convert_group_to_pr(db, ConvertGroupToPRRequest(group_id=gid2, required_date=today + timedelta(days=30)), ids["user"])
        await db.commit()
        prl2 = (await db.execute(select(PRLine).where(PRLine.pr_id == pr2.id))).scalars().all()
        assert [(l.material_id, l.quantity) for l in prl2] == [(ids["resin"], Decimal("125.000"))]
        assert pr2.id != pr_id
        await db.refresh(lines2[ids["label"]])
        assert lines2[ids["label"]].status == PSSuggestionStatus.REJECTED and lines2[ids["label"]].converted_pr_id is None
