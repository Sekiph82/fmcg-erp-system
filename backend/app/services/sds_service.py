"""M60 (INT-120 / C1): versioned SDS documents for products and raw materials.

ERP needs only the FINAL SDS PDF. Used in: warehouse (lot / stock / picking views), shipping (dispatch + delivery documents list the
SDS of dangerous goods, or of everything on request) and comparison (supplier SDS vs our own record, revision dates). Every
revision is kept; a new revision of the same subject/source/language supersedes the previous current one."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.sds import SDS_REVIEW_YEARS, SDS_SOURCES, SdsRecord

REVIEW_WARN_DAYS = 60


class SdsError(ValueError):
    def __init__(self, msg: str, status: int = 422):
        super().__init__(msg)
        self.status = status


def _plus_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:      # 29 Feb
        return d.replace(year=d.year + years, day=28)


def out(r: SdsRecord, today: Optional[date] = None) -> dict:
    today = today or date.today()
    return {"id": str(r.id), "product_id": str(r.product_id) if r.product_id else None,
            "material_id": str(r.material_id) if r.material_id else None, "source": r.source,
            "supplier_id": str(r.supplier_id) if r.supplier_id else None, "language": r.language, "revision_no": r.revision_no,
            "revision_label": r.revision_label, "revision_date": r.revision_date, "review_due_date": r.review_due_date,
            "review_overdue": r.status == "current" and r.review_due_date < today,
            "status": r.status, "document_id": str(r.document_id) if r.document_id else None,
            "artifact_id": str(r.artifact_id) if r.artifact_id else None, "content_sha256": r.content_sha256,
            "file_name": r.file_name, "dangerous_goods": r.dangerous_goods, "un_number": r.un_number,
            "hazard_class": r.hazard_class, "sds_data": r.sds_data or {}, "note": r.note}


async def register_sds(db: AsyncSession, *, product_id=None, material_id=None, source: str, language: str = "en",
                       revision_date: date, review_due_date: Optional[date] = None, revision_label: Optional[str] = None,
                       document_id=None, artifact_id=None, content_sha256: Optional[str] = None, file_name: Optional[str] = None,
                       supplier_id=None, dangerous_goods: bool = False, un_number: Optional[str] = None,
                       hazard_class: Optional[str] = None, sds_data: Optional[dict] = None, note: Optional[str] = None,
                       formula_release_import_id=None, by_id=None, commit: bool = True) -> SdsRecord:
    from app.models.documents import Document
    from app.models.ecosystem_artifacts import EcosystemArtifact
    from app.models.master import Material, Product

    if source not in SDS_SOURCES:
        raise SdsError(f"source must be one of {', '.join(SDS_SOURCES)}")
    if (product_id is None) == (material_id is None):
        raise SdsError("give exactly one of product_id / material_id")
    if source == "formulab" and material_id is not None:
        raise SdsError("FormuLab supplies finished-product SDS only; raw-material SDS is ERP / supplier owned")
    if document_id is None and artifact_id is None:
        raise SdsError("the final SDS PDF is required (an uploaded document or a verified artifact)")
    if revision_date > date.today():
        raise SdsError("revision_date cannot be in the future")
    if (await db.get(Product, product_id) if product_id else await db.get(Material, material_id)) is None:
        raise SdsError("product / material not found", 404)
    if document_id is not None:
        doc = await db.get(Document, document_id)
        if doc is None:
            raise SdsError("document not found", 404)
        if doc.mime_type and doc.mime_type != "application/pdf":
            raise SdsError("the SDS file must be a PDF")
        file_name = file_name or doc.file_name
        content_sha256 = content_sha256 or doc.file_checksum_sha256
    if artifact_id is not None:
        art = await db.get(EcosystemArtifact, artifact_id)
        if art is None or art.status != "READY":
            raise SdsError("artifact not found or not uploaded yet", 404)
        file_name = file_name or art.file_name
        content_sha256 = content_sha256 or art.content_sha256

    subject = product_id or material_id
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"sds:{subject}:{source}:{language}"})
    cond = [SdsRecord.source == source, SdsRecord.language == language,
            (SdsRecord.product_id == product_id) if product_id else (SdsRecord.material_id == material_id)]
    if source == "supplier":
        cond.append(SdsRecord.supplier_id == supplier_id if supplier_id else SdsRecord.supplier_id.is_(None))
    prior = (await db.execute(select(SdsRecord).where(*cond).order_by(SdsRecord.revision_no.desc()))).scalars().all()
    current = next((p for p in prior if p.status == "current"), None)
    if current is not None and revision_date < current.revision_date:
        raise SdsError(f"a newer revision ({current.revision_date}) is already current; register older sheets as history by "
                       "dating them correctly", 409)
    if current is not None and content_sha256 and current.content_sha256 == content_sha256:
        raise SdsError("this exact SDS file is already the current revision", 409)
    row = SdsRecord(product_id=product_id, material_id=material_id, source=source, supplier_id=supplier_id, language=language,
                    revision_no=(prior[0].revision_no + 1) if prior else 1, revision_label=revision_label,
                    revision_date=revision_date, review_due_date=review_due_date or _plus_years(revision_date, SDS_REVIEW_YEARS),
                    status="current", supersedes_id=current.id if current else None, document_id=document_id,
                    artifact_id=artifact_id, content_sha256=content_sha256, file_name=file_name, dangerous_goods=dangerous_goods,
                    un_number=un_number, hazard_class=hazard_class, sds_data=sds_data, note=note,
                    formula_release_import_id=formula_release_import_id, created_by_id=by_id)
    if current is not None:
        current.status, current.superseded_at = "superseded", datetime.now(timezone.utc)
    db.add(row)
    if commit:
        await db.commit()
        await db.refresh(row)
    else:
        await db.flush()
    return row


async def list_sds(db: AsyncSession, *, product_id=None, material_id=None, history: bool = False) -> list[SdsRecord]:
    q = select(SdsRecord).where((SdsRecord.product_id == product_id) if product_id else (SdsRecord.material_id == material_id))
    if not history:
        q = q.where(SdsRecord.status == "current")
    return list((await db.execute(q.order_by(SdsRecord.source, SdsRecord.language, SdsRecord.revision_no.desc()))).scalars())


async def current_for_lot(db: AsyncSession, lot_id) -> dict:
    """Warehouse view (lot / stock / picking): the current SDS of the lot's material or product."""
    from app.models.inventory import Lot
    lot = await db.get(Lot, lot_id)
    if lot is None:
        raise SdsError("lot not found", 404)
    subj = {"product_id": lot.product_id} if lot.product_id else {"material_id": lot.material_id}
    rows = await list_sds(db, **subj)
    return {"lot_id": str(lot_id), "lot_number": lot.lot_number, "sds": [out(r) for r in rows],
            "missing": not rows, "dangerous_goods": any(r.dangerous_goods for r in rows)}


