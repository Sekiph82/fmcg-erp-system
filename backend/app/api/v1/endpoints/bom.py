"""Advanced BOM / Formula / Packaging BOM — REST endpoints."""
from __future__ import annotations
import csv
import io
import ipaddress
from datetime import date
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.access_control import forbidden_detail, has_permission
from app.core.deps import require_permission
from app.crud import audit as audit_crud
from app.db.session import get_db
from app.models.audit_log import AuditEvent
from app.models.bom import (
    AdvancedBOM, AdvancedBOMLine, BOMSubstituteGroup, BOMSubstitute,
    BOMConversionProfile, BOMYieldConfig,
    BOMType, BOMLifecycle, BOMRecStatus,
)
from app.schemas.bom import (
    BOMCreate, BOMUpdate, BOMOut, BOMSummary,
    BOMLineCreate, BOMLineUpdate, BOMLineOut,
    SubstGroupCreate, SubstGroupOut,
    SubstituteCreate, SubstituteOut,
    SubstitutionRequestCreate, SubstitutionRequestOut, SubstitutionDecisionCreate, SubstitutionLineOption,
    ConversionProfileCreate, ConversionProfileOut, ConversionCalcResult,
    PackageComponentCalcResult,
    YieldConfigCreate, YieldConfigOut,
    ExplosionResult, ScalingRequest, ScalingResult,
    CostingResult, ComplianceSummary, VersionDiff,
    BOMAIRecOut, BOMAIRecAction,
    BOMDashboard,
)
from app.services import (
    bom_service as svc,
    bom_explosion_service as explode_svc,
    bom_scaling_service as scale_svc,
    bom_costing_service as cost_svc,
    bom_compliance_service as comp_svc,
    bom_ai_service as ai_svc,
)
from app.services.bom_explosion_service import BOMExplosionError
from app.services import bom_substitution_service as substitution_svc

router = APIRouter()


def _audit_client_ip(request: Request) -> Optional[str]:
    """Return only a validated socket peer address; forwarded headers are untrusted here."""
    host = request.client.host if request.client else None
    if not host:
        return None
    try:
        return ipaddress.ip_address(host).compressed
    except ValueError:
        return None


def _require_user_permission(user, action: str) -> None:
    if not has_permission(user, f"bom.{action}"):
        permission_code = f"bom.{action}"
        raise HTTPException(status_code=403, detail=forbidden_detail(f"Permission '{permission_code}' required"))


# ── Dashboard ──────────────────────────────────────────────────────────────────

@router.get("/dashboard", response_model=BOMDashboard)
async def get_dashboard(db: AsyncSession = Depends(get_db), _=Depends(require_permission("bom", "view"))):
    data = await svc.get_dashboard(db)
    return BOMDashboard(**data)


# ── BOM CRUD ───────────────────────────────────────────────────────────────────

@router.post("", response_model=BOMSummary, status_code=201)
async def create_bom(
    body: BOMCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("bom", "create")),
):
    bom = await svc.create_bom(db, body, current_user.id)
    await db.commit()
    await db.refresh(bom)
    return bom


@router.get("", response_model=List[BOMSummary])
async def list_boms(
    bom_type: Optional[BOMType] = None,
    lifecycle: Optional[BOMLifecycle] = None,
    product_id: Optional[UUID] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    return await svc.list_boms(db, bom_type, lifecycle, product_id)


@router.get("/{bom_id:uuid}", response_model=BOMOut)
async def get_bom(bom_id: UUID, db: AsyncSession = Depends(get_db), _=Depends(require_permission("bom", "view"))):
    bom = await svc.get_bom(db, bom_id)
    if not bom:
        raise HTTPException(404, "BOM not found")
    return bom


@router.patch("/{bom_id:uuid}", response_model=BOMSummary)
async def update_bom(
    bom_id: UUID,
    body: BOMUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "edit")),
):
    bom = await svc.get_bom(db, bom_id)
    if not bom:
        raise HTTPException(404, "BOM not found")
    updated = await svc.update_bom(db, bom, body)
    await db.commit()
    await db.refresh(updated)
    return updated


