"""GS1 Barcode + Label Printing — API endpoints."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel as _BM
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permission
from app.db.session import get_db
from app.schemas.gs1 import (
    GS1CompanyConfigCreate, GS1CompanyConfigOut,
    ProductGS1ConfigCreate, ProductGS1ConfigUpdate, ProductGS1ConfigOut,
    BarcodeGenerateRequest, BarcodeGenerateResponse,
    GS1DecodeRequest, GS1DecodeResponse,
    LotBarcodeOut,
    SSCCGenerateRequest, SSCCPalletOut, SSCCAddLotRequest,
    LabelTemplateCreate, LabelTemplateUpdate, LabelTemplateOut,
    PrintJobCreate, PrintJobOut, LabelPrinterIn, LabelPrinterOut, PrintDispatchIn,
    GS1AIRecOut, GS1AIRecReview,
    GS1DashboardOut,
    LabelPrintHistoryOut, SSCCTrackingOut, PackagingHierarchyOut,
)
from app.models.gs1 import LabelPrinter
from app.services import gs1_service as svc

router = APIRouter()


# ── Dashboard ─────────────────────────────────────────────────────────────────

@router.get("/dashboard", response_model=GS1DashboardOut)
async def get_dashboard(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    return await svc.get_dashboard(db)


# ── Company Config ────────────────────────────────────────────────────────────

@router.post("/config", response_model=GS1CompanyConfigOut, status_code=201)
async def create_company_config(
    payload: GS1CompanyConfigCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "admin")),
):
    cfg = await svc.create_company_config(db, payload.model_dump())
    await db.commit()
    await db.refresh(cfg)
    return cfg


@router.get("/config", response_model=List[GS1CompanyConfigOut])
async def list_company_configs(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    return await svc.list_company_configs(db)


@router.get("/config/{cfg_id}", response_model=GS1CompanyConfigOut)
async def get_company_config(
    cfg_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    cfg = await svc.get_company_config(db, cfg_id)
    if not cfg:
        raise HTTPException(404, "Company config not found")
    return cfg


# ── Product GS1 Config ────────────────────────────────────────────────────────

@router.post("/products", response_model=ProductGS1ConfigOut, status_code=201)
async def create_product_config(
    payload: ProductGS1ConfigCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "create")),
):
    cfg = await svc.create_product_config(db, payload.model_dump())
    await db.commit()
    await db.refresh(cfg)
    return ProductGS1ConfigOut.model_validate({**{c.name: getattr(cfg, c.name) for c in cfg.__table__.columns}, "product_name": None})


@router.get("/products", response_model=List[ProductGS1ConfigOut])
async def list_product_configs(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    rows = await svc.list_product_configs(db)
    return [ProductGS1ConfigOut.model_validate(r) for r in rows]


@router.get("/products/{cfg_id}", response_model=ProductGS1ConfigOut)
async def get_product_config(
    cfg_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    cfg = await svc.get_product_config(db, cfg_id)
    if not cfg:
        raise HTTPException(404, "Product GS1 config not found")
    return ProductGS1ConfigOut.model_validate({**{c.name: getattr(cfg, c.name) for c in cfg.__table__.columns}, "product_name": None})


@router.patch("/products/{cfg_id}", response_model=ProductGS1ConfigOut)
async def update_product_config(
    cfg_id: uuid.UUID,
    payload: ProductGS1ConfigUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "edit")),
):
    cfg = await svc.update_product_config(db, cfg_id, payload.model_dump(exclude_none=True))
    if not cfg:
        raise HTTPException(404, "Product GS1 config not found")
    await db.commit()
    await db.refresh(cfg)
    return ProductGS1ConfigOut.model_validate({**{c.name: getattr(cfg, c.name) for c in cfg.__table__.columns}, "product_name": None})


@router.get("/products/by-product/{product_id}", response_model=ProductGS1ConfigOut)
async def get_config_by_product(
    product_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    cfg = await svc.get_product_config_by_product(db, product_id)
    if not cfg:
        raise HTTPException(404, "No GS1 config for this product")
    return ProductGS1ConfigOut.model_validate({**{c.name: getattr(cfg, c.name) for c in cfg.__table__.columns}, "product_name": None})


# ── Barcode Generation ────────────────────────────────────────────────────────

@router.post("/barcode/generate", response_model=BarcodeGenerateResponse)
async def generate_barcode(
    payload: BarcodeGenerateRequest,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "create")),
):
    gtin = payload.gtin
    product_config_id = None

    if not gtin and payload.product_id:
        cfg = await svc.get_product_config_by_product(db, payload.product_id)
        if cfg:
            gtin = cfg.gtin
            product_config_id = cfg.id
    elif payload.product_id:
        cfg = await svc.get_product_config_by_product(db, payload.product_id)
        if cfg:
            product_config_id = cfg.id

    if not gtin:
        raise HTTPException(400, "GTIN required — provide gtin or a product_id with GS1 config")

    result = await svc.generate_barcode(
        db,
        gtin=gtin,
        lot_number=payload.lot_number,
        expiry_date=payload.expiry_date,
        production_date=payload.production_date,
        serial_number=payload.serial_number,
        barcode_type=payload.barcode_type,
        lot_id=payload.lot_id,
        product_config_id=product_config_id,
        quantity=payload.quantity,
        packaging_level=payload.packaging_level,
        save_record=payload.save_record,
    )
    if payload.save_record and product_config_id:
        await db.commit()
    return BarcodeGenerateResponse.model_validate(result)


@router.get("/barcode", response_model=List[LotBarcodeOut])
async def list_barcodes(
    product_config_id: Optional[uuid.UUID] = None,
    lot_id: Optional[uuid.UUID] = None,
    limit: int = Query(50, le=200),
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    return await svc.list_lot_barcodes(db, product_config_id, lot_id, limit, offset)


@router.get("/barcode/{record_id}", response_model=LotBarcodeOut)
async def get_barcode(
    record_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    from sqlalchemy import select
    from app.models.gs1 import LotBarcodeRecord
    r = await db.execute(select(LotBarcodeRecord).where(LotBarcodeRecord.id == record_id))
    rec = r.scalar_one_or_none()
    if not rec:
        raise HTTPException(404, "Barcode record not found")
    return rec


# ── GS1 String Decode / Scan ──────────────────────────────────────────────────

@router.post("/scan/decode", response_model=GS1DecodeResponse)
async def decode_gs1(
    payload: GS1DecodeRequest,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    return GS1DecodeResponse.model_validate(
        await svc.decode_and_validate(db, payload.gs1_string)
    )


@router.get("/scan/decode")
async def decode_gs1_get(
    gs1_string: str = Query(...),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    return await svc.decode_and_validate(db, gs1_string)


# ── SSCC / Pallet ─────────────────────────────────────────────────────────────

@router.post("/sscc/generate", response_model=SSCCPalletOut, status_code=201)
async def generate_sscc(
    payload: SSCCGenerateRequest,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "create")),
):
    pallet = await svc.create_sscc_pallet(
        db,
        company_config_id=payload.company_config_id,
        pallet_id=payload.pallet_id,
        warehouse_location=payload.warehouse_location,
        notes=payload.notes,
    )
    await db.commit()
    await db.refresh(pallet)
    lot_count = await svc.get_sscc_lot_count(db, pallet.id)
    return SSCCPalletOut.model_validate(
        {**{c.name: getattr(pallet, c.name) for c in pallet.__table__.columns}, "lot_count": lot_count}
    )


@router.get("/sscc", response_model=List[SSCCPalletOut])
async def list_sscc_pallets(
    status: Optional[str] = None,
    limit: int = Query(50, le=200),
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    pallets = await svc.list_sscc_pallets(db, status, limit, offset)
    result = []
    for p in pallets:
        lc = await svc.get_sscc_lot_count(db, p.id)
        result.append(
            SSCCPalletOut.model_validate({**{c.name: getattr(p, c.name) for c in p.__table__.columns}, "lot_count": lc})
        )
    return result


@router.get("/sscc/{sscc_id}", response_model=SSCCPalletOut)
async def get_sscc_pallet(
    sscc_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    pallet = await svc.get_sscc_pallet(db, sscc_id)
    if not pallet:
        raise HTTPException(404, "SSCC pallet not found")
    lc = await svc.get_sscc_lot_count(db, pallet.id)
    return SSCCPalletOut.model_validate(
        {**{c.name: getattr(pallet, c.name) for c in pallet.__table__.columns}, "lot_count": lc}
    )


@router.post("/sscc/{sscc_id}/lots", status_code=201)
async def add_lot_to_sscc(
    sscc_id: uuid.UUID,
    payload: SSCCAddLotRequest,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "create")),
):
    link = await svc.add_lot_to_sscc(
        db, sscc_id, payload.lot_barcode_id, payload.quantity, payload.packaging_level
    )
    await db.commit()
    return {"id": str(link.id), "sscc_id": str(sscc_id), "lot_barcode_id": str(payload.lot_barcode_id)}


@router.patch("/sscc/{sscc_id}/status")
async def update_sscc_status(
    sscc_id: uuid.UUID,
    status: str = Query(...),
    shipment_reference: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "edit")),
):
    pallet = await svc.get_sscc_pallet(db, sscc_id)
    if not pallet:
        raise HTTPException(404, "SSCC pallet not found")
    pallet.status = status
    if shipment_reference:
        pallet.shipment_reference = shipment_reference
    await db.commit()
    return {"sscc_code": pallet.sscc_code, "status": status}


# ── Label Templates ───────────────────────────────────────────────────────────

@router.post("/labels/templates", response_model=LabelTemplateOut, status_code=201)
async def create_template(
    payload: LabelTemplateCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "create")),
):
    t = await svc.create_label_template(db, payload.model_dump())
    await db.commit()
    await db.refresh(t)
    return t


@router.get("/labels/templates", response_model=List[LabelTemplateOut])
async def list_templates(
    packaging_level: Optional[str] = None,
    active_only: bool = True,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    return await svc.list_label_templates(db, packaging_level, active_only)


@router.get("/labels/templates/{tmpl_id}", response_model=LabelTemplateOut)
async def get_template(
    tmpl_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    t = await svc.get_label_template(db, tmpl_id)
    if not t:
        raise HTTPException(404, "Label template not found")
    return t


@router.patch("/labels/templates/{tmpl_id}", response_model=LabelTemplateOut)
async def update_template(
    tmpl_id: uuid.UUID,
    payload: LabelTemplateUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "edit")),
):
    t = await svc.update_label_template(db, tmpl_id, payload.model_dump(exclude_none=True))
    if not t:
        raise HTTPException(404, "Label template not found")
    await db.commit()
    await db.refresh(t)
    return t


# ── Print Jobs ────────────────────────────────────────────────────────────────

@router.post("/labels/print", response_model=PrintJobOut, status_code=201)
async def create_print_job(
    payload: PrintJobCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gs1", "print")),
):
    data = payload.model_dump()
    override_reason = data.pop("kebs_override_reason", None)
    from sqlalchemy import select as _select
    from app.models.gs1 import LotBarcodeRecord, ProductGS1Config
    from app.services.kebs_compliance import enforce_or_override   # M60 INT-097: warn on a missing/expired KEBS permit
    lot_ids = [i.lot_barcode_id for i in payload.items if i.lot_barcode_id]
    product_ids = (await db.execute(_select(ProductGS1Config.product_id).join(
        LotBarcodeRecord, LotBarcodeRecord.product_config_id == ProductGS1Config.id).where(LotBarcodeRecord.id.in_(lot_ids)))).scalars().all() if lot_ids else []
    await enforce_or_override(db, current_user, product_ids, override_reason, "label_print_job", ",".join(str(i) for i in lot_ids[:5]))
    job = await svc.create_print_job(db, data)
    await db.commit()
    await db.refresh(job)
    return PrintJobOut.model_validate(
        {**{c.name: getattr(job, c.name) for c in job.__table__.columns}, "item_count": len(payload.items)}
    )


@router.get("/labels/print", response_model=List[PrintJobOut])
async def list_print_jobs(
    status: Optional[str] = None,
    limit: int = Query(50, le=200),
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    jobs = await svc.list_print_jobs(db, status, limit, offset)
    return [
        PrintJobOut.model_validate(
            {**{c.name: getattr(j, c.name) for c in j.__table__.columns}, "item_count": 0}
        )
        for j in jobs
    ]


@router.post("/labels/print/{job_id}/complete")
async def complete_print_job(
    job_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gs1", "print")),
):
    job = await svc.complete_print_job(db, job_id, current_user.username)
    if not job:
        raise HTTPException(404, "Print job not found")
    await db.commit()
    return {"job_no": job.job_no, "status": str(job.status)}


@router.post("/labels/print/{job_id}/dispatch", response_model=PrintJobOut)
async def dispatch_print_job(
    job_id: uuid.UUID,
    payload: PrintDispatchIn,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gs1", "print")),
):
    """Send the job's labels to a registered network printer (ZPL/TSPL over TCP)."""
    from app.services.label_printer_service import PrinterError

    try:
        job = await svc.dispatch_print_job(db, job_id, payload.printer_id, current_user.username)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except PrinterError as exc:
        await db.commit()  # keep the FAILED status and error for retry/audit
        raise HTTPException(502, str(exc))
    await db.commit()
    await db.refresh(job)
    return PrintJobOut.model_validate(
        {**{c.name: getattr(job, c.name) for c in job.__table__.columns}, "item_count": len(job.items)}
    )