async def for_products(db: AsyncSession, product_ids, *, only_dangerous: bool) -> list[dict]:
    rows = (await db.execute(select(SdsRecord).where(SdsRecord.product_id.in_(list(product_ids)), SdsRecord.status == "current")
                             .order_by(SdsRecord.product_id, SdsRecord.language))).scalars().all()
    dg = {r.product_id for r in rows if r.dangerous_goods}
    return [out(r) for r in rows if (not only_dangerous) or r.product_id in dg]


async def for_shipment(db: AsyncSession, shipment_id, *, all_products: bool = False) -> dict:
    """Shipping: SDS to list on dispatch / delivery documents: dangerous goods always, every product on request."""
    from app.models.sales import ShipmentLine
    pids = [p for p in (await db.execute(select(ShipmentLine.product_id).where(ShipmentLine.shipment_id == shipment_id).distinct())).scalars()
            if p]
    if not pids:
        raise SdsError("shipment has no product lines", 404)
    items = await for_products(db, pids, only_dangerous=not all_products)
    have = {i["product_id"] for i in await for_products(db, pids, only_dangerous=False)}
    return {"shipment_id": str(shipment_id), "sds": items, "products_without_sds": [str(p) for p in pids if str(p) not in have]}


async def sds_note_for_shipment(db: AsyncSession, shipment_id) -> str:
    """One text block for the delivery note: the dangerous-goods SDS references (empty when there are none)."""
    try:
        data = await for_shipment(db, shipment_id)
    except SdsError:
        return ""
    if not data["sds"]:
        return ""
    return "Safety data sheets: " + "; ".join(
        f"{i['file_name'] or i['id']} (rev {i['revision_date']}, {i['language']})" for i in data["sds"])


