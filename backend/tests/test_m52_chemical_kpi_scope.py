"""M52 R02: /utility/chemical-treatment/kpis passed the shared list scope (incl. supplier_id) to get_chemical_kpis,
which did not accept supplier_id -> TypeError -> 500."""
import inspect

from app.api.v1.endpoints.chemical_treatment import _scope
from app.crud.chemical_treatment import get_chemical_kpis


def test_kpi_function_accepts_every_scope_filter():
    scope = _scope(**{name: None for name in inspect.signature(_scope).parameters})
    inspect.signature(get_chemical_kpis).bind(None, **scope)   # raises TypeError on an unknown filter
    assert "supplier_id" in scope



# ── DB part (M52_DB=1): the KPI query really runs and counts flags per supplier ─────────────────────────────────────────
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest


@pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")
@pytest.mark.asyncio
async def test_kpis_count_flags_and_filter_by_supplier():
    from app.db.session import AsyncSessionLocal, engine
    from app.models.master import Supplier
    from app.models.utility_management import (
        TreatmentChemicalRecord, TreatmentType, UtilityAsset, UtilityAssetCategory, UtilityType)

    s = uuid.uuid4().hex[:6]
    try:
        async with AsyncSessionLocal() as db:
            sup_a, sup_b = (Supplier(code=f"M52-CH-{s}-{x}", name=f"POVU chemicals supplier {x}") for x in "AB")
            cat = UtilityAssetCategory(code=f"M52-WT-{s}", name="Water treatment", utility_type=UtilityType.WATER)
            db.add_all([sup_a, sup_b, cat])
            await db.flush()
            asset = UtilityAsset(asset_no=f"M52-WT-{s}", name="Process water dosing skid", category_id=cat.id,
                                 utility_type=UtilityType.WATER)
            db.add(asset)
            await db.flush()

            def rec(n, supplier, **flags):
                return TreatmentChemicalRecord(
                    record_no=f"M52-TR-{s}-{n}", asset_id=asset.id, record_datetime=datetime.now(timezone.utc),
                    treatment_type=TreatmentType.DISINFECTION, chemical_name="Sodium hypochlorite 12%",
                    quantity_dosed=Decimal("2.5"), unit="L", supplier_id=supplier.id, **flags)

            db.add_all([rec(1, sup_a, overdose_flag=True), rec(2, sup_a, is_anomaly=True), rec(3, sup_b, underdose_flag=True)])
            await db.flush()

            a = await get_chemical_kpis(db, supplier_id=sup_a.id)
            assert (a.total_records, a.overdose_count, a.underdose_count, a.anomaly_count) == (2, 1, 0, 1)
            assert a.total_quantity_dosed == Decimal("5.0")
            b = await get_chemical_kpis(db, supplier_id=sup_b.id)
            assert (b.total_records, b.overdose_count, b.underdose_count, b.anomaly_count) == (1, 0, 1, 0)
            assert (await get_chemical_kpis(db, supplier_id=uuid.uuid4())).total_records == 0
            await db.rollback()
    finally:
        await engine.dispose()