# ── Network label printers ────────────────────────────────────────────────────

@router.get("/printers", response_model=List[LabelPrinterOut])
async def list_printers(db: AsyncSession = Depends(get_db), _=Depends(require_permission("gs1", "view"))):
    rows = (await db.execute(select(LabelPrinter).order_by(LabelPrinter.name))).scalars().all()
    return [LabelPrinterOut.model_validate(r) for r in rows]


async def _validated_printer_host(host: str) -> str:
    from app.services.label_printer_service import PrinterError, resolve_printer_addresses

    try:
        await resolve_printer_addresses(host)
    except PrinterError as exc:
        raise HTTPException(422, str(exc))
    return host.strip()


@router.post("/printers", response_model=LabelPrinterOut, status_code=201)
async def create_printer(payload: LabelPrinterIn, db: AsyncSession = Depends(get_db),
                         _=Depends(require_permission("gs1", "admin"))):
    data = payload.model_dump()
    data["host"] = await _validated_printer_host(payload.host)
    if (await db.execute(select(LabelPrinter).where(LabelPrinter.name == payload.name))).scalar_one_or_none():
        raise HTTPException(409, "A printer with this name already exists.")
    printer = LabelPrinter(**data)
    db.add(printer)
    await db.commit()
    await db.refresh(printer)
    return LabelPrinterOut.model_validate(printer)


