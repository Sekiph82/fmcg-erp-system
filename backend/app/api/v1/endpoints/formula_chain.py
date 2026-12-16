"""M60 (INT-123 / INT-119): pilot batches of FormuLab releases, the pilot precondition and the release decision.
Mounted inside the recipes router (/api/v1/recipes/...)."""
from __future__ import annotations

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permission
from app.db.session import get_db
from app.services import pilot_service as pilot

router = APIRouter()


class MeasurementIn(BaseModel):
    attribute: str
    value: str
    unit: Optional[str] = None
    method: Optional[str] = None
    temperature_c: Optional[str] = None
    spindle: Optional[str] = None
    speed: Optional[str] = None
    spec_min: Optional[str] = None
    spec_max: Optional[str] = None
    in_spec: Optional[bool] = None


class PilotMeasurementsIn(BaseModel):
    measurements: List[MeasurementIn]
    scrap_qty: Optional[str] = None
    scrap_uom: Optional[str] = None
    scrap_reason: Optional[str] = None
    notes: Optional[str] = None


class PilotApproveIn(BaseModel):
    verdict: str
    notes: Optional[str] = None


class ReasonIn(BaseModel):
    reason: str


class PilotLimitsIn(BaseModel):
    max_mass_kg: str
    max_count_pcs: str


def _limits_view(lim: dict) -> dict:
    return {"max_mass_kg": format(lim["max_mass_kg"].normalize(), "f"), "max_count_pcs": format(lim["max_count_pcs"].normalize(), "f"),
            "is_default": lim["is_default"]}


@router.get("/pilot/limits")
async def get_pilot_limits(db: AsyncSession = Depends(get_db), user=Depends(require_permission("production", "view"))):
    """Largest pilot batch (kg, or pcs for count units) this company allows; defaults 250 kg / 2000 pcs."""
    return _limits_view(await pilot.get_limits(db))


@router.put("/pilot/limits")
async def put_pilot_limits(body: PilotLimitsIn, db: AsyncSession = Depends(get_db), user=Depends(require_permission("quality", "approve"))):
    out = _limits_view(await pilot.set_limits(db, user.id, body.max_mass_kg, body.max_count_pcs))
    await db.commit()
    return out


@router.put("/pilot/{order_id}/measurements")
async def put_measurements(order_id: uuid.UUID, body: PilotMeasurementsIn, db: AsyncSession = Depends(get_db),
                           user=Depends(require_permission("production", "edit"))):
    out = await pilot.record_measurements(db, order_id, [m.model_dump(exclude_none=True) for m in body.measurements], user.id,
                                          scrap_qty=body.scrap_qty, scrap_uom=body.scrap_uom, scrap_reason=body.scrap_reason,
                                          notes=body.notes)
    await db.commit()
    return out


@router.get("/pilot/{order_id}")
async def get_pilot(order_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(require_permission("production", "view"))):
    from app.models.formula_chain import PilotBatchResult
    order = await pilot._order(db, order_id)
    rec = await pilot._record(db, order, user.id, create=False)
    res = (await db.execute(select(PilotBatchResult).where(PilotBatchResult.production_order_id == order.id))).scalar_one_or_none()
    return {"record": pilot.view(rec) if rec else None, "result": pilot.result_view(res) if res else None}


@router.post("/pilot/{order_id}/approve")
async def approve_pilot(order_id: uuid.UUID, body: PilotApproveIn, db: AsyncSession = Depends(get_db),
                        user=Depends(require_permission("quality", "approve"))):
    out = await pilot.approve_pilot(db, order_id, body.verdict, user, notes=body.notes)
    await db.commit()
    return out


@router.get("/{recipe_id}/pilot-gate")
async def pilot_gate(recipe_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(require_permission("recipe", "view"))):
    imp = await pilot.release_import_of(db, recipe_id)
    if imp is None:
        raise HTTPException(404, "No imported FormuLab release for this recipe")
    return await pilot.gate_status(db, imp)


@router.post("/{recipe_id}/pilot-waiver")
async def pilot_waiver(recipe_id: uuid.UUID, body: ReasonIn, db: AsyncSession = Depends(get_db),
                       user=Depends(require_permission("quality", "approve"))):
    out = await pilot.waive_pilot(db, recipe_id, user, body.reason)
    await db.commit()
    return out


@router.post("/{recipe_id}/reject-release")
async def reject_release(recipe_id: uuid.UUID, body: ReasonIn, db: AsyncSession = Depends(get_db),
                         user=Depends(require_permission("recipe", "approve"))):
    """ERP rejects an imported FormuLab release (recipe goes OBSOLETE); FormuLab reads it as a formula_release_decision."""
    from app.crud import recipe as crud
    from app.models.recipe import RecipeStatus
    imp = await pilot.release_import_of(db, recipe_id)
    recipe = await crud.get_recipe(db, recipe_id)
    if imp is None or recipe is None:
        raise HTTPException(404, "No imported FormuLab release for this recipe")
    if recipe.status != RecipeStatus.DRAFT:
        raise HTTPException(409, "Only a DRAFT release recipe can be rejected")
    if len(body.reason.strip()) < 5:
        raise HTTPException(422, "A reason is required")
    await crud.obsolete_recipe(db, recipe)
    await pilot.record_decision(db, imp, "rejected", user, body.reason.strip())
    await db.commit()
    return {"release_id": str(imp.release_id), "status": "rejected"}