@router.post("/{bom_id:uuid}/clone", response_model=BOMSummary)
async def clone_bom(
    bom_id: UUID,
    new_version: str = Query(
        ...,
        min_length=1,
        max_length=20,
        description="Opaque version identifier for the cloned BOM (maximum 20 characters).",
    ),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("bom", "create")),
):
    bom = await svc.get_bom(db, bom_id)
    if not bom:
        raise HTTPException(404, "BOM not found")
    cloned = await svc.clone_bom(db, bom, new_version, current_user.id)
    await db.commit()
    await db.refresh(cloned)
    return cloned


@router.post("/{bom_id:uuid}/advance", response_model=BOMSummary)
async def advance_lifecycle(
    bom_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("bom", "view")),
):
    bom = await svc.get_bom(db, bom_id)
    if not bom:
        raise HTTPException(404, "BOM not found")
    if bom.lifecycle == BOMLifecycle.DRAFT:
        _require_user_permission(current_user, "edit")
    elif bom.lifecycle == BOMLifecycle.UNDER_REVIEW:
        _require_user_permission(current_user, "approve")
    elif bom.lifecycle == BOMLifecycle.APPROVED:
        _require_user_permission(current_user, "release")
    try:
        updated = await svc.advance_lifecycle(db, bom, current_user.id)
        await db.commit()
        await db.refresh(updated)
        return updated
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/{bom_id:uuid}/archive", response_model=BOMSummary)
async def archive_bom(
    bom_id: UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "archive")),
):
    bom = await svc.get_bom(db, bom_id)
    if not bom:
        raise HTTPException(404, "BOM not found")
    updated = await svc.archive_bom(db, bom)
    await db.commit()
    await db.refresh(updated)
    return updated


# ── BOM Lines ─────────────────────────────────────────────────────────────────

@router.post("/{bom_id:uuid}/lines", response_model=BOMLineOut, status_code=201)
async def add_line(
    bom_id: UUID,
    body: BOMLineCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "edit")),
):
    line = await svc.add_line(db, bom_id, body)
    await db.commit()
    await db.refresh(line)
    return line


@router.get("/{bom_id:uuid}/lines", response_model=List[BOMLineOut])
async def list_lines(bom_id: UUID, db: AsyncSession = Depends(get_db), _=Depends(require_permission("bom", "view"))):
    r = await db.execute(
        select(AdvancedBOMLine).where(AdvancedBOMLine.bom_id == bom_id).order_by(AdvancedBOMLine.line_no)
    )
    return r.scalars().all()


@router.patch("/lines/{line_id}", response_model=BOMLineOut)
async def update_line(
    line_id: UUID,
    body: BOMLineUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "edit")),
):
    line = await svc.get_line(db, line_id)
    if not line:
        raise HTTPException(404, "BOM line not found")
    updated = await svc.update_line(db, line, body)
    await db.commit()
    await db.refresh(updated)
    return updated


@router.delete("/lines/{line_id}", status_code=204)
async def delete_line(line_id: UUID, db: AsyncSession = Depends(get_db), _=Depends(require_permission("bom", "delete"))):
    line = await svc.get_line(db, line_id)
    if not line:
        raise HTTPException(404, "BOM line not found")
    await svc.delete_line(db, line)
    await db.commit()


# ── Explosion ─────────────────────────────────────────────────────────────────