@router.put("/printers/{printer_id}", response_model=LabelPrinterOut)
async def update_printer(printer_id: uuid.UUID, payload: LabelPrinterIn, db: AsyncSession = Depends(get_db),
                         _=Depends(require_permission("gs1", "admin"))):
    printer = await db.get(LabelPrinter, printer_id)
    if printer is None:
        raise HTTPException(404, "Printer not found")
    data = payload.model_dump()
    data["host"] = await _validated_printer_host(payload.host)
    for key, value in data.items():
        setattr(printer, key, value)
    await db.commit()
    await db.refresh(printer)
    return LabelPrinterOut.model_validate(printer)


@router.post("/printers/{printer_id}/test")
async def test_printer(printer_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                       _=Depends(require_permission("gs1", "print"))):
    """Print one test label (GS1-128 sample) to confirm connectivity, protocol and media size."""
    from app.services import label_printer_service as lp

    printer = await db.get(LabelPrinter, printer_id)
    if printer is None:
        raise HTTPException(404, "Printer not found")
    spec = lp.PrinterSpec(printer.protocol, printer.dpi, printer.label_width_mm, printer.label_height_mm)
    label = lp.LabelContent("(01)00000000000000(10)TEST", f"TEST {printer.name}", ("Printer test label",), 1)
    try:
        await lp.send_raw(printer.host, printer.port, lp.render(spec, [label]))
    except lp.PrinterError as exc:
        raise HTTPException(502, str(exc))
    return {"printer": printer.name, "status": "SENT"}