@router.get("/{recipe_id}/stability")
async def recipe_stability(recipe_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(require_permission("recipe", "view"))):
    """Reviewed stability studies FormuLab sent for this release (conditions, time points, results, conclusion)."""
    from app.services.formula_chain_service import studies_for_recipe
    return await studies_for_recipe(db, recipe_id)


@router.get("/product/{product_id}/stability")
async def product_stability(product_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(require_permission("recipe", "view"))):
    from app.services.formula_chain_service import studies_for_product
    return await studies_for_product(db, product_id)


# ── approved product claims (C3) ──────────────────────────────────────────────────────────────────────────────────

@router.get("/product/{product_id}/claims")
async def product_claims(product_id: uuid.UUID, include_withdrawn: bool = False, db: AsyncSession = Depends(get_db),
                         user=Depends(require_permission("recipe", "view"))):
    """The product's approved claims (same in every market): for the shop, sales sheets, catalogue, labels."""
    from app.models.product_claims import ProductClaim
    q = select(ProductClaim).where(ProductClaim.product_id == product_id).order_by(ProductClaim.claim_text)
    if not include_withdrawn:
        q = q.where(ProductClaim.status == "approved")
    return [{"claim": c.claim_text, "status": c.status, "detail": c.status_detail, "conditions": c.conditions or [],
             "version": c.version, "withdrawn_at": c.withdrawn_at} for c in (await db.execute(q)).scalars()]


@router.get("/claims/flags")
async def claim_flags(status: str = "open", db: AsyncSession = Depends(get_db), user=Depends(require_permission("marketing", "view"))):
    """For the brand manager: active uses of withdrawn claims and label-text update requests."""
    from app.models.product_claims import ClaimUseFlag
    rows = (await db.execute(select(ClaimUseFlag).where(ClaimUseFlag.status == status).order_by(ClaimUseFlag.created_at.desc()).limit(500))).scalars()
    return [{"id": str(f.id), "product_id": str(f.product_id), "claim": f.claim_key, "kind": f.kind, "surface": f.surface,
             "reference_type": f.reference_type, "reference_id": f.reference_id, "detail": f.detail, "status": f.status} for f in rows]


@router.post("/claims/flags/{flag_id}/resolve")
async def resolve_claim_flag(flag_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(require_permission("marketing", "approve"))):
    from datetime import datetime, timezone

    from app.models.product_claims import ClaimUseFlag
    f = await db.get(ClaimUseFlag, flag_id)
    if f is None:
        raise HTTPException(404, "Flag not found")
    f.status, f.resolved_at, f.resolved_by_id = "resolved", datetime.now(timezone.utc), user.id
    await db.commit()
    return {"id": str(f.id), "status": f.status}


# ── C5 reconciliation report ──────────────────────────────────────────────────────────────────────────────────────

@router.get("/reconciliation")
async def reconciliation_report(status: str = "open", db: AsyncSession = Depends(get_db), user=Depends(require_permission("integrations", "view"))):
    """Mismatches between the ERP and FormuLab (ERP wins prices / suppliers / stock; FormuLab wins formula content)."""
    from app.models.formula_chain import ReconciliationFinding
    q = select(ReconciliationFinding).order_by(ReconciliationFinding.first_seen_at.desc()).limit(500)
    if status != "all":
        q = q.where(ReconciliationFinding.status == status)
    return [{"id": str(f.id), "kind": f.kind, "record_type": f.record_type, "record_id": f.record_id, "detail": f.detail, "status": f.status,
             "first_seen_at": f.first_seen_at, "last_seen_at": f.last_seen_at, "alarmed_at": f.alarmed_at, "cleared_at": f.cleared_at}
            for f in (await db.execute(q)).scalars()]


@router.post("/reconciliation/run")
async def reconciliation_run(db: AsyncSession = Depends(get_db), user=Depends(require_permission("integrations", "edit"))):
    from app.services import formulab_reconciliation
    return await formulab_reconciliation.run(db)


@router.post("/reconciliation/{finding_id}/acknowledge")
async def reconciliation_ack(finding_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(require_permission("integrations", "edit"))):
    from datetime import datetime, timezone

    from app.models.formula_chain import ReconciliationFinding
    f = await db.get(ReconciliationFinding, finding_id)
    if f is None:
        raise HTTPException(404, "Finding not found")
    if f.status == "open":
        f.status, f.acknowledged_by_id, f.acknowledged_at = "acknowledged", user.id, datetime.now(timezone.utc)
        await db.commit()
    return {"id": str(f.id), "status": f.status}
