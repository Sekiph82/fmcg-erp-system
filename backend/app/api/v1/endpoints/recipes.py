from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional
import uuid

from app.db.session import get_db
from app.core.deps import require_permission
from app.crud import recipe as crud
from app.models.recipe import RecipeStatus
from app.schemas.recipe import (
    RecipeCreate, RecipeUpdate, RecipeRead, RecipeDetailRead,
    RecipeItemCreate, RecipeItemUpdate, RecipeItemRead,
    ProcessParameterCreate, ProcessParameterUpdate, ProcessParameterRead,
    RecipeDuplicateRequest,
    validate_recipe_update_window,
)
from app.schemas.master import MasterMergeRequest, MasterMergeResult
from app.api.v1.endpoints.master_lifecycle import deactivate_master, merge_master

from app.api.v1.endpoints.formula_chain import router as _chain_router  # M60

router = APIRouter()
router.include_router(_chain_router)   # M60: pilot batches, pilot gate, release decision

_FROZEN_BOM = ("APPROVED", "RELEASED")


async def _check_bom_link(db: AsyncSession, product_id, bom_id) -> None:
    """M57.S01.T002: a recipe may link only an exact immutable BOM version of its own product."""
    if bom_id is None:
        return
    from app.models.bom import AdvancedBOM
    bom = await db.get(AdvancedBOM, bom_id)
    if bom is None:
        raise HTTPException(404, "BOM not found")
    if getattr(bom.lifecycle, "value", bom.lifecycle) not in _FROZEN_BOM:
        raise HTTPException(409, detail={"code": "recipe_bom_not_frozen",
                                         "message": "Only an APPROVED or RELEASED BOM version can be linked to a recipe."})
    if bom.product_id != product_id:
        raise HTTPException(409, detail={"code": "recipe_bom_product_mismatch",
                                         "message": "The BOM belongs to a different product."})


def _assert_draft(recipe) -> None:
    if recipe.status != RecipeStatus.DRAFT:
        raise HTTPException(
            status_code=422,
            detail=f"Recipe is {recipe.status.value}. Only DRAFT recipes can be modified.",
        )


# ── Recipe Header ─────────────────────────────────────────────────────────────

@router.get("/", response_model=List[RecipeRead])
async def list_recipes(
    product_id: Optional[uuid.UUID] = None,
    status: Optional[RecipeStatus] = None,
    include_inactive: bool = Query(False),
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("recipe", "view")),
):
    recipes = await crud.list_recipes(db, product_id=product_id, status=status, skip=skip, limit=limit,
                                      include_inactive=include_inactive)
    result = []
    for r in recipes:
        read = RecipeRead.model_validate(r)
        if r.product:
            read.product_name = r.product.name
            read.product_sku = r.product.sku
        result.append(read)
    return result


@router.post("/", response_model=RecipeRead, status_code=201)
async def create_recipe(
    data: RecipeCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("recipe", "create")),
):
    await _check_bom_link(db, data.product_id, data.bom_id)
    obj = await crud.create_recipe(db, data, current_user.id)
    await db.commit()
    await db.refresh(obj)
    return RecipeRead.model_validate(obj)


@router.get("/formula-releases")
async def list_formula_releases(db: AsyncSession = Depends(get_db), current_user=Depends(require_permission("recipe", "view"))):
    """M57.S03.T005 staff review: FormuLab releases imported as DRAFT recipes (no composition here; that stays on the recipe,
    behind recipe.composition)."""
    from sqlalchemy import select

    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.models.master import Product
    from app.models.recipe import Recipe
    from app.models.user import User
    rows = (await db.execute(
        select(FormulaReleaseImport, Recipe, Product, User.full_name)
        .join(Recipe, Recipe.id == FormulaReleaseImport.recipe_id).join(Product, Product.id == FormulaReleaseImport.product_id)
        .join(User, User.id == FormulaReleaseImport.approver_user_id)
        .order_by(FormulaReleaseImport.imported_at.desc()).limit(200))).all()
    return [{"id": str(f.id), "release_id": str(f.release_id), "recipe_id": str(r.id), "recipe_code": f"{r.name} {r.version}",
             "recipe_status": getattr(r.status, "value", r.status), "product": {"sku": p.sku, "name": p.name},
             "formula_code": f.formula_code, "version_number": f.version_number, "content_sha256": f.content_sha256,
             "formulab_approver": who, "approved_at": f.approved_at.isoformat(), "released_at": f.released_at.isoformat(),
             "shelf_life_days": f.shelf_life_days, "approved_claims": f.approved_claims, "imported_at": f.imported_at.isoformat()}
            for f, r, p, who in rows]