# ── AI Agents ─────────────────────────────────────────────────────────────────

@router.post("/ai/run-label-validator", status_code=201)
async def run_label_validator(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "admin")),
):
    recs = await svc.run_label_validator(db)
    await db.commit()
    return {"generated": len(recs)}


@router.post("/ai/run-packaging-optimizer", status_code=201)
async def run_packaging_optimizer(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "admin")),
):
    recs = await svc.run_packaging_optimizer(db)
    await db.commit()
    return {"generated": len(recs)}


@router.get("/ai/recommendations", response_model=List[GS1AIRecOut])
async def list_recommendations(
    agent_type: Optional[str] = None,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    return await svc.list_ai_recommendations(db, agent_type, status)


@router.patch("/ai/recommendations/{rec_id}", response_model=GS1AIRecOut)
async def review_recommendation(
    rec_id: uuid.UUID,
    payload: GS1AIRecReview,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gs1", "approve")),
):
    rec = await svc.review_ai_recommendation(db, rec_id, payload.status, payload.reviewed_by)
    if not rec:
        raise HTTPException(404, "Recommendation not found")
    await db.commit()
    await db.refresh(rec)
    return rec


# ── Reports ───────────────────────────────────────────────────────────────────

@router.get("/reports/print-history")
async def print_history(
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "report")),
):
    return await svc.get_print_history(db, limit)