@router.get("/{bom_id:uuid}/explode", response_model=ExplosionResult)
async def explode_bom(
    bom_id: UUID,
    target_qty: Optional[Decimal] = None,
    substitution_request_ids: Optional[List[UUID]] = Query(default=None),
    substitution_context_reference: Optional[str] = Query(default=None, max_length=120),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    try:
        return await explode_svc.explode_bom(
            db, bom_id, target_qty, substitution_request_ids, substitution_context_reference
        )
    except BOMExplosionError as e:
        raise HTTPException(422, str(e))
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── Batch Scaling ─────────────────────────────────────────────────────────────

@router.post("/{bom_id:uuid}/scale", response_model=ScalingResult)
async def scale_bom(
    bom_id: UUID,
    body: ScalingRequest,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    try:
        return await scale_svc.scale_bom(db, bom_id, body.target_qty, body.target_uom)
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── Costing ───────────────────────────────────────────────────────────────────

@router.get("/{bom_id:uuid}/costing", response_model=CostingResult)
async def get_costing(bom_id: UUID, db: AsyncSession = Depends(get_db), _=Depends(require_permission("bom", "cost"))):
    try:
        result = await cost_svc.compute_bom_cost(db, bom_id)
        await db.commit()
        return result
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── Version Comparison ────────────────────────────────────────────────────────

@router.get("/{bom_id:uuid}/compare/{other_id}")
async def compare_versions(
    bom_id: UUID,
    other_id: UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    return await cost_svc.compare_bom_versions(db, bom_id, other_id)


# ── Compliance Summary ────────────────────────────────────────────────────────

@router.get("/{bom_id:uuid}/compliance-summary", response_model=ComplianceSummary)
async def get_compliance_summary(
    bom_id: UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    try:
        result = await comp_svc.compute_compliance_summary(db, bom_id)
        await db.commit()
        return result
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── AI ─────────────────────────────────────────────────────────────────────────

@router.post("/{bom_id:uuid}/run-ai")
async def run_ai(bom_id: UUID, db: AsyncSession = Depends(get_db), _=Depends(require_permission("bom", "ai"))):
    result = await ai_svc.run_all_bom_ai(db, bom_id)
    await db.commit()
    return result


@router.get("/{bom_id:uuid}/ai-recommendations", response_model=List[BOMAIRecOut])
async def list_ai_recs(bom_id: UUID, db: AsyncSession = Depends(get_db), _=Depends(require_permission("bom", "view"))):
    return await svc.list_ai_recs(db, bom_id)


@router.post("/ai-recommendations/{rec_id}/action", response_model=BOMAIRecOut)
async def action_ai_rec(
    rec_id: UUID,
    body: BOMAIRecAction,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("bom", "ai")),
):
    try:
        rec = await svc.action_ai_rec(db, rec_id, body.status, current_user.id)
        await db.commit()
        await db.refresh(rec)
        return rec
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── Yield Configs ─────────────────────────────────────────────────────────────

@router.post("/{bom_id:uuid}/yield-configs", response_model=YieldConfigOut, status_code=201)
async def add_yield_config(
    bom_id: UUID,
    body: YieldConfigCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "edit")),
):
    yc = await svc.add_yield_config(db, bom_id, body)
    await db.commit()
    await db.refresh(yc)
    return yc


@router.get("/{bom_id:uuid}/yield-configs", response_model=List[YieldConfigOut])
async def list_yield_configs(bom_id: UUID, db: AsyncSession = Depends(get_db), _=Depends(require_permission("bom", "view"))):
    return await svc.list_yield_configs(db, bom_id)


# ── Substitute Groups ─────────────────────────────────────────────────────────

@router.post("/substitute-groups", response_model=SubstGroupOut, status_code=201)
async def create_substitute_group(
    body: SubstGroupCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "create")),
):
    from app.models.bom import SubstitutionPolicy
    sg = await svc.create_substitute_group(db, body.group_name, body.policy, body.notes)
    await db.commit()
    await db.refresh(sg, ["substitutes"])   # the response lists the substitutes: load them here (a lazy load in the serializer answered 500)
    return sg


@router.get("/substitute-groups", response_model=List[SubstGroupOut])
async def list_substitute_groups(db: AsyncSession = Depends(get_db), _=Depends(require_permission("bom", "view"))):
    return await svc.list_substitute_groups(db)


@router.post("/substitutes", response_model=SubstituteOut, status_code=201)
async def add_substitute(
    body: SubstituteCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "create")),
):
    sub = await svc.add_substitute(db, body)
    await db.commit()
    await db.refresh(sub)
    return sub


@router.post("/substitution-requests", response_model=SubstitutionRequestOut, status_code=201)
async def create_substitution_request(
    body: SubstitutionRequestCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("bom", "edit")),
):
    request = await substitution_svc.create_request(db, body, current_user)
    await db.commit()
    return request


