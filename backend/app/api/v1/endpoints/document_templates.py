"""M56.S01.T001 document templates and PDF rendering (pdfme sidecar through internal_client).

GET  /api/v1/document-templates                          document_templates.view
POST /api/v1/document-templates                          document_templates.manage   (new DRAFT version)
POST /api/v1/document-templates/{id}/approve             document_templates.approve  (not the drafter)
GET  /api/v1/document-templates/render/{doc_type}/{id}   the record's own right: sales.view (invoice, delivery note, POS receipt)
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission
from app.core.deps import get_current_user, require_permission
from app.core.provider_http import EgressBlocked
from app.db.session import get_db
from app.models.document_template import DocumentTemplate
from app.services import document_render_service as svc

router = APIRouter()
RECORD_RIGHT = {"SALES_INVOICE": ("sales", "view"), "DELIVERY_NOTE": ("sales", "view"), "POS_RECEIPT": ("sales", "view")}


class DraftIn(BaseModel):
    doc_type: str = Field(max_length=30)
    locale: str = Field(default="en", max_length=5)
    name: str = Field(min_length=1, max_length=120)
    template_json: dict
    sample_inputs: list[dict] | None = None


def _out(t: DocumentTemplate) -> dict:
    return {"id": str(t.id), "doc_type": t.doc_type, "locale": t.locale, "version": t.version, "status": t.status, "name": t.name,
            "created_by_id": str(t.created_by_id) if t.created_by_id else None,
            "approved_by_id": str(t.approved_by_id) if t.approved_by_id else None,
            "approved_at": t.approved_at.isoformat() if t.approved_at else None, "created_at": t.created_at.isoformat()}


def _fail(e: Exception) -> HTTPException:
    if isinstance(e, svc.TemplateError):
        return HTTPException(e.status, detail=str(e))
    return HTTPException(503, detail="The PDF renderer is not available")


@router.get("", dependencies=[Depends(require_permission("document_templates", "view"))])
async def list_templates(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(DocumentTemplate).order_by(DocumentTemplate.doc_type, DocumentTemplate.locale,
                                                                DocumentTemplate.version.desc()).limit(500))).scalars().all()
    return [_out(t) for t in rows]


@router.post("", status_code=201)
async def create_template(body: DraftIn, db: AsyncSession = Depends(get_db),
                          user=Depends(require_permission("document_templates", "manage"))):
    try:
        row = await svc.create_draft(db, user, body.doc_type, body.locale, body.name, body.template_json, body.sample_inputs)
    except (svc.TemplateError, EgressBlocked) as e:
        raise _fail(e)
    await db.commit()
    return _out(row)


@router.post("/{template_id}/approve")
async def approve_template(template_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                           user=Depends(require_permission("document_templates", "approve"))):
    try:
        row = await svc.approve(db, user, template_id)
    except (svc.TemplateError, EgressBlocked) as e:
        raise _fail(e)
    await db.commit()
    return _out(row)


@router.get("/render/{doc_type}/{record_id}")
async def render(doc_type: str, record_id: uuid.UUID, locale: str = "en", db: AsyncSession = Depends(get_db),
                 user=Depends(get_current_user)):
    right = RECORD_RIGHT.get(doc_type)
    if right is None:
        raise HTTPException(422, detail=f"{doc_type} cannot be rendered yet")
    module, action = right
    if not has_permission(user, f"{module}.{action}"):
        raise HTTPException(403, detail=f"Permission '{module}.{action}' required")
    try:
        pdf = await svc.render_record(db, doc_type, record_id, locale)
    except (svc.TemplateError, EgressBlocked) as e:
        raise _fail(e)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{doc_type.lower()}-{record_id}.pdf"', "Cache-Control": "no-store"})