@router.get("/{recipe_id}", response_model=RecipeDetailRead)
async def get_recipe(
    recipe_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("recipe", "view")),
):
    obj = await crud.get_recipe(db, recipe_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Recipe not found")

    from app.core.access_control import has_permission
    from app.services.formula_import import imported_formula
    restricted = await imported_formula(db, obj.id) is not None and not has_permission(current_user, "recipe.composition")
    detail = RecipeDetailRead.model_validate(obj)
    detail.composition_restricted = restricted
    if obj.product:
        detail.product_name = obj.product.name
        detail.product_sku = obj.product.sku

    detail.items = []
    for item in obj.items:
        item_read = RecipeItemRead.model_validate(item)
        if item.material:
            item_read.material_name = item.material.name
            item_read.material_code = item.material.code
        if restricted:   # M57.S03.T005 field-level secrecy of FormuLab composition
            item_read.quantity = item_read.loss_percentage = None
        detail.items.append(item_read)

    return detail


@router.patch("/{recipe_id}", response_model=RecipeRead)
async def update_recipe(
    recipe_id: uuid.UUID,
    data: RecipeUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("recipe", "edit")),
):
    if "is_active" in data.model_fields_set:
        raise HTTPException(422, "Use the governed deactivation action to change recipe activity.")
    obj = await crud.get_recipe(db, recipe_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_draft(obj)
    if data.bom_id is not None:
        await _check_bom_link(db, obj.product_id, data.bom_id)
    try:
        validate_recipe_update_window(
            obj.valid_from, obj.valid_to, data.model_dump(exclude_unset=True)
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    obj = await crud.update_recipe(db, obj, data)
    await db.commit()
    await db.refresh(obj)
    return RecipeRead.model_validate(obj)


# ── Delete recipe header ──────────────────────────────────────────────────────

@router.delete("/{recipe_id}", status_code=204)
async def delete_recipe(
    recipe_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("recipe", "delete")),
):
    from fastapi import Response
    obj = await crud.get_recipe(db, recipe_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_draft(obj)
    await deactivate_master(db, crud.Recipe, "recipe", recipe_id, current_user.id)
    return Response(status_code=204)


@router.post("/{recipe_id}/deactivate", response_model=RecipeRead)
async def deactivate_recipe(
    recipe_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("recipe", "delete")),
):
    obj = await crud.get_recipe(db, recipe_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_draft(obj)
    return await deactivate_master(db, crud.Recipe, "recipe", recipe_id, current_user.id)


@router.post("/{recipe_id}/merge", response_model=MasterMergeResult)
async def merge_recipe(
    recipe_id: uuid.UUID,
    body: MasterMergeRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("recipe", "delete")),
):
    source = await crud.get_recipe(db, recipe_id)
    survivor = await crud.get_recipe(db, body.survivor_id)
    if not source or not survivor:
        raise HTTPException(404, "Recipe or survivor not found")
    _assert_draft(source)
    if source.product_id != survivor.product_id:
        raise HTTPException(409, detail={"code": "recipe_product_mismatch", "message": "Recipes for different products cannot be merged."})
    return await merge_master(db, crud.Recipe, "recipe", recipe_id, body.survivor_id, current_user.id)


# ── Approval workflow ─────────────────────────────────────────────────────────

@router.post("/{recipe_id}/approve", response_model=RecipeRead)
async def approve_recipe(
    recipe_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("recipe", "approve")),
):
    obj = await crud.get_recipe(db, recipe_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Recipe not found")
    if obj.status != RecipeStatus.DRAFT:
        raise HTTPException(status_code=422, detail="Only DRAFT recipes can be approved.")
    if not obj.items:
        raise HTTPException(status_code=422, detail="Cannot approve a recipe with no items.")
    await _check_bom_link(db, obj.product_id, obj.bom_id)
    from app.services.formula_import import imported_formula
    imported = await imported_formula(db, obj.id)
    if imported is not None:   # M57.S03.T005: independent ERP production approval of a FormuLab release
        if imported.approver_user_id == current_user.id:
            raise HTTPException(403, detail={"code": "independent_approval_required",
                                             "message": "The FormuLab approver cannot also give the ERP production approval."})
        from app.services.ecosystem_identity import require_step_up
        require_step_up(request, current_user, "recipe.approve")
        from app.services import pilot_service   # M60 C4: a passed pilot (or a QA waiver) comes first
        await pilot_service.require_pilot(db, imported)
    obj = await crud.approve_recipe(db, obj, current_user.id)
    if imported is not None:
        await pilot_service.record_decision(db, imported, "approved", current_user)
    await db.commit()
    await db.refresh(obj)
    return RecipeRead.model_validate(obj)


@router.post("/{recipe_id}/obsolete", response_model=RecipeRead)
async def obsolete_recipe(
    recipe_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("recipe", "obsolete")),
):
    obj = await crud.get_recipe(db, recipe_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Recipe not found")
    if obj.status == RecipeStatus.OBSOLETE:
        raise HTTPException(status_code=422, detail="Recipe is already obsolete.")
    if not obj.is_active:
        raise HTTPException(status_code=409, detail="An inactive or merged recipe cannot be changed to obsolete.")
    obj.status = RecipeStatus.OBSOLETE
    obj = await deactivate_master(db, crud.Recipe, "recipe", recipe_id, current_user.id)
    return RecipeRead.model_validate(obj)


@router.post("/{recipe_id}/duplicate", response_model=RecipeRead, status_code=201)
async def duplicate_recipe(
    recipe_id: uuid.UUID,
    req: RecipeDuplicateRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("recipe", "create")),
):
    source = await crud.get_recipe(db, recipe_id)
    if not source:
        raise HTTPException(status_code=404, detail="Recipe not found")
    new_recipe = await crud.duplicate_recipe(
        db, source, req.new_version, req.new_name, current_user.id
    )
    await db.commit()
    await db.refresh(new_recipe)
    return RecipeRead.model_validate(new_recipe)