@router.get("/reports/sscc-tracking")
async def sscc_tracking(
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "report")),
):
    return await svc.get_sscc_tracking_report(db, limit)


@router.get("/pack-hierarchy")
async def pack_hierarchy(
    mismatch_only: bool = False,
    limit: int = Query(500, ge=1, le=2000),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    """M57.S01.T021 (audit E13): the canonical pack hierarchy per product (GS1 configuration first, product fallback); with
    mismatch_only, products whose own carton quantity disagrees with their GS1 configuration (saving the config applies it)."""
    from sqlalchemy import text
    rows = (await db.execute(text(
        "SELECT * FROM v_product_pack_hierarchy WHERE (NOT :m OR mismatch) ORDER BY sku LIMIT :n"),
        {"m": mismatch_only, "n": limit})).mappings().all()
    return [dict(r) for r in rows]


@router.get("/reports/packaging-hierarchy")
async def packaging_hierarchy(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "report")),
):
    return await svc.get_packaging_hierarchy_report(db)


@router.get("/reports/barcode-usage")
async def barcode_usage(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "report")),
):
    from sqlalchemy import select, func
    from app.models.gs1 import LotBarcodeRecord, ProductGS1Config
    from app.models.master import Product
    q = (
        select(
            Product.name.label("product_name"),
            ProductGS1Config.gtin,
            ProductGS1Config.barcode_type,
            func.count(LotBarcodeRecord.id).label("total_generated"),
            func.count(LotBarcodeRecord.id).filter(LotBarcodeRecord.is_printed.is_(True)).label("total_printed"),
        )
        .join(ProductGS1Config, LotBarcodeRecord.product_config_id == ProductGS1Config.id)
        .join(Product, ProductGS1Config.product_id == Product.id)
        .group_by(Product.name, ProductGS1Config.gtin, ProductGS1Config.barcode_type)
        .order_by(Product.name)
    )
    r = await db.execute(q)
    return [dict(row._mapping) for row in r.all()]


# ── Dispatch Scan Validation ──────────────────────────────────────────────────

