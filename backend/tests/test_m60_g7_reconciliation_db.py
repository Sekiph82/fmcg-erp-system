"""M60 G7 / INT-118 (C5): ERP <-> FormuLab reconciliation: a report and an alarm, never an auto-fix. Disposable DB (ECO_DB=1)."""
import uuid
from datetime import date, datetime, timedelta, timezone

from m60_g7_kit import DB, _env, client, company_db, sql, world  # noqa: F401  (world, _env are fixtures)
from test_m60_g7_pilot_db import _release

R = "/api/v1/recipes"


async def _findings(c, kind=None):
    rows = (await c.get(f"{R}/reconciliation")).json()
    return [r for r in rows if kind is None or r["kind"] == kind]


@DB
async def test_formula_drift_feed_lag_crosswalk_and_stale_price_proposal_are_reported_alarmed_and_clear_themselves(world):
    from sqlalchemy import select

    from app.models.ecosystem_identity import ServiceAccount
    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.models.ecosystem_sync import EcosystemCrosswalk, SyncCommand
    from app.models.master import Material, MaterialType, Supplier
    from app.models.procurement_suggestion import SupplierItemPrice
    from app.models.recipe import RecipeItem
    from app.services.formulab_reconciliation import composition_fingerprint, run
    x = await _release(world, "rc")
    async with company_db(world["A"]) as db:
        imp = await db.get(FormulaReleaseImport, uuid.UUID(x["imp"]))
        items = (await db.execute(select(RecipeItem).where(RecipeItem.recipe_id == imp.recipe_id))).scalars().all()
        imp.composition_sha256 = composition_fingerprint(items)          # what import_release stores
        sa = (await db.execute(select(ServiceAccount).where(ServiceAccount.id == imp.service_account_id))).scalar_one()
        sa.last_feed_sequence, sa.last_feed_at = 0, None                  # FormuLab never read the feed
        mat = Material(code=f"RC-{world['s']}", name="POVU-RM rc", material_type=MaterialType.RAW)
        sup = Supplier(code=f"RC{world['s']}", name="POVU supplier rc")
        db.add_all([mat, sup])
        await db.flush()
        price = SupplierItemPrice(supplier_id=sup.id, material_id=mat.id, unit_price=100, currency="KES", is_active=True,
                                  valid_from=date.today())
        db.add(price)
        await db.flush()
        db.add(SyncCommand(id=uuid.uuid4(), idempotency_key=f"rc-{uuid.uuid4().hex}", payload_sha256="a" * 64, type="supplier_price.propose",
                           status="pending_approval", service_account_id=sa.id, issued_by_subject="fl", target_id=price.id,
                           payload={"price": {"amount": "90", "currency": "KES"}}, result={},
                           received_at=datetime.now(timezone.utc) - timedelta(hours=2)))
        db.add(EcosystemCrosswalk(id=uuid.uuid4(), entity="material", erp_id=mat.id, erp_code="OLD-CODE", system="formulab",
                                  external_id=f"fl-{uuid.uuid4().hex}", status="active"))
        price.unit_price = 105                                           # the ERP price changed after FormuLab proposed
        await db.commit()
        rid = str(imp.recipe_id)
    async with company_db(world["A"]) as db:
        first = await run(db)
    assert first["open"] >= 3 and first["new_alarms"] >= 3
    async with client(world["qc"]) as c:
        assert [f["kind"] for f in await _findings(c, "price_proposal_conflict")] == ["price_proposal_conflict"]
        assert [f["kind"] for f in await _findings(c, "crosswalk_conflict")] == ["crosswalk_conflict"]
        assert any(f["detail"]["service_account"] for f in await _findings(c, "feed_lag"))
        assert await _findings(c, "formula_drift") == []                 # recipe still equals the release
        alarms = (await sql("SELECT count(*) FROM nc_notifications WHERE reference_type='reconciliation'"))[0][0]
        assert alarms >= 3
        async with company_db(world["A"]) as db:                         # a second run: same conditions, no second alarm
            again = await run(db)
        assert again["new_alarms"] == 0 and (await sql("SELECT count(*) FROM nc_notifications WHERE reference_type='reconciliation'"))[0][0] == alarms
        # somebody edits the released composition: FormuLab wins, so it is reported (and NOT repaired)
        async with company_db(world["A"]) as db:
            item = (await db.execute(select(RecipeItem).where(RecipeItem.recipe_id == uuid.UUID(rid)).limit(1))).scalar_one()
            item.quantity = 99
            await db.commit()
            await run(db)
        drift = await _findings(c, "formula_drift")
        assert len(drift) == 1 and drift[0]["detail"]["owner"] == "FormuLab" and drift[0]["record_id"] == rid
        assert (await sql("SELECT quantity FROM recipe_items WHERE id=:i", i=item.id))[0][0] == 99      # never auto-fixed
        # restore the content: the finding clears itself
        async with company_db(world["A"]) as db:
            (await db.get(RecipeItem, item.id)).quantity = 12.5 if str(item.line_no) == "1" else 87.5
            await db.commit()
            await run(db)
        assert await _findings(c, "formula_drift") == []
        ack = await _findings(c, "crosswalk_conflict")
        assert (await c.post(f"{R}/reconciliation/{ack[0]['id']}/acknowledge")).json()["status"] == "acknowledged"
        assert (await c.post(f"{R}/reconciliation/run")).status_code == 200
