"""M57.S03.T006 ERP release gate for packaging specifications imported from PackLab (staff side)."""
from __future__ import annotations

import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_module_access, require_permission
from app.db.session import get_db
from app.models.ecosystem_packaging import PackagingSpec
from app.services import packaging_import as svc
from app.services.ecosystem_identity import require_step_up

router = APIRouter()


class Measurement(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    value: str = Field(pattern=r"^-?\d+(\.\d+)?$")
    unit: str = Field(min_length=1, max_length=10)
    scale_state: str
    calibration_ref: str = Field(min_length=1, max_length=100)


class FirstArticleIn(BaseModel):
    reference: str = Field(min_length=1, max_length=100)     # QC inspection / first-article report number
    measurements: List[Measurement] = Field(min_length=1)


async def _spec(db: AsyncSession, spec_id: uuid.UUID) -> PackagingSpec:
    spec = await db.get(PackagingSpec, spec_id)
    if spec is None:
        raise HTTPException(404, detail="Packaging specification not found")
    return spec


@router.get("", dependencies=[Depends(require_module_access("quality"))])   # own-scope readers (auditor) too, as the page guard allows
async def list_specs(db: AsyncSession = Depends(get_db)):
    from app.models.master import Material
    rows = (await db.execute(select(PackagingSpec, Material.code, Material.name).join(Material, Material.id == PackagingSpec.material_id)
                             .order_by(PackagingSpec.imported_at.desc()).limit(200))).all()
    return [{**svc.out(s), "material": {"code": code, "name": name}} for s, code, name in rows]


@router.get("/artifacts/{artifact_id}/download-url", dependencies=[Depends(require_module_access("quality"))])
async def artifact_download_url(artifact_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """M57.S03.T007: a 5-minute signed download link for a stored engineering artifact (drawing, dieline, 3D model)."""
    from app.models.ecosystem_artifacts import EcosystemArtifact
    from app.services import ecosystem_artifacts as art
    a = await db.get(EcosystemArtifact, artifact_id)
    if a is None or a.status != "READY":
        raise HTTPException(404, detail="Artifact not found")
    url, exp = art.signed_url("download", a.id, int(art._cfg("ECOSYSTEM_DOWNLOAD_TTL_SECONDS", 300)))
    return {**art.out(a), "url": url, "expires_at": exp.isoformat()}


@router.get("/{spec_id}", dependencies=[Depends(require_module_access("quality"))])
async def get_spec(spec_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    from app.models.ecosystem_artifacts import EcosystemArtifact
    from app.models.master import Material
    s = await _spec(db, spec_id)
    m = await db.get(Material, s.material_id)
    digests = list(s.release_body.get("artifacts") or [])
    files = (await db.execute(select(EcosystemArtifact).where(EcosystemArtifact.content_sha256.in_(digests),
                                                              EcosystemArtifact.status == "READY"))).scalars().all() if digests else []
    from app.models.ecosystem_packaging import PackagingQcResult
    qc = (await db.execute(select(PackagingQcResult).where(PackagingQcResult.spec_id == s.id)
                           .order_by(PackagingQcResult.inspected_at.desc()))).scalars().all()
    return {**svc.out(s), "material": {"code": m.code, "name": m.name} if m else None, "dimensions": s.dimensions,
            "first_article": s.first_article,
            "qc_results": [{"id": str(q.id), "inspection_id": q.inspection_id, "inspected_at": q.inspected_at.isoformat(),
                            "verdict": q.verdict, "results": q.results} for q in qc],   # contract 1.3.0, read-only
            "artifacts": [{"id": str(a.id), "file_name": a.file_name, "kind": a.kind, "media_type": a.media_type} for a in files]}


@router.post("/{spec_id}/first-article")
async def first_article(spec_id: uuid.UUID, body: FirstArticleIn, db: AsyncSession = Depends(get_db),
                        user=Depends(require_permission("quality", "create"))):
    s = await _spec(db, spec_id)
    svc.record_first_article(s, [m.model_dump() for m in body.measurements], user.id, body.reference)
    await db.commit()
    return svc.out(s)


@router.post("/{spec_id}/approve")
async def approve_spec(spec_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                       user=Depends(require_permission("quality", "approve"))):
    s = await _spec(db, spec_id)
    require_step_up(request, user, "packaging_spec.approve")
    svc.approve(s, user.id)
    await db.commit()
    return svc.out(s)
