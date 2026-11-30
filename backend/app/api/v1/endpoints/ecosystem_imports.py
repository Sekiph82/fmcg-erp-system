"""M57.S03 service-account endpoints for the FormuLab and PackLab servers (Bearer, client-credentials; no staff session).

Registered as an external realm: no cookie session applies; every route requires a service account with the route's scope, and
the request runs inside that account's company.
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.ecosystem_identity import require_service_scope

public = APIRouter()   # nothing is public here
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
