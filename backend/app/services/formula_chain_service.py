"""M60 (INT-120/121/122): the FormuLab chain pieces that are not pilot or SDS: stability studies received from FormuLab (command
formula_release.stability_result) and their read model for the recipe / product."""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.ecosystem_contract import canonical_sha256, validate


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


async def apply_stability_result(db: AsyncSession, p: dict, service, user_id) -> str:
    """Store a REVIEWED stability study for an imported release. Idempotent per (release_id, study_id): the same content again
    returns the stored study; other content under the same id is refused. Never edits the release or its shelf life."""
    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.models.formula_chain import StabilityStudy
    validate("stability_study_result_payload", p)
    imp = (await db.execute(select(FormulaReleaseImport).where(FormulaReleaseImport.release_id == uuid.UUID(p["release_id"])))
           ).scalar_one_or_none()
    if imp is None:
        raise _err(422, "unknown_release", "No imported ERP release exists for this release id.")
    cond = {c["code"] for c in p["conditions"]}
    tps = {t["code"] for t in p["time_points"]}
    if any(r["condition_code"] not in cond or r["time_point_code"] not in tps for r in p["results"]):
        raise _err(422, "unknown_condition_or_time_point", "A result names a condition or time point the study does not define.")
    digest = canonical_sha256(p)
    prior = (await db.execute(select(StabilityStudy).where(StabilityStudy.release_id == imp.release_id,
                                                           StabilityStudy.study_id == p["study_id"]))).scalar_one_or_none()
    if prior is not None:
        if prior.payload_sha256 != digest:
            raise _err(409, "study_conflict", "This stability study id was already recorded with different content.")
        return str(prior.id)
    old = None
    if p.get("supersedes_study_id"):        # contract 1.8.0: a corrected study replaces an earlier one of the same release
        if p["supersedes_study_id"] == p["study_id"]:
            raise _err(422, "invalid_supersedes", "A study cannot supersede itself.")
        old = (await db.execute(select(StabilityStudy).where(StabilityStudy.release_id == imp.release_id,
                                                             StabilityStudy.study_id == p["supersedes_study_id"])
                                .with_for_update())).scalar_one_or_none()
        if old is None:
            raise _err(422, "unknown_study", "The superseded stability study was never recorded for this release.")
        if old.superseded_by_id is not None:
            raise _err(409, "study_already_superseded", "That stability study was already superseded by another one.")
    row = StabilityStudy(supersedes_study_id=p.get("supersedes_study_id"),release_id=imp.release_id, release_import_id=imp.id, study_id=p["study_id"], status=p["status"],
                         has_open_critical_failure=p["has_open_critical_failure"], failure_types=p.get("failure_types") or [],
                         reviewer=p["reviewer"], reviewed_at=p["reviewed_at"], conditions=p["conditions"], time_points=p["time_points"],
                         results=p["results"], conclusion=p.get("conclusion"),
                         shelf_life_justification=p.get("shelf_life_justification"), shelf_life_days=p.get("shelf_life_days"),
                         payload_sha256=digest)
    db.add(row)
    await db.flush()
    if old is not None:
        old.superseded_by_id = row.id
    if row.has_open_critical_failure:     # the QA people must see it before the release goes to production
        from app.services.notifications_service import notify_permission_holders
        await notify_permission_holders(
            db, "quality.approve", f"Stability study {row.study_id}: open critical failure",
            f"FormuLab reports an open critical stability failure for formula release {imp.formula_code} v{imp.version_number}.",
            reference_type="stability_study", reference_id=str(row.id), module="quality")
    return str(row.id)


def study_view(r) -> dict:
    return {"id": str(r.id), "release_id": str(r.release_id), "study_id": r.study_id, "status": r.status,
            "has_open_critical_failure": r.has_open_critical_failure, "failure_types": r.failure_types or [],
            "reviewer": r.reviewer, "reviewed_at": r.reviewed_at, "conditions": r.conditions, "time_points": r.time_points,
            "results": r.results, "conclusion": r.conclusion, "shelf_life_justification": r.shelf_life_justification,
            "shelf_life_days": r.shelf_life_days, "supersedes_study_id": r.supersedes_study_id,
            "superseded": r.superseded_by_id is not None}


async def studies_for_recipe(db: AsyncSession, recipe_id) -> list[dict]:
    from app.models.formula_chain import StabilityStudy
    from app.services.formula_import import imported_formula
    imp = await imported_formula(db, recipe_id)
    if imp is None:
        return []
    rows = (await db.execute(select(StabilityStudy).where(StabilityStudy.release_import_id == imp.id)
                             .order_by(StabilityStudy.reviewed_at.desc()))).scalars().all()
    return [study_view(r) for r in rows]


async def studies_for_product(db: AsyncSession, product_id) -> list[dict]:
    """Every release of the product, newest first, with its studies (visible on the product)."""
    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.models.formula_chain import StabilityStudy
    rows = (await db.execute(
        select(FormulaReleaseImport, StabilityStudy).join(StabilityStudy, StabilityStudy.release_import_id == FormulaReleaseImport.id)
        .where(FormulaReleaseImport.product_id == product_id).order_by(FormulaReleaseImport.imported_at.desc(),
                                                                        StabilityStudy.reviewed_at.desc()))).all()
    return [{**study_view(s), "formula_code": f.formula_code, "version_number": f.version_number} for f, s in rows]