@router.get("/substitute-groups/{group_id}/lines", response_model=List[SubstitutionLineOption])
async def list_substitution_group_lines(
    group_id: UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    return await substitution_svc.list_group_lines(db, group_id)


@router.get("/substitution-requests", response_model=List[SubstitutionRequestOut])
async def list_substitution_requests(
    status: Optional[str] = Query(default=None, pattern="^(PENDING|APPROVED|REJECTED)$"),
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    return await substitution_svc.list_requests(db, status=status, limit=limit)


@router.post("/substitution-requests/{request_id}/planner-decision", response_model=SubstitutionRequestOut)
async def decide_substitution_as_planner(
    request_id: UUID,
    body: SubstitutionDecisionCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("bom", "approve")),
):
    request = await substitution_svc.decide_request(
        db, request_id, approver_role="PLANNER", decision=body.decision,
        reason=body.reason, actor=current_user,
    )
    await db.commit()
    return request


@router.post("/substitution-requests/{request_id}/quality-decision", response_model=SubstitutionRequestOut)
async def decide_substitution_as_quality(
    request_id: UUID,
    body: SubstitutionDecisionCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("quality", "approve")),
):
    request = await substitution_svc.decide_request(
        db, request_id, approver_role="QUALITY", decision=body.decision,
        reason=body.reason, actor=current_user,
    )
    await db.commit()
    return request


# ── Conversion Profiles ───────────────────────────────────────────────────────

@router.post("/conversion-profiles", response_model=ConversionProfileOut, status_code=201)
async def create_conversion_profile(
    body: ConversionProfileCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("bom", "create")),
):
    profile = await svc.create_conversion_profile(db, body)
    await audit_crud.log_event(
        db,
        event_type=AuditEvent.CONVERSION_PROFILE_CREATED,
        actor_id=current_user.id,
        actor_email=current_user.email,
        actor_name=current_user.full_name,
        module="bom",
        target_type="conversion_profile",
        target_id=str(profile.id),
        target_name=profile.profile_name,
        after_value={
            "profile_code": profile.profile_code,
            "version_no": profile.version_no,
            "target_product_id": str(profile.target_product_id) if profile.target_product_id else None,
            "theoretical_conversion_ratio": str(profile.theoretical_conversion_ratio),
            "effective_from": profile.effective_from.isoformat() if profile.effective_from else None,
            "effective_to": profile.effective_to.isoformat() if profile.effective_to else None,
        },
        ip_address=_audit_client_ip(request),
    )
    await db.commit()
    await db.refresh(profile)
    return profile


@router.get("/conversion-profiles", response_model=List[ConversionProfileOut])
async def list_conversion_profiles(
    as_of_date: Optional[date] = Query(
        None,
        description="Optional inclusive effective-date filter; omitted returns all active profiles",
    ),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    return await svc.list_conversion_profiles(db, as_of_date)


@router.get("/conversion-profiles/export")
async def export_conversion_profiles(
    as_of_date: Optional[date] = Query(
        None,
        description="Optional inclusive effective-date filter; omitted exports all active profiles",
    ),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "export")),
):
    profiles = await svc.list_conversion_profiles(db, as_of_date)
    fieldnames = list(ConversionProfileCreate.model_fields)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for profile in profiles:
        writer.writerow({
            name: _safe_csv_cell(value.isoformat() if hasattr(value, "isoformat") else value)
            for name in fieldnames
            if (value := getattr(profile, name, None)) is not None
        })
    return Response(
        content=("\ufeff" + output.getvalue()).encode("utf-8"),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="conversion_profiles.csv"'},
    )


def _safe_csv_cell(value):
    if isinstance(value, str) and value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


@router.post("/conversion-profiles/{profile_id}/calculate", response_model=ConversionCalcResult)
async def calculate_conversion(
    profile_id: UUID,
    source_qty: Decimal = Query(..., gt=0),
    source_uom: Optional[str] = Query(
        None,
        description="Input UOM; linked source products normalize the quantity to their product UOM.",
    ),
    as_of_date: Optional[date] = Query(None, description="Defaults to today; effective bounds are inclusive"),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    try:
        return await scale_svc.calculate_conversion(
            db, profile_id, source_qty, source_uom, as_of_date
        )
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.get(
    "/conversion-profiles/{profile_id}/package-components",
    response_model=PackageComponentCalcResult,
)
async def calculate_package_components(
    profile_id: UUID,
    target_qty: Decimal = Query(..., gt=0, description="Requested quantity of the profile target SKU"),
    target_uom: Optional[str] = Query(None, description="Defaults to the target SKU UOM"),
    as_of_date: Optional[date] = Query(None, description="Defaults to today; effective bounds are inclusive"),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("bom", "view")),
):
    try:
        return await scale_svc.calculate_package_components(
            db, profile_id, target_qty, target_uom, as_of_date
        )
    except ValueError as e:
        raise HTTPException(404, str(e))
