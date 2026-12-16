"""Seed a disposable DB (already created from m66_tmpl and named in argv[1]) for the G7b UI trial. Writes cookie values to argv[2] (never printed)."""
import asyncio, json, os, sys, uuid
from datetime import date, datetime, timedelta, timezone
DBN, OUT, REPO = sys.argv[1], sys.argv[2], sys.argv[3]
os.environ["ECO_DB"] = "1"
os.environ["DATABASE_URL"] = f"postgresql+asyncpg://postgres@127.0.0.1:25432/{DBN}"
sys.path.insert(0, REPO + "/backend/tests"); sys.path.insert(0, REPO + "/backend")
import m60_g7_kit as K
from test_m60_g7_pilot_db import _release

async def main():
    w = await K._setup()
    x1 = await _release(w, "ui1")                       # DRAFT release, no peer: needs a pilot
    x2 = await _release(w, "ui2", approved_peer=True)   # same composition as an approved peer: waiver possible
    from app.models.formula_chain import ReconciliationFinding, StabilityStudy
    from app.models.product_claims import ClaimUseFlag, ProductClaim
    from app.models.inventory import Lot
    from app.models.master import Material, MaterialType, Product, ProductCategory
    from app.models.quality import QCTemplate  # noqa
    now = datetime.now(timezone.utc)
    async with K.company_db(w["A"]) as db:
        pid = uuid.UUID(x1["prod"])
        db.add_all([ProductClaim(product_id=pid, claim_key="kills 99.9% of germs", claim_text="Kills 99.9% of germs", status="approved", status_detail="supported_with_conditions", conditions=["on hard surfaces", "after 30 s contact"], version=2),
                    ProductClaim(product_id=pid, claim_key="gentle on hands", claim_text="Gentle on hands", status="approved", status_detail="supported", version=1),
                    ProductClaim(product_id=pid, claim_key="new improved scent", claim_text="New improved scent", status="withdrawn", status_detail="supported", version=3, withdrawn_at=now),
                    ClaimUseFlag(product_id=pid, claim_key="new improved scent", kind="withdrawn_use", surface="shop", reference_type="product", reference_id=x1["prod"], detail="Product text still contains the withdrawn claim: New improved scent"),
                    ClaimUseFlag(product_id=pid, claim_key="*", kind="label_text_update", surface="label", reference_type="product", reference_id=x1["prod"], detail="Claims changed: update the label text.")])
        db.add_all([ReconciliationFinding(ref=f"formula_drift:{uuid.uuid4()}", kind="formula_drift", record_type="recipe", record_id=x1["recipe"], detail={"rule": "Recipe lines differ from the FormuLab release (FormuLab wins formula content)"}, status="open", first_seen_at=now, last_seen_at=now),
                    ReconciliationFinding(ref=f"feed_lag:{uuid.uuid4()}", kind="feed_lag", record_type="service_account", record_id=str(uuid.uuid4()), detail={"rule": "FormuLab is 612 events behind the change feed"}, status="open", first_seen_at=now, last_seen_at=now)])
        m = Material(code=f"UI-RM-{w['s']}", name="POVU-RM surfactant", material_type=MaterialType.RAW)
        db.add(m); await db.flush()
        lot = Lot(lot_number=f"UI-LOT-{w['s']}", material_id=m.id); db.add(lot)
        await db.commit()
        lot_id, mat_id = str(lot.id), str(m.id)
    from test_m60_g7_chain_feed_db import _stab
    from app.services.formula_chain_service import apply_stability_result
    from types import SimpleNamespace
    async with K.company_db(w["A"]) as db:
        await apply_stability_result(db, _stab(x1["release_id"]), SimpleNamespace(company_id=w["A"], id=uuid.uuid4()), w["qc"])
        await db.commit()
    # a lot that is due for retest: CoA with a retest date in the past, then the sweep quarantines it
    from app.core.config import settings
    from app.core.security import create_access_token
    async with K.client(w["buyer"]) as c:
        r = await c.post(f"/api/v1/shelf-life/lots/{lot_id}/coa", json={"coa_number": "SUP-UI-1", "retest_date": (date.today() - timedelta(days=1)).isoformat(), "results": [{"attribute": "purity", "value": "98.6", "unit": "%", "spec_min": "98"}]})
        assert r.status_code == 201, r.text
        assert (await c.post("/api/v1/shelf-life/retest-sweep")).status_code == 200
    out = {"cookie": settings.AUTH_COOKIE_NAME, "ids": {**{k: str(v) for k, v in w.items()}, "x1": x1, "x2": x2, "lot": lot_id, "mat": mat_id, "lot_number": f"UI-LOT-{w['s']}", "mat_code": f"UI-RM-{w['s']}"}}
    for k in ("qa", "qc", "buyer"):
        out[k] = create_access_token(w[k], session_version=0)
    json.dump(out, open(OUT, "w"))
    print("seeded", w["s"])
asyncio.run(main())
