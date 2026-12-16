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