# ── Recipe Items ──────────────────────────────────────────────────────────────

@router.post("/{recipe_id}/items", response_model=RecipeItemRead, status_code=201)
async def add_recipe_item(
    recipe_id: uuid.UUID,
    data: RecipeItemCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("recipe", "edit")),
):
    recipe = await crud.get_recipe(db, recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_draft(recipe)
    obj = await crud.create_recipe_item(db, recipe_id, data)
    await db.commit()
    obj = await crud.get_recipe_item(db, obj.id)
    item_read = RecipeItemRead.model_validate(obj)
    if obj.material:
        item_read.material_name = obj.material.name
        item_read.material_code = obj.material.code
    return item_read


@router.patch("/{recipe_id}/items/{item_id}", response_model=RecipeItemRead)
async def update_recipe_item(
    recipe_id: uuid.UUID,
    item_id: uuid.UUID,
    data: RecipeItemUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("recipe", "edit")),
):
    recipe = await crud.get_recipe(db, recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_draft(recipe)
    item = await crud.get_recipe_item(db, item_id)
    if not item or item.recipe_id != recipe_id:
        raise HTTPException(status_code=404, detail="Recipe item not found")
    item = await crud.update_recipe_item(db, item, data)
    await db.commit()
    item = await crud.get_recipe_item(db, item.id)
    item_read = RecipeItemRead.model_validate(item)
    if item.material:
        item_read.material_name = item.material.name
        item_read.material_code = item.material.code
    return item_read


@router.delete("/{recipe_id}/items/{item_id}", status_code=204)
async def delete_recipe_item(
    recipe_id: uuid.UUID,
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("recipe", "delete")),
):
    recipe = await crud.get_recipe(db, recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_draft(recipe)
    item = await crud.get_recipe_item(db, item_id)
    if not item or item.recipe_id != recipe_id:
        raise HTTPException(status_code=404, detail="Recipe item not found")
    await crud.delete_recipe_item(db, item)
    await db.commit()


# ── Process Parameters ────────────────────────────────────────────────────────

@router.post("/{recipe_id}/process-parameters", response_model=ProcessParameterRead, status_code=201)
async def add_process_parameter(
    recipe_id: uuid.UUID,
    data: ProcessParameterCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("recipe", "edit")),
):
    recipe = await crud.get_recipe(db, recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_draft(recipe)
    obj = await crud.create_process_parameter(db, recipe_id, data)
    await db.commit()
    await db.refresh(obj)
    return ProcessParameterRead.model_validate(obj)


@router.patch("/{recipe_id}/process-parameters/{param_id}", response_model=ProcessParameterRead)
async def update_process_parameter(
    recipe_id: uuid.UUID,
    param_id: uuid.UUID,
    data: ProcessParameterUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("recipe", "edit")),
):
    recipe = await crud.get_recipe(db, recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_draft(recipe)
    param = await crud.get_process_parameter(db, param_id)
    if not param or param.recipe_id != recipe_id:
        raise HTTPException(status_code=404, detail="Process parameter not found")
    param = await crud.update_process_parameter(db, param, data)
    await db.commit()
    await db.refresh(param)
    return ProcessParameterRead.model_validate(param)


@router.delete("/{recipe_id}/process-parameters/{param_id}", status_code=204)
async def delete_process_parameter(
    recipe_id: uuid.UUID,
    param_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("recipe", "delete")),
):
    recipe = await crud.get_recipe(db, recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_draft(recipe)
    param = await crud.get_process_parameter(db, param_id)
    if not param or param.recipe_id != recipe_id:
        raise HTTPException(status_code=404, detail="Process parameter not found")
    await crud.delete_process_parameter(db, param)
    await db.commit()