_COMPARE_KEYS = ("product_name", "cas_numbers", "hazard_class", "un_number", "signal_word", "h_statements")


async def compare_material(db: AsyncSession, material_id, *, today: Optional[date] = None) -> dict:
    """Supplier SDS vs our own record of the material: revision dates, review state, and the data fields that differ."""
    today = today or date.today()
    rows = await list_sds(db, material_id=material_id)
    ours = [r for r in rows if r.source == "internal"]
    out_rows = []
    for sup in (r for r in rows if r.source == "supplier"):
        mine = next((o for o in ours if o.language == sup.language), None)
        diffs = []
        flags = []
        if mine is None:
            flags.append("no_internal_record")
        else:
            a, b = sup.sds_data or {}, mine.sds_data or {}
            for k in _COMPARE_KEYS:
                if k in a or k in b:
                    na, nb = a.get(k), b.get(k)
                    na = sorted(na) if isinstance(na, list) else na
                    nb = sorted(nb) if isinstance(nb, list) else nb
                    if na != nb:
                        diffs.append({"field": k, "supplier": a.get(k), "ours": b.get(k)})
            if (sup.un_number or None) != (mine.un_number or None) and not any(d["field"] == "un_number" for d in diffs):
                diffs.append({"field": "un_number", "supplier": sup.un_number, "ours": mine.un_number})
            if sup.revision_date > mine.revision_date:
                flags.append("supplier_revision_newer")
            elif sup.revision_date < mine.revision_date:
                flags.append("supplier_revision_older")
        if sup.review_due_date < today:
            flags.append("supplier_sds_review_overdue")
        if diffs:
            flags.append("data_mismatch")
        out_rows.append({"language": sup.language, "supplier_id": str(sup.supplier_id) if sup.supplier_id else None,
                         "supplier_revision_date": sup.revision_date, "our_revision_date": mine.revision_date if mine else None,
                         "revision_gap_days": (sup.revision_date - mine.revision_date).days if mine else None,
                         "supplier_review_due": sup.review_due_date, "differences": diffs, "flags": flags})
    return {"material_id": str(material_id), "comparisons": out_rows,
            "flags": (["no_supplier_sds"] if not any(r.source == "supplier" for r in rows) else [])
                     + (["no_internal_record"] if not ours else [])}


async def review_sweep(db: AsyncSession, today: Optional[date] = None) -> int:
    """Remind quality when a current SDS is within 60 days of its review date (or past it); once per record."""
    from app.services.notifications_service import notify_permission_holders
    today = today or date.today()
    rows = (await db.execute(select(SdsRecord).where(
        SdsRecord.status == "current", SdsRecord.review_notified_at.is_(None),
        SdsRecord.review_due_date <= today + timedelta(days=REVIEW_WARN_DAYS)))).scalars().all()
    for r in rows:
        r.review_notified_at = datetime.now(timezone.utc)
        what = "product" if r.product_id else "material"
        await notify_permission_holders(
            db, "quality.edit", f"SDS review {'overdue' if r.review_due_date < today else 'due'}: {r.file_name or r.id}",
            f"The {r.source} safety data sheet (rev {r.revision_date}, {r.language}) of a {what} is due for review on "
            f"{r.review_due_date}. Replace it with the reviewed revision.", reference_type="sds_review", reference_id=str(r.id),
            module="quality")
    await db.commit()
    return len(rows)