class DispatchScanIn(_BM):
    barcode: str
    shipment_ref: Optional[str] = None     # optional shipment reference for context
    expected_gtins: Optional[list] = None  # list of expected GTINs for the shipment


@router.post("/scan/dispatch-validate")
async def dispatch_validate(
    payload: DispatchScanIn,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    """
    Validate a barcode scan during dispatch.
    Decodes the barcode, looks up product from GTIN, returns validation result.
    Checks: known product, expected GTIN (if list provided), expiry date.
    """
    from app.services import barcode_resolver

    decoded = await svc.decode_and_validate(db, payload.barcode)
    resolved = await barcode_resolver.resolve(db, payload.barcode) or {}
    result = {
        "barcode": payload.barcode,
        "decoded": decoded,
        "shipment_ref": payload.shipment_ref,
        "status": "UNKNOWN",
        "warnings": [],
        "product_id": resolved.get("product_id"),
        "product_name": resolved.get("product_name"),
        "gtin": resolved.get("gtin") or decoded.get("gtin"),
        "lot_number": resolved.get("lot_number") or decoded.get("lot_number"),
        "expiry_date": resolved.get("expiry_date"),
        "sscc": resolved.get("sscc"),
        "contents": resolved.get("contents"),
    }
    if resolved.get("is_expired"):
        result["warnings"].append(f"EXPIRED: product expired {resolved.get('expiry_date')}")
    if resolved.get("is_quarantine"):
        result["warnings"].append(f"QUARANTINE: lot {resolved.get('lot_number')} is on hold")

    expected = {f for g in (payload.expected_gtins or []) for f in barcode_resolver.gtin_forms(str(g))}
    if resolved.get("type") == "SSCC":
        if resolved.get("sscc_id"):
            result["status"] = "VALID"
            gtins = {c["gtin"] for c in resolved.get("contents") or []}
            if expected and gtins and not gtins & expected:
                result["status"] = "NOT_EXPECTED"
                result["warnings"].append(f"Pallet {resolved['sscc']} holds none of the expected GTINs")
        else:
            result["status"] = "UNKNOWN_PRODUCT"
            result["warnings"].append(f"SSCC {resolved['sscc']} is not a pallet of this company")
    elif resolved.get("product_id"):
        gtin = result["gtin"]
        if expected and not (gtin and set(barcode_resolver.gtin_forms(gtin)) & expected):
            result["status"] = "NOT_EXPECTED"
            result["warnings"].append(f"{result['product_name']} is not in the expected list for this shipment")
        else:
            result["status"] = "VALID"
    elif result["gtin"]:
        result["status"] = "UNKNOWN_PRODUCT"
        result["warnings"].append(f"GTIN {result['gtin']} not found in product registry")
    else:
        result["status"] = "DECODE_FAILED"
        result["warnings"].append("Could not identify a product from this barcode")
    return result


@router.get("/gtin/lookup")
async def gtin_lookup(
    gtin: str = Query(..., description="14-digit GTIN"),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_permission("gs1", "view")),
):
    """Look up product details by GTIN."""
    from app.models.gs1 import ProductGS1Config
    r = await db.execute(
        select(ProductGS1Config).where(
            (ProductGS1Config.gtin == gtin) |
            (ProductGS1Config.carton_gtin == gtin) |
            (ProductGS1Config.pallet_gtin == gtin)
        )
    )
    cfg = r.scalar_one_or_none()
    if not cfg:
        raise HTTPException(404, f"GTIN {gtin} not found in registry")
    return {
        "gtin": cfg.gtin,
        "carton_gtin": cfg.carton_gtin,
        "pallet_gtin": cfg.pallet_gtin,
        "product_id": str(cfg.product_id) if cfg.product_id else None,
        "product_sku_code": cfg.product_sku_code,
        "barcode_type": cfg.barcode_type,
        "net_weight_g": float(cfg.net_weight_g) if cfg.net_weight_g else None,
        "net_volume_ml": float(cfg.net_volume_ml) if cfg.net_volume_ml else None,
    }
