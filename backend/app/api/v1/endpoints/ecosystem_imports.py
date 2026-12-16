"""M57.S03 service-account endpoints for the FormuLab and PackLab servers (Bearer, client-credentials; no staff session).

Registered as an external realm: no cookie session applies; every route requires a service account with the route's scope, and
the request runs inside that account's company.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.ecosystem_identity import require_service_scope

public = APIRouter()   # only the signed artifact upload/download links (the HMAC link is the credential)
router = APIRouter()


@router.post("/formula-releases", status_code=201)
async def import_formula_release(response: Response, doc: dict = Body(...), db: AsyncSession = Depends(get_db),
                                 p=Depends(require_service_scope("formula_release.import"))):
    """M57.S03.T005: approved FormuLab release -> DRAFT recipe (independent ERP approval follows). Idempotent on release_id."""
    from app.services.formula_import import import_release
    out, created = await import_release(db, doc, p.service)
    await db.commit()
    if not created:
        response.status_code = 200
    return out


@router.post("/packaging-releases", status_code=201)
async def import_packaging_release(response: Response, doc: dict = Body(...), db: AsyncSession = Depends(get_db),
                                   p=Depends(require_service_scope("packaging_release.import"))):
    """M57.S03.T006: validated PackLab release -> DRAFT ERP packaging specification. Idempotent on release_id."""
    from app.services.packaging_import import import_release
    out, created = await import_release(db, doc, p.service)
    await db.commit()
    if not created:
        response.status_code = 200
    return out


@router.post("/artifacts/upload-requests", status_code=201)
async def artifact_upload_request(doc: dict = Body(...), db: AsyncSession = Depends(get_db),
                                  p=Depends(require_service_scope("artifacts.write"))):
    """M57.S03.T007: contract artifact_upload_request -> artifact_upload_grant (single-use signed URL, or already_stored)."""
    from app.services.ecosystem_artifacts import request_upload
    grant = await request_upload(db, doc, p.service)
    await db.commit()
    return grant


@public.put("/artifacts/upload/{artifact_id}")
async def artifact_upload(artifact_id: uuid.UUID, request: Request, exp: str = "", sig: str = "", db: AsyncSession = Depends(get_db)):
    """M57.S03.T007: the bytes for a granted artifact; exact size, SHA-256 and type are checked before it is stored.
    Contract 1.2.x artifact_upload_grant: a short-lived signed single-use link. The HMAC link is the credential (the grant itself
    needs a service token with artifacts.write), so the client sends no bearer here, as with any presigned storage URL."""
    from app.services import ecosystem_artifacts as art
    art.check_signature("upload", artifact_id, exp, sig)
    if request.headers.get("content-range"):            # M60 INT-126: resumable chunk (see docs/PACKLAB_ARTIFACT_UPLOAD.md)
        from fastapi.responses import JSONResponse
        body, done = await art.receive_chunk(db, artifact_id, request.headers["content-range"], request.stream())
        await db.commit()
        return JSONResponse(body, status_code=200 if done else 202, headers={"Upload-Offset": str(body.get("received_bytes", body["byte_size"]))})
    out = await art.receive_upload(db, artifact_id, request.stream())
    await db.commit()
    return out


@public.get("/artifacts/upload/{artifact_id}")
async def artifact_upload_status(artifact_id: uuid.UUID, response: Response, exp: str = "", sig: str = "", db: AsyncSession = Depends(get_db)):
    """M60 INT-126: how many bytes of a chunked upload the ERP holds (resume from `received_bytes`)."""
    from app.services import ecosystem_artifacts as art
    art.check_signature("upload", artifact_id, exp, sig)
    st = await art.upload_status(db, artifact_id)
    response.headers["Upload-Offset"] = str(st["received_bytes"])
    return st


@public.post("/artifacts/upload/{artifact_id}/complete")
async def artifact_upload_complete(artifact_id: uuid.UUID, exp: str = "", sig: str = "", db: AsyncSession = Depends(get_db)):
    """M60 INT-126: verify and store a chunked upload whose bytes are all received (the last chunk already does this)."""
    from app.services import ecosystem_artifacts as art
    art.check_signature("upload", artifact_id, exp, sig)
    out = await art.complete_chunked(db, artifact_id)
    await db.commit()
    return out


@public.get("/artifacts/download/{artifact_id}")
async def artifact_download(artifact_id: uuid.UUID, exp: str = "", sig: str = "", db: AsyncSession = Depends(get_db)):
    """M57.S03.T007: short-lived signed download (issued to signed-in staff by /packaging-specs/artifacts/{id}/download-url).
    Always an attachment, never rendered by the ERP origin."""
    from fastapi.responses import FileResponse

    from app.models.ecosystem_artifacts import EcosystemArtifact
    from app.services import ecosystem_artifacts as art
    art.check_signature("download", artifact_id, exp, sig)
    a = await db.get(EcosystemArtifact, artifact_id)
    if a is None:
        raise HTTPException(404, detail="Artifact not found")
    return FileResponse(art.path_of(a), media_type=a.media_type, filename=a.file_name, content_disposition_type="attachment",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                                 "Content-Security-Policy": "default-src 'none'; sandbox"})
