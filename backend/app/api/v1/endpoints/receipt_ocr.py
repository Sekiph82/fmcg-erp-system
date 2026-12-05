"""Receipt and supplier-invoice OCR (M56.S03.T001).

Prefix: /api/v1/receipt-ocr

POST /scan (multipart picture, kind RECEIPT|SUPPLIER_INVOICE) reads the picture with the configured OCR engine
(services/ocr_engine.py: RapidOCR by default, PaddleOCR on onnxruntime or an internal sidecar when activated), extracts fields
quoted from the OCR text (services/document_ocr_service.py) and stores a DRAFT. A person reviews it (POST /{id}/review);
nothing is posted from here. The former stub that invented values from the file name is gone.
Scans are company-scoped (row level security) and a user sees their own scans unless they hold finance.view.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission
from app.core.deps import get_current_user, get_db
from app.models.receipt_ocr import OCRStatus, ReceiptOCRRecord
from app.services import document_ocr_service as docs
from app.services import ocr_engine

router = APIRouter()


class LinkExpenseIn(BaseModel):
    expense_claim_id: str = Field(min_length=1, max_length=100)


class ReviewIn(BaseModel):
    fields: dict[str, str | None] = Field(default_factory=dict)
    line_items: Optional[list[dict]] = None


def _all(user) -> bool:
    return bool(getattr(user, "is_superuser", False)) or has_permission(user, "finance.view")


async def _get(db: AsyncSession, record_id: uuid.UUID, user) -> ReceiptOCRRecord:
    rec = (await db.execute(select(ReceiptOCRRecord).where(ReceiptOCRRecord.id == record_id))).scalar_one_or_none()
    if rec is None or (not _all(user) and rec.user_id != str(user.id)):
        raise HTTPException(404, "Receipt OCR record not found")
    return rec


def _out(r: ReceiptOCRRecord, full: bool = False) -> dict:
    d = {"id": str(r.id), "file_name": r.file_name, "doc_kind": r.doc_kind, "engine": r.engine,
         "extracted_vendor": r.extracted_vendor, "extracted_amount": float(r.extracted_amount) if r.extracted_amount is not None else None,
         "extracted_tax_amount": float(r.extracted_tax_amount) if r.extracted_tax_amount is not None else None,
         "extracted_date": r.extracted_date, "extracted_currency": r.extracted_currency, "confidence_score": r.confidence_score,
         "status": r.status, "review_status": r.review_status, "is_duplicate": r.is_duplicate,
         "linked_expense_claim_id": r.linked_expense_claim_id, "submitted_by": r.submitted_by,
         "created_at": r.created_at.isoformat() if r.created_at else ""}
    if full:
        d.update(fields=r.fields or {}, line_items=r.line_items or [], checks=r.checks or {}, rejected=r.rejected or [],
                 ocr_lines=r.ocr_lines or [], raw_extracted_text=r.raw_extracted_text, reviewed_fields=r.reviewed_fields,
                 reviewed_by=r.reviewed_by, reviewed_at=r.reviewed_at.isoformat() if r.reviewed_at else None,
                 processing_notes=r.processing_notes, duplicate_of_id=str(r.duplicate_of_id) if r.duplicate_of_id else None)
    return d


@router.get("/engine")
async def engine_status(_=Depends(get_current_user)):
    return ocr_engine.status()


@router.post("/scan", status_code=201)
async def scan(file: UploadFile = File(...), kind: Literal["RECEIPT", "SUPPLIER_INVOICE"] = Form("RECEIPT"),
               db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    data = await file.read(ocr_engine.MAX_IMAGE_BYTES + 1)
    try:
        rec = await docs.scan(db, user, data, kind, file.filename)
    except ocr_engine.OcrError as e:
        raise HTTPException(e.status, str(e))
    # duplicate: same vendor + total + date as an earlier scan of this company
    if rec.extracted_vendor and rec.extracted_amount is not None:
        h = hashlib.sha256(f"{rec.extracted_vendor.lower().strip()}|{rec.extracted_amount}|{rec.extracted_date or ''}".encode()).hexdigest()
        first = (await db.execute(select(ReceiptOCRRecord.id).where(ReceiptOCRRecord.duplicate_hash == h, ReceiptOCRRecord.id != rec.id,
                                                                  ReceiptOCRRecord.is_duplicate.is_(False)).limit(1))).scalar_one_or_none()
        rec.duplicate_hash, rec.is_duplicate, rec.duplicate_of_id = h, first is not None, first
    await db.commit()
    return _out(rec, full=True)


@router.get("/")
async def list_receipts(status: Optional[str] = None, review_status: Optional[str] = None, limit: int = Query(50, le=200),
                        db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    q = select(ReceiptOCRRecord)
    if not _all(user):
        q = q.where(ReceiptOCRRecord.user_id == str(user.id))
    if status:
        q = q.where(ReceiptOCRRecord.status == status)
    if review_status:
        q = q.where(ReceiptOCRRecord.review_status == review_status)
    rows = (await db.execute(q.order_by(desc(ReceiptOCRRecord.created_at)).limit(limit))).scalars().all()
    return [_out(r) for r in rows]


@router.get("/stats/summary")
async def ocr_stats(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    base = select(func.count()).select_from(ReceiptOCRRecord)
    if not _all(user):
        base = base.where(ReceiptOCRRecord.user_id == str(user.id))
    total = (await db.execute(base)).scalar() or 0
    drafts = (await db.execute(base.where(ReceiptOCRRecord.review_status == "DRAFT"))).scalar() or 0
    dups = (await db.execute(base.where(ReceiptOCRRecord.is_duplicate.is_(True)))).scalar() or 0
    linked = (await db.execute(base.where(ReceiptOCRRecord.status == OCRStatus.LINKED))).scalar() or 0
    return {"total_receipts": total, "drafts_to_review": drafts, "duplicates_caught": dups, "linked_to_expenses": linked}


@router.get("/{record_id}")
async def get_receipt(record_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    return _out(await _get(db, record_id, user), full=True)


@router.post("/{record_id}/review")
async def review(record_id: uuid.UUID, body: ReviewIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    rec = await _get(db, record_id, user)
    try:
        docs.reviewed(rec, user, {k: v for k, v in body.fields.items() if v is not None}, body.line_items)
    except ocr_engine.OcrError as e:
        raise HTTPException(e.status, str(e))
    await db.commit()
    return _out(rec, full=True)


@router.post("/{record_id}/link-expense")
async def link_to_expense(record_id: uuid.UUID, payload: LinkExpenseIn, db: AsyncSession = Depends(get_db),
                          user=Depends(get_current_user)):
    """Link a reviewed scan to an existing expense claim."""
    rec = await _get(db, record_id, user)
    if rec.review_status == "DRAFT":
        raise HTTPException(409, "Review the scanned values before linking them")
    rec.linked_expense_claim_id = payload.expense_claim_id
    rec.status = OCRStatus.LINKED
    rec.linked_at = datetime.utcnow()
    await db.commit()
    return {"record_id": str(record_id), "linked_to": payload.expense_claim_id, "status": "LINKED"}
