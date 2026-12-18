"""
Integration API endpoints.
All external system interactions go through this router.
"""
from __future__ import annotations

import uuid
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status, Request
from app.core import rate_limit as rl
from app.core.callback_security import verify_mpesa_callback
from pydantic import BaseModel, Field
from sqlalchemy import Integer, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db, get_current_user, require_permission
from app.core.config import settings
from app.core.integration_capabilities import (
    can_execute_in_environment,
    get_integration_capability,
    effective_capability_status,
    list_integration_capabilities,
    production_block_reason,
)
from app.models.integrations import (
    IntegrationConfig, IntegrationLog, IntegrationMpesaTransaction,
    IntegrationProvider, IntegrationLogStatus, BarcodeLabel,
    EcommerceOrderMapping, MachineEvent,
    ConnectorRegistry, ConnectorStatus, PluginInstallStatus, PluginLifecycleAction,
    PluginInstallation,
)
from app.schemas.integrations import (
    IntegrationConfigCreate, IntegrationConfigUpdate, IntegrationConfigRead,
    ProviderStatusRow,
    IntegrationLogRead,
    MpesaInitiateRequest, MpesaTransactionRead, MpesaCallbackPayload, MpesaStatusResponse,
    BarcodeGenerateRequest, BarcodeGenerateResponse, BarcodeScanRequest, BarcodeScanResult,
    BarcodeLabelRead, PrintRequest, PrintResponse,
    EcommerceImportRequest, EcommerceImportResult, EcommerceOrderMappingRead, InventorySyncResult,
    MachineEventCreate, MachineEventRead, MachineStatusRow,
    MarketplaceConnectorRead, PluginInstallRequest, PluginConfigUpdate,
    PluginInstallationRead, PluginLifecycleEventRead,
)
from app.services import integration_service as svc
from app.services import mpesa_daraja_service as mpesa_svc
from app.services import barcode_service as barcode_svc
from app.services import ecommerce_service as ecomm_svc
from app.services import iot_service as iot_svc

from app.core.secret_masking import mask_json_text, mask_text

router = APIRouter()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _cfg_read(cfg: IntegrationConfig) -> IntegrationConfigRead:
    return IntegrationConfigRead(
        id=str(cfg.id),
        provider=cfg.provider,
        name=cfg.name,
        environment=cfg.environment,
        is_active=cfg.is_active,
        webhook_url=cfg.webhook_url,
        status=cfg.status,
        last_tested_at=cfg.last_tested_at,
        notes=cfg.notes,
        created_at=cfg.created_at,
    )


def _tx_read(tx: IntegrationMpesaTransaction) -> MpesaTransactionRead:
    return MpesaTransactionRead(
        id=str(tx.id),
        phone_number=tx.phone_number,
        amount=float(tx.amount),
        currency=tx.currency,
        merchant_reference=tx.merchant_reference,
        checkout_request_id=tx.checkout_request_id,
        mpesa_receipt_number=tx.mpesa_receipt_number,
        related_entity_type=tx.related_entity_type,
        related_entity_id=str(tx.related_entity_id) if tx.related_entity_id else None,
        status=tx.status,
        error_message=tx.error_message,
        result_code=tx.result_code,
        result_description=tx.result_description,
        retry_count=tx.retry_count,
        created_at=tx.created_at,
        updated_at=tx.updated_at,
    )


def _log_read(log: IntegrationLog, include_payloads: bool = False) -> IntegrationLogRead:
    return IntegrationLogRead(
        id=str(log.id),
        provider=log.provider,
        integration_type=log.integration_type,
        endpoint=mask_text(log.endpoint),
        status=log.status,
        error_message=mask_text(log.error_message),
        retry_count=log.retry_count,
        duration_ms=log.duration_ms,
        reference=log.reference,
        idempotency_key=log.idempotency_key,
        created_at=log.created_at,
        request_payload=mask_json_text(log.request_payload) if include_payloads else None,
        response_payload=mask_json_text(log.response_payload) if include_payloads else None,
    )


def _label_read(label: BarcodeLabel, svg: Optional[str] = None) -> BarcodeLabelRead:
    return BarcodeLabelRead(
        id=str(label.id),
        entity_type=label.entity_type,
        entity_id=str(label.entity_id),
        entity_name=label.entity_name,
        barcode_value=label.barcode_value,
        barcode_format=label.barcode_format,
        label_template=label.label_template,
        print_count=label.print_count,
        last_printed_at=label.last_printed_at,
        created_at=label.created_at,
    )


def _capability_read(capability) -> dict:
    data = capability.to_dict()
    data["effective_status"] = effective_capability_status(capability).value
    data["can_execute_in_development"] = can_execute_in_environment(
        capability,
        environment="development",
    )
    data["can_execute_in_production"] = can_execute_in_environment(
        capability,
        environment="production",
    )
    data["production_blocked_reason"] = production_block_reason(capability)
    return data


# ═══════════════════════════════════════════════════════════════════════════════
# INTEGRATION CONFIG
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/configs", response_model=List[IntegrationConfigRead],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def list_configs(
    db: AsyncSession = Depends(get_db),
):
    configs = await svc.list_configs(db)
    return [_cfg_read(c) for c in configs]


@router.post("/configs", response_model=IntegrationConfigRead, status_code=201,
             dependencies=[Depends(require_permission("integrations", "edit"))])
async def create_config(
    body: IntegrationConfigCreate,
    db: AsyncSession = Depends(get_db),
):
    cfg = await svc.create_config(db, body.model_dump())
    await db.commit()
    cfg = (await db.execute(select(IntegrationConfig).where(IntegrationConfig.id == cfg.id))).scalar_one()
    return _cfg_read(cfg)


@router.patch("/configs/{config_id}", response_model=IntegrationConfigRead,
              dependencies=[Depends(require_permission("integrations", "edit"))])
async def update_config(
    config_id: uuid.UUID,
    body: IntegrationConfigUpdate,
    db: AsyncSession = Depends(get_db),
):
    cfg = (await db.execute(select(IntegrationConfig).where(IntegrationConfig.id == config_id))).scalar_one_or_none()
    if not cfg:
        raise HTTPException(404, "Config not found")
    cfg = await svc.update_config(db, cfg, body.model_dump(exclude_none=True))
    await db.commit()
    return _cfg_read(cfg)


@router.get("/providers", response_model=List[ProviderStatusRow],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def provider_summary(
    db: AsyncSession = Depends(get_db),
):
    """Dashboard overview — status + recent stats for all providers."""
    rows: List[ProviderStatusRow] = []
    configs = await svc.list_configs(db)
    cfg_by_provider = {c.provider: c for c in configs}

    for provider in IntegrationProvider:
        cfg = cfg_by_provider.get(provider)
        stats = await svc.get_provider_stats(db, provider, hours=24)
        rows.append(ProviderStatusRow(
            provider=provider,
            name=cfg.name if cfg else provider.value,
            status=cfg.status if cfg else "INACTIVE",
            environment=cfg.environment if cfg else "—",
            is_active=cfg.is_active if cfg else False,
            last_tested_at=cfg.last_tested_at if cfg else None,
            recent_success=stats["success"],
            recent_failures=stats["failed"],
        ))
    return rows


@router.get("/capabilities", dependencies=[Depends(require_permission("integrations", "view"))])
async def integration_capabilities():
    """Return source-owned provider capability status without exposing secrets."""
    return [_capability_read(capability) for capability in list_integration_capabilities()]


# ═══════════════════════════════════════════════════════════════════════════════
# INTEGRATION LOGS
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/logs", response_model=List[IntegrationLogRead],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def list_logs(
    provider: Optional[IntegrationProvider] = None,
    status: Optional[IntegrationLogStatus] = None,
    limit: int = Query(100, le=500),
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
):
    logs = await svc.list_logs(db, provider=provider, status=status, limit=limit, offset=offset)
    return [_log_read(log) for log in logs]


@router.get("/logs/{log_id}", response_model=IntegrationLogRead,
            dependencies=[Depends(require_permission("integrations", "view"))])
async def get_log(
    log_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    log = (await db.execute(select(IntegrationLog).where(IntegrationLog.id == log_id))).scalar_one_or_none()
    if not log:
        raise HTTPException(404, "Log not found")
    return _log_read(log, include_payloads=True)


# ═══════════════════════════════════════════════════════════════════════════════
# M-PESA
# ═══════════════════════════════════════════════════════════════════════════════

@router.post("/mpesa/initiate", response_model=MpesaTransactionRead, status_code=201)
async def initiate_mpesa_payment(
    body: MpesaInitiateRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("mpesa", "initiate_payment")),
):
    """
    Initiate an M-Pesa STK Push payment.
    Uses real Daraja API when credentials are configured; sandbox simulation otherwise.
    """
    tx = await mpesa_svc.initiate_payment(
        db=db,
        phone_number=body.phone_number,
        amount=body.amount,
        merchant_reference=body.merchant_reference,
        related_entity_type=body.related_entity_type,
        related_entity_id=body.related_entity_id,
        user_id=current_user.id,
    )
    await db.commit()
    await db.refresh(tx)
    return _tx_read(tx)


@router.get("/mpesa/transactions", response_model=List[MpesaTransactionRead],
            dependencies=[Depends(require_permission("mpesa", "view_transactions"))])
async def list_mpesa_transactions(
    status: Optional[str] = None,
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_db),
):
    from app.models.integrations import MpesaTxStatus
    q = select(IntegrationMpesaTransaction).where(IntegrationMpesaTransaction.channel == "integration").order_by(IntegrationMpesaTransaction.created_at.desc())
    if status:
        q = q.where(IntegrationMpesaTransaction.status == MpesaTxStatus(status))
    result = await db.execute(q.limit(limit))
    return [_tx_read(tx) for tx in result.scalars().all()]


@router.get("/mpesa/ledger", dependencies=[Depends(require_permission("mpesa", "view_transactions"))])
async def mpesa_ledger(channel: Optional[str] = None, status: Optional[str] = None, attention: bool = False,
                       limit: int = Query(200, le=500), db: AsyncSession = Depends(get_db)):
    """M57.S01.T006 (E9): the one STK ledger across payment links, sales orders and van sales, with what needs a person:
    stale PENDING (no callback after 15 minutes), SUCCESS without a receipt, a checkout id seen on two channels, or an open
    reliability item (e.g. a callback whose amount did not match). Counts and amounts per channel and status on top."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import func

    from app.models.integrations import MpesaTxStatus
    from app.models.m52_reliability import M52DeadLetter as DeadLetter
    T = IntegrationMpesaTransaction
    summary = (await db.execute(select(T.channel, T.status, func.count(), func.coalesce(func.sum(T.amount), 0))
                                .group_by(T.channel, T.status))).all()
    q = select(T).order_by(T.created_at.desc())
    if channel:
        q = q.where(T.channel == channel)
    if status:
        q = q.where(T.status == MpesaTxStatus(status))
    rows = (await db.execute(q.limit(1000 if attention else limit))).scalars().all()
    keys = [f"mpesa-amount:{r.checkout_request_id}" for r in rows if r.checkout_request_id]
    open_dl = set((await db.execute(select(DeadLetter.idempotency_key).where(
        DeadLetter.idempotency_key.in_(keys), DeadLetter.status.in_(("OPEN", "NEEDS_RECONCILIATION"))))).scalars().all()) if keys else set()
    stale = datetime.now(timezone.utc) - timedelta(minutes=15)

    def reasons(r) -> list[str]:
        out = []
        if r.status == MpesaTxStatus.PENDING and r.created_at and r.created_at < stale:
            out.append("stale_pending")
        if r.status == MpesaTxStatus.SUCCESS and not r.mpesa_receipt_number:
            out.append("success_without_receipt")
        if (r.error_message or "").startswith("duplicate_checkout_id"):
            out.append("duplicate_checkout_id")
        if r.checkout_request_id and f"mpesa-amount:{r.checkout_request_id}" in open_dl:
            out.append("amount_mismatch_open")
        return out
    items = [{"id": str(r.id), "channel": r.channel, "reference": r.merchant_reference, "related_entity_type": r.related_entity_type,
              "related_entity_id": str(r.related_entity_id) if r.related_entity_id else None,
              "phone": ("***" + r.phone_number[-3:]) if r.phone_number else None, "amount": str(r.amount), "currency": r.currency,
              "status": getattr(r.status, "value", r.status), "receipt": r.mpesa_receipt_number, "checkout_request_id": r.checkout_request_id,
              "result_description": r.result_description, "created_at": r.created_at.isoformat() if r.created_at else None,
              "attention": reasons(r)} for r in rows]
    if attention:
        items = [i for i in items if i["attention"]][:limit]
    return {"summary": [{"channel": c, "status": getattr(s, "value", s), "count": n, "amount": str(a)} for c, s, n, a in summary],
            "items": items}


@router.get("/mpesa/transactions/{transaction_id}", response_model=MpesaTransactionRead,
            dependencies=[Depends(require_permission("mpesa", "view_transactions"))])
async def get_mpesa_transaction(
    transaction_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    tx = (await db.execute(
        select(IntegrationMpesaTransaction).where(IntegrationMpesaTransaction.id == transaction_id, IntegrationMpesaTransaction.channel == "integration")
    )).scalar_one_or_none()
    if not tx:
        raise HTTPException(404, "Transaction not found")
    return _tx_read(tx)


@router.post("/mpesa/transactions/{transaction_id}/retry", response_model=MpesaTransactionRead)
async def retry_mpesa_transaction(
    transaction_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("mpesa", "retry_transaction")),
):
    tx = await mpesa_svc.retry_transaction(db, transaction_id, user_id=current_user.id)
    await db.commit()
    await db.refresh(tx)
    return _tx_read(tx)


@router.get("/mpesa/transactions/{transaction_id}/status", response_model=MpesaStatusResponse,
            dependencies=[Depends(require_permission("mpesa", "view_transactions"))])
async def check_mpesa_status(
    transaction_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    tx = await mpesa_svc.check_transaction_status(db, transaction_id)
    await db.commit()
    return MpesaStatusResponse(
        transaction_id=str(tx.id),
        checkout_request_id=tx.checkout_request_id,
        status=tx.status,
        mpesa_receipt_number=tx.mpesa_receipt_number,
        amount=float(tx.amount),
        message=tx.result_description or tx.status.value,
    )


@router.post("/mpesa/callback", status_code=200,
             dependencies=[Depends(rl.limit_dep("mpesa_cb", 3000)), Depends(verify_mpesa_callback)])   # M52.S01.T016: provider callbacks must not fail closed on a Redis outage (degraded mode) and must survive provider bursts
async def mpesa_callback(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Daraja STK Push callback endpoint.
    This URL must be publicly reachable and configured in MPESA_CALLBACK_URL.
    No authentication — Safaricom calls this directly.
    Idempotent: duplicate callbacks are safely ignored.
    """
    payload = await request.json()
    tx = await mpesa_svc.handle_callback(db, payload)
    from app.services import payment_link_service   # M45.S01.T021: settles a payment-link attempt once
    await payment_link_service.on_mpesa_callback(db, tx)
    await db.commit()
    # Daraja expects this exact response on success
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@router.post("/mpesa/reversal-result", status_code=200,
             dependencies=[Depends(rl.limit_dep("mpesa_cb", 3000)), Depends(verify_mpesa_callback)])
async def mpesa_reversal_result(request: Request, db: AsyncSession = Depends(get_db)):
    """M52 R-E22: Daraja Reversal API result / timeout. Idempotent; an unknown conversation is acknowledged and ignored."""
    from app.services import mpesa_reversal_service
    await mpesa_reversal_service.handle_result(db, await request.json())
    await db.commit()
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@router.get("/mpesa/config",
            dependencies=[Depends(require_permission("integrations", "view"))])
async def mpesa_config_status():
    """Return M-Pesa configuration status (no secrets exposed)."""
    return {
        "configured": settings.MPESA_CONFIGURED,
        "environment": settings.MPESA_ENV,
        "shortcode": settings.MPESA_SHORTCODE or "— not set —",
        "callback_url": settings.MPESA_CALLBACK_URL,
        "transaction_type": settings.MPESA_TRANSACTION_TYPE,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# BARCODE
# ═══════════════════════════════════════════════════════════════════════════════

@router.post("/barcode/generate", response_model=BarcodeGenerateResponse, status_code=201,
             dependencies=[Depends(require_permission("integrations", "edit"))])
async def generate_barcode(
    body: BarcodeGenerateRequest,
    db: AsyncSession = Depends(get_db),
):
    label = await barcode_svc.generate_barcode(
        db,
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        barcode_format=body.barcode_format,
        label_template=body.label_template,
    )
    await db.commit()
    await db.refresh(label)
    svg = barcode_svc._build_svg(label.barcode_value, label.barcode_format)
    return BarcodeGenerateResponse(
        barcode_value=label.barcode_value,
        barcode_format=label.barcode_format,
        entity_type=label.entity_type,
        entity_id=str(label.entity_id),
        entity_name=label.entity_name,
        svg_data=svg,
        label_id=str(label.id),
    )


@router.post("/barcode/scan", response_model=BarcodeScanResult,
             dependencies=[Depends(require_permission("integrations", "view"))])
async def scan_barcode(
    body: BarcodeScanRequest,
    db: AsyncSession = Depends(get_db),
):
    result = await barcode_svc.scan_barcode(db, body.barcode_value)
    if not result:
        raise HTTPException(404, f"Barcode '{body.barcode_value}' not found")
    return BarcodeScanResult(**result)


@router.get("/barcode/labels", response_model=List[BarcodeLabelRead],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def list_barcode_labels(
    entity_type: Optional[str] = None,
    limit: int = Query(100, le=500),
    db: AsyncSession = Depends(get_db),
):
    labels = await barcode_svc.list_labels(db, entity_type=entity_type, limit=limit)
    return [_label_read(l) for l in labels]


@router.post("/barcode/print", response_model=PrintResponse,
             dependencies=[Depends(require_permission("integrations", "edit"))])
async def print_label(
    body: PrintRequest,
    db: AsyncSession = Depends(get_db),
):
    """Print a barcode label on a registered network printer (see /gs1/printers)."""
    from sqlalchemy import select as _select

    from app.models.gs1 import LabelPrinter
    from app.services import label_printer_service as lp

    label = await barcode_svc.get_label(db, uuid.UUID(body.label_id))
    if not label:
        raise HTTPException(404, "Label not found")
    printer = (await db.execute(_select(LabelPrinter).where(
        LabelPrinter.name == (body.printer_name or ""), LabelPrinter.is_active.is_(True)))).scalar_one_or_none()
    if printer is None:
        raise HTTPException(422, "Unknown or inactive printer; register it under GS1 > printers first.")
    copies = max(1, min(body.copies, 999))
    content = lp.LabelContent(label.barcode_value, label.entity_name or label.entity_type,
                              (f"{label.entity_type} {label.barcode_value}",), copies, gs1=False)
    spec = lp.PrinterSpec(printer.protocol, printer.dpi, printer.label_width_mm, printer.label_height_mm)
    try:
        payload = lp.render(spec, [content])
    except lp.PrinterError as exc:
        raise HTTPException(422, str(exc))
    try:
        await lp.send_raw(printer.host, printer.port, payload)
    except lp.PrinterError as exc:
        raise HTTPException(502, str(exc))
    await barcode_svc.record_print(db, label)
    await db.commit()
    return PrintResponse(
        job_id=f"PRINT-{str(label.id)[:8].upper()}-{label.print_count}",
        label_id=body.label_id,
        printer_name=printer.name,
        copies=copies,
        status="done",
        message=f"Sent to {printer.name} ({printer.protocol})",
    )


def _reject_unconnected(provider: str, detail: str) -> None:
    """Stub-only providers must not report success or write mapping rows."""
    raise HTTPException(status_code=501, detail={"provider": provider, "status": "STUB_ONLY", "detail": detail})


# ═══════════════════════════════════════════════════════════════════════════════
# E-COMMERCE
# ═══════════════════════════════════════════════════════════════════════════════

def _ecommerce_platform(name: str, what: str):
    """The configured connector for a platform name (SHOPIFY | WOOCOMMERCE | JUMIA), else the honest 501 the console shows."""
    from app.services import ecommerce_platforms as platforms

    p = platforms.get(name)
    if p is None:
        _reject_unconnected("ECOMMERCE_SYNC", f"No {name} store connector is implemented; no {what} was synchronised.")
    if not p.configured():
        _reject_unconnected(p.code, f"{p.label} is not configured ({p.needs_setup}); nothing was synchronised.")
    return p


def _ecommerce_client(p):
    from app.services.ecommerce_import import ConnectorError

    try:
        return p.client()
    except ConnectorError as exc:
        raise HTTPException(503, str(exc))


@router.post("/ecommerce/import-orders", response_model=EcommerceImportResult,
             dependencies=[Depends(require_permission("integrations", "edit")),
                           Depends(require_permission("sales", "create"))])  # it creates sales orders
async def import_ecommerce_orders(
    body: EcommerceImportRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Import Shopify / WooCommerce / Jumia orders as DRAFT sales orders (each order once; unknown SKUs are recorded as FAILED)."""
    from datetime import datetime as _dt, timezone as _tz

    from app.services.ecommerce_import import ConnectorError

    p = _ecommerce_platform(body.platform, "orders")
    since = None
    if body.since_date:
        try:
            since = _dt.fromisoformat(body.since_date)
        except ValueError:
            raise HTTPException(422, "since_date must be an ISO date or datetime.")
        if since.tzinfo is None:
            since = since.replace(tzinfo=_tz.utc)
    client = _ecommerce_client(p)
    try:
        from app.models.sales import Customer
        from app.services.commercial_access_service import ensure_commercial_action_allowed

        try:
            web_customer = await db.get(Customer, uuid.UUID(p.customer_id()))
        except ValueError:
            web_customer = None  # import_orders reports the misconfiguration
        if web_customer is not None:  # orders and new buyers are created in this account's commercial scope
            ensure_commercial_action_allowed(current_user, web_customer, "create", "sales")
        result = await p.module.import_orders(db, client, since, current_user.id, limit=body.limit)
    except ConnectorError as exc:
        await db.rollback()
        raise HTTPException(502, str(exc))
    finally:
        await client.aclose()
    await db.commit()
    return EcommerceImportResult(platform=p.code, imported=result.imported, mapped=result.imported,
                                 failed=result.failed, errors=result.errors[:10])


@router.post("/ecommerce/sync-inventory", response_model=InventorySyncResult,
             dependencies=[Depends(require_permission("integrations", "edit"))])
async def sync_ecommerce_inventory(
    platform: str = Query(..., description="SHOPIFY | WOOCOMMERCE | JUMIA"),
    db: AsyncSession = Depends(get_db),
):
    """Set the platform's stock to the ERP warehouse's available quantity for every SKU-matched item."""
    from app.services.ecommerce_import import ConnectorError

    p = _ecommerce_platform(platform, "inventory")
    client = _ecommerce_client(p)
    try:
        result = await p.module.sync_inventory(db, client)
    except ConnectorError as exc:
        await db.rollback()
        raise HTTPException(502, str(exc))
    finally:
        await client.aclose()
    await db.commit()
    return InventorySyncResult(platform=p.code, products_synced=result.synced, failed=result.failed,
                               errors=(result.errors + ([f"{result.unmatched} {p.label} item(s) have no matching ERP SKU"]
                                                        if result.unmatched else []))[:10])


class JumiaShipBody(BaseModel):
    external_order_id: str
    tracking_number: str
    shipping_provider: str


@router.post("/ecommerce/jumia/ready-to-ship", dependencies=[Depends(require_permission("integrations", "edit"))])
async def jumia_ready_to_ship(body: JumiaShipBody, db: AsyncSession = Depends(get_db)):
    """Tell Jumia the order's open items are packed and ready to ship (ERP -> Jumia status update)."""
    from app.services import jumia_service as jum
    from app.services.ecommerce_import import ConnectorError

    p = _ecommerce_platform("JUMIA", "status updates")
    client = _ecommerce_client(p)
    try:
        n = await jum.mark_ready_to_ship(db, client, body.external_order_id, body.tracking_number, body.shipping_provider)
    except ConnectorError as exc:
        raise HTTPException(502, str(exc))
    finally:
        await client.aclose()
    return {"platform": "JUMIA", "order": body.external_order_id, "items_updated": n}


@router.get("/ecommerce/orders", response_model=List[EcommerceOrderMappingRead],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def list_ecommerce_orders(
    db: AsyncSession = Depends(get_db),
):
    mappings = await ecomm_svc.list_order_mappings(db)
    return [
        EcommerceOrderMappingRead(
            id=str(m.id),
            source_platform=m.source_platform,
            external_order_id=m.external_order_id,
            external_order_no=m.external_order_no,
            so_id=str(m.so_id) if m.so_id else None,
            sync_status=m.sync_status,
            error_message=m.error_message,
            last_sync_at=m.last_sync_at,
            created_at=m.created_at,
        )
        for m in mappings
    ]


# ═══════════════════════════════════════════════════════════════════════════════
# IoT / MACHINE
# ═══════════════════════════════════════════════════════════════════════════════

@router.post("/iot/events", response_model=MachineEventRead, status_code=201,
             dependencies=[Depends(require_permission("iot", "ingest"))])
async def ingest_machine_event(
    body: MachineEventCreate,
    db: AsyncSession = Depends(get_db),
):
    """Receive a single machine event (legacy path; same ingest permission as /iot/ingest)."""
    event = await iot_svc.ingest_event(
        db,
        machine_id=body.machine_id,
        event_type=body.event_type,
        value_str=body.value_str,
        value_numeric=body.value_numeric,
        unit=body.unit,
        machine_name=body.machine_name,
        production_order_id=body.production_order_id,
        received_at=body.received_at,
        raw_payload=body.raw_payload,
    )
    await db.commit()
    return MachineEventRead(
        id=str(event.id),
        machine_id=event.machine_id,
        machine_name=event.machine_name,
        event_type=event.event_type,
        value_str=event.value_str,
        value_numeric=float(event.value_numeric) if event.value_numeric is not None else None,
        unit=event.unit,
        production_order_id=str(event.production_order_id) if event.production_order_id else None,
        received_at=event.received_at,
        created_at=event.created_at,
    )


@router.get("/iot/events", response_model=List[MachineEventRead],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def list_machine_events(
    machine_id: Optional[str] = None,
    event_type: Optional[str] = None,
    hours: int = Query(24, le=168),
    limit: int = Query(100, le=500),
    db: AsyncSession = Depends(get_db),
):
    events = await iot_svc.list_events(db, machine_id=machine_id, event_type=event_type, hours=hours, limit=limit)
    return [
        MachineEventRead(
            id=str(e.id),
            machine_id=e.machine_id,
            machine_name=e.machine_name,
            event_type=e.event_type,
            value_str=e.value_str,
            value_numeric=float(e.value_numeric) if e.value_numeric is not None else None,
            unit=e.unit,
            production_order_id=str(e.production_order_id) if e.production_order_id else None,
            received_at=e.received_at,
            created_at=e.created_at,
        )
        for e in events
    ]


@router.get("/iot/machines", response_model=List[MachineStatusRow],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def machine_status(
    db: AsyncSession = Depends(get_db),
):
    rows = await iot_svc.get_machine_status_summary(db)
    return [MachineStatusRow(**r) for r in rows]


# ── Integration Marketplace ───────────────────────────────────────────────────

async def _ensure_seed(db: AsyncSession):
    """Make the marketplace catalog mirror the capability registry (single source of truth, M60 INT-041): missing connectors
    are inserted and name/category/status/auth/guide of existing rows follow the registry on every call."""
    from app.core.integration_capabilities import marketplace_capabilities, marketplace_status
    from datetime import datetime, timezone

    rows = {r.connector_code: r for r in (await db.execute(select(ConnectorRegistry))).scalars().all()}
    changed = False
    for cap in marketplace_capabilities():
        want = {
            "name": cap.label[:200], "category": cap.category, "icon_emoji": cap.icon, "auth_type": cap.auth_type,
            "status": ConnectorStatus(marketplace_status(cap)), "config_guide": cap.guide or cap.notes,
            "current_version": cap.version, "module_key": cap.connector_code,
        }
        row = rows.get(cap.connector_code)
        if row is None:
            db.add(ConnectorRegistry(
                connector_code=cap.connector_code, dependency_codes=json.dumps([
                    c.connector_code for d in cap.depends_on if (c := get_integration_capability(d)) and c.connector_code]),
                required_permissions=json.dumps(["integrations.view"]), supports_tenant_config=True, is_core=False,
                created_at=datetime.now(timezone.utc).replace(tzinfo=None), **want))
            changed = True
            continue
        for k, v in want.items():
            if getattr(row, k) != v:
                setattr(row, k, v)
                changed = True
    if changed:
        try:
            await db.commit()
        except Exception:  # a concurrent first request inserted the same codes: the catalog is then already complete
            await db.rollback()


def _json_list(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _installation_read(obj) -> dict:
    return {
        "id": str(obj.id),
        "connector_id": str(obj.connector_id) if obj.connector_id else None,
        "connector_code": obj.connector_code,
        "tenant_key": obj.tenant_key,
        "installed_version": obj.installed_version,
        "status": obj.status,
        "environment": obj.environment,
        "config_json": mask_json_text(obj.config_json),
        "installed_by_id": str(obj.installed_by_id) if obj.installed_by_id else None,
        "installed_at": obj.installed_at,
        "disabled_at": obj.disabled_at,
        "last_updated_at": obj.last_updated_at,
        "notes": obj.notes,
        "created_at": obj.created_at,
        "updated_at": obj.updated_at,
        "credentials_state": None,
    }


async def _installation_view(db: AsyncSession, obj) -> dict:
    out = _installation_read(obj)
    out["credentials_state"] = await svc.credentials_state(db, obj.connector_code, obj.config_json)
    return out


def _require_key_admin_for_credentials(current_user, connector_code: str, config) -> None:
    """Credential values in a connector config are written to the encrypted store: same right as Provider keys."""
    if not config:
        return
    _plain, creds = svc.split_connector_config(connector_code, config)
    if creds:
        _superuser_only(current_user)


def _event_read(obj) -> dict:
    return {
        "id": str(obj.id),
        "installation_id": str(obj.installation_id) if obj.installation_id else None,
        "connector_code": obj.connector_code,
        "tenant_key": obj.tenant_key,
        "action": obj.action,
        "previous_status": obj.previous_status,
        "new_status": obj.new_status,
        "actor_id": str(obj.actor_id) if obj.actor_id else None,
        "message": obj.message,
        "metadata_json": obj.metadata_json,
        "created_at": obj.created_at,
    }


@router.get("/marketplace", response_model=List[MarketplaceConnectorRead],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def list_marketplace(
    category: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    tenant_key: str = "default",
    db: AsyncSession = Depends(get_db),
):
    """List all connectors in the integration marketplace."""
    await _ensure_seed(db)

    # Mark which connectors are configured
    cfg_r = await db.execute(select(IntegrationConfig.provider).where(IntegrationConfig.is_active == True))
    configured_providers = {r[0].value.lower() for r in cfg_r.all()}
    install_r = await db.execute(
        select(PluginInstallation).where(PluginInstallation.tenant_key == tenant_key)
    )
    installations = {row.connector_code: row for row in install_r.scalars().all()}

    q = select(ConnectorRegistry).order_by(ConnectorRegistry.category, ConnectorRegistry.name)
    if category:
        q = q.where(ConnectorRegistry.category == category)
    if status:
        q = q.where(ConnectorRegistry.status == status)

    result = await db.execute(q)
    connectors = result.scalars().all()
    cred_states = await svc.credential_states(db)

    return [
        {
            "connector_id": str(c.connector_id),
            "connector_code": c.connector_code,
            "name": c.name,
            "category": c.category,
            "icon_emoji": c.icon_emoji,
            "auth_type": c.auth_type,
            "status": c.status,
            "description": c.description,
            "is_configured": c.connector_code in configured_providers or c.is_configured or (
                c.connector_code in installations and installations[c.connector_code].status != PluginInstallStatus.UNINSTALLED
            ),
            "config_guide": c.config_guide,
            "docs_url": c.docs_url,
            "current_version": c.current_version,
            "module_key": c.module_key,
            "dependency_codes": _json_list(c.dependency_codes),
            "required_permissions": _json_list(c.required_permissions),
            "supports_tenant_config": c.supports_tenant_config,
            "is_core": c.is_core,
            "installation_status": installations[c.connector_code].status if c.connector_code in installations else None,
            "installed_version": installations[c.connector_code].installed_version if c.connector_code in installations else None,
            "tenant_key": tenant_key if c.connector_code in installations else None,
            "credentials_state": cred_states.get(c.connector_code),
            **_semantics(c.connector_code),
        }
        for c in connectors
    ]


def _semantics(code: str) -> dict:
    from app.core.integration_capabilities import get_capability_by_connector_code
    cap = get_capability_by_connector_code(code)
    return {"implementation": cap.implementation, "live_verified": cap.live_verified} if cap else {}


@router.get("/marketplace/categories", dependencies=[Depends(require_permission("integrations", "view"))])
async def marketplace_categories(db: AsyncSession = Depends(get_db)):
    """List all connector categories with counts."""
    await _ensure_seed(db)
    from sqlalchemy import func
    r = await db.execute(
        select(ConnectorRegistry.category, func.count().label("total"),
               func.sum((ConnectorRegistry.status == ConnectorStatus.ACTIVE).cast(Integer)).label("active"))
        .group_by(ConnectorRegistry.category)
        .order_by(ConnectorRegistry.category)
    )
    return [{"category": row.category, "total": row.total, "active": int(row.active or 0)} for row in r.all()]


@router.get("/marketplace/dependency-map", dependencies=[Depends(require_permission("integrations", "view"))])
async def marketplace_dependency_map(tenant_key: str = "default", db: AsyncSession = Depends(get_db)):
    """Which connector needs which (and what needs it), with the installed state; disabling or removing a needed one is refused."""
    return await svc.dependency_map(db, tenant_key)


@router.get("/marketplace/{connector_code}/config-versions", dependencies=[Depends(require_permission("integrations", "view"))])
async def marketplace_config_versions(connector_code: str, tenant_key: str = "default", db: AsyncSession = Depends(get_db)):
    rows = await svc.list_config_versions(db, connector_code, tenant_key)
    return [{"version_no": r.version_no, "environment": r.environment, "installed_version": r.installed_version,
             "reason": r.reason, "config_json": mask_json_text(r.config_json), "created_at": r.created_at} for r in rows]


@router.post("/marketplace/{connector_code}/config-rollback", dependencies=[Depends(require_permission("integrations", "edit"))])
async def marketplace_config_rollback(connector_code: str, version_no: int = Query(..., ge=1), tenant_key: str = "default",
                                      db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    row = await svc.rollback_plugin_config(db, connector_code=connector_code, version_no=version_no, tenant_key=tenant_key,
                                           actor_id=current_user.id)
    out = await _installation_view(db, row)
    await db.commit()
    return out


@router.get("/marketplace/installations", response_model=List[PluginInstallationRead],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def list_marketplace_installations(
    tenant_key: Optional[str] = None,
    status: Optional[PluginInstallStatus] = None,
    db: AsyncSession = Depends(get_db),
):
    rows = await svc.list_installations(db, tenant_key=tenant_key, status=status)
    return [await _installation_view(db, row) for row in rows]


@router.get("/marketplace/events", response_model=List[PluginLifecycleEventRead],
            dependencies=[Depends(require_permission("integrations", "view"))])
async def list_marketplace_events(
    connector_code: Optional[str] = None,
    tenant_key: Optional[str] = None,
    limit: int = Query(100, le=500),
    db: AsyncSession = Depends(get_db),
):
    rows = await svc.list_plugin_events(db, connector_code=connector_code, tenant_key=tenant_key, limit=limit)
    return [_event_read(row) for row in rows]


@router.post("/marketplace/{connector_code}/install", response_model=PluginInstallationRead,
             dependencies=[Depends(require_permission("integrations", "edit"))])
async def install_marketplace_connector(
    connector_code: str,
    payload: PluginInstallRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    _require_key_admin_for_credentials(current_user, connector_code, payload.config)
    row = await svc.install_plugin(
        db,
        connector_code=connector_code,
        tenant_key=payload.tenant_key,
        environment=payload.environment,
        config=payload.config,
        notes=payload.notes,
        actor_id=current_user.id,
    )
    out = await _installation_view(db, row)
    await db.commit()
    return out


@router.patch("/marketplace/{connector_code}/config", response_model=PluginInstallationRead,
              dependencies=[Depends(require_permission("integrations", "edit"))])
async def update_marketplace_connector_config(
    connector_code: str,
    payload: PluginConfigUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    _require_key_admin_for_credentials(current_user, connector_code, payload.config)
    row = await svc.update_plugin_config(
        db,
        connector_code=connector_code,
        tenant_key=payload.tenant_key,
        environment=payload.environment,
        config=payload.config,
        notes=payload.notes,
        actor_id=current_user.id,
    )
    out = await _installation_view(db, row)
    await db.commit()
    return out


@router.post("/marketplace/{connector_code}/lifecycle/{action}", response_model=PluginInstallationRead,
             dependencies=[Depends(require_permission("integrations", "edit"))])
async def transition_marketplace_connector(
    connector_code: str,
    action: PluginLifecycleAction,
    tenant_key: str = "default",
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if action not in (
        PluginLifecycleAction.ENABLE,
        PluginLifecycleAction.DISABLE,
        PluginLifecycleAction.UNINSTALL,
        PluginLifecycleAction.UPDATE,
    ):
        raise HTTPException(400, "Unsupported marketplace lifecycle action")
    row = await svc.transition_plugin(
        db,
        connector_code=connector_code,
        action=action,
        tenant_key=tenant_key,
        actor_id=current_user.id,
    )
    out = await _installation_view(db, row)
    await db.commit()
    return out


class EnablementIn(BaseModel):
    enabled: bool
    reason: str = Field(..., max_length=500)


@router.get("/marketplace/enablement", dependencies=[Depends(require_permission("integrations", "view"))])
async def marketplace_enablement(db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """Connectors that are off by default: switch, last written reason, who and when, and whether production would still be refused."""
    from app.services import connector_enablement as ce
    return {"can_administer": ce.may_administer(current_user), "connectors": await ce.states(db)}


@router.post("/marketplace/{connector_code}/enablement", dependencies=[Depends(require_permission("integrations", "edit"))])
async def marketplace_set_enablement(connector_code: str, payload: EnablementIn, db: AsyncSession = Depends(get_db),
                                     current_user=Depends(get_current_user)):
    """Enable or disable a connector that is off by default. Integrations administrators only; a written reason (10+ characters) is required
    and the change is audited. Production execution stays gated by the connector's production flags."""
    from app.services import connector_enablement as ce
    if not ce.may_administer(current_user):
        raise HTTPException(403, "Only an integrations administrator can switch connectors on or off.")
    out = await ce.set_enabled(db, connector_code, payload.enabled, payload.reason, current_user)
    await db.commit()
    return out


@router.post("/marketplace/{connector_code}/test",
             dependencies=[Depends(require_permission("integrations", "edit"))])
async def test_connector(
    connector_code: str,
    tenant_key: str = "default",
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Real connection test: the connector's adapter makes its own lightweight authenticated call.
    result: OK | AUTH_FAILED | PERMISSION_MISSING | UNREACHABLE | NOT_CONFIGURED (never a blanket OK)."""
    from app.core.integration_capabilities import get_capability_by_connector_code
    from app.services import connector_test_service as cts

    connector = (await db.execute(
        select(ConnectorRegistry).where(ConnectorRegistry.connector_code == connector_code))).scalar_one_or_none()
    cap = get_capability_by_connector_code(connector_code)
    if not connector or cap is None:
        raise HTTPException(404, f"Connector '{connector_code}' not found in registry")

    installation = await svc.get_installation(db, connector_code, tenant_key=tenant_key)
    if not installation or installation.status in (PluginInstallStatus.DISABLED, PluginInstallStatus.UNINSTALLED):
        return {"connector_code": connector_code, "result": cts.NOT_CONFIGURED,
                "message": "No active marketplace installation found. Install or enable the connector first."}

    outcome = await cts.test_connection(db, cap.provider)
    await svc.record_plugin_event(
        db,
        installation=installation,
        connector_code=connector_code,
        tenant_key=installation.tenant_key,
        action=PluginLifecycleAction.TEST,
        previous_status=installation.status.value,
        new_status=installation.status.value,
        actor_id=current_user.id,
        message=f"Connection test: {outcome['state']}",
        metadata={"state": outcome["state"], "probe": outcome["probe"]},
    )
    await db.commit()
    return {"connector_code": connector_code, "result": outcome["state"], "message": outcome["detail"],
            "probe": outcome["probe"], "latency_ms": outcome.get("latency_ms"), "installation_id": str(installation.id)}


# ── Provider keys (M-Pesa, SMS, WhatsApp, e-mail) entered from the app ───────────────────────────────────────────

def _superuser_only(user) -> None:
    from app.core.access_control import has_permission

    # system administrator, or integrations.provider_keys (only the full-access owner role has it by default)
    if not (getattr(user, "is_superuser", False) or has_permission(user, "integrations.provider_keys")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a system administrator can see or change provider keys.")


@router.get("/provider-credentials")
async def list_provider_credentials(db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """Which providers are set up; secrets are reported only as set / not set."""
    from app.services.provider_credentials import status as creds_status

    _superuser_only(current_user)
    return await creds_status(db)


@router.put("/provider-credentials/{provider}")
async def save_provider_credentials(provider: str, payload: dict, db: AsyncSession = Depends(get_db),
                                    current_user=Depends(get_current_user)):
    from app.services.provider_credentials import save, status as creds_status

    _superuser_only(current_user)
    await save(db, provider, payload, current_user.id)
    await db.commit()
    return next(p for p in await creds_status(db) if p["provider"] == provider)


# ═══════════════════════════════════════════════════════════════════════════════
# INTEGRATION CONSOLE (M36.S05.T003)
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/console", dependencies=[Depends(require_permission("integrations", "view"))])
async def integration_console(db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """Evidence-based health per connector, credential status (set / not set), mapping health, retry times."""
    from app.services import integration_console_service as console
    return console.for_user(await console.overview(db), current_user)


@router.get("/usage", dependencies=[Depends(require_permission("integrations", "view"))])
async def integration_usage(days: int = Query(30, ge=1, le=366), db: AsyncSession = Depends(get_db)):
    """Calls, rows, bytes and errors per integration over the last `days` days."""
    from app.services import integration_usage_service as usage
    return {"days": days, "connectors": await usage.usage_report(db, days)}


@router.get("/costs", dependencies=[Depends(require_permission("integrations", "view"))])
async def integration_costs(days: int = Query(30, ge=1, le=366), db: AsyncSession = Depends(get_db)):
    """Central API cost report: ledger entries plus AI usage and ad spend, per currency (never summed across currencies)."""
    from app.services import integration_usage_service as usage
    return await usage.cost_report(db, days)


@router.get("/reconciliation", dependencies=[Depends(require_permission("integrations", "view"))])
async def integration_reconciliation(days: int = Query(30, ge=1, le=366), db: AsyncSession = Depends(get_db)):
    """Sent vs acknowledged volume per integration."""
    from app.services import integration_usage_service as usage
    return await usage.reconciliation_report(db, days)


@router.post("/reconciliation/run", dependencies=[Depends(require_permission("integrations", "edit"))])
async def integration_reconciliation_run(days: int = Query(1, ge=1, le=31), db: AsyncSession = Depends(get_db)):
    from app.services import integration_usage_service as usage
    rows = await usage.collect_defaults(db, days)
    await db.commit()
    return [{"connector": r.connector, "sent": r.sent, "acknowledged": r.acknowledged, "difference": r.difference, "status": r.status}
            for r in rows]


@router.post("/console/{provider}/test", dependencies=[Depends(require_permission("integrations", "edit"))])
async def integration_console_test(provider: str, db: AsyncSession = Depends(get_db)):
    """Real connection test of one connector: OK | AUTH_FAILED | PERMISSION_MISSING | UNREACHABLE | NOT_CONFIGURED."""
    from app.services import integration_console_service as console
    try:
        return await console.run_connection_test(db, provider)
    except console.SyncRefused as e:
        raise HTTPException(e.status, e.detail)


@router.get("/console/{provider}/sync-targets", dependencies=[Depends(require_permission("integrations", "view"))])
async def integration_console_sync_targets(provider: str, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """The syncs / export jobs the console can run for a connector that acts on a chosen item (data sync, warehouse export)."""
    from app.services import integration_console_service as console
    try:
        return await console.sync_targets(db, provider, current_user)
    except console.SyncRefused as e:
        raise HTTPException(e.status, e.detail)


@router.post("/console/{provider}/sync", dependencies=[Depends(require_permission("integrations", "edit"))])
async def integration_console_sync(provider: str, target: Optional[str] = Query(None, max_length=64), db: AsyncSession = Depends(get_db),
                                   current_user=Depends(get_current_user)):
    from datetime import datetime, timezone
    from fastapi.responses import JSONResponse
    from app.services import integration_console_service as console
    if provider.upper() == "ECOMMERCE_SYNC":  # importing orders creates sales orders
        from app.core.access_control import has_permission
        if not (getattr(current_user, "is_superuser", False) or has_permission(current_user, "sales.create")):
            raise HTTPException(403, "Importing shop orders needs the right to create sales orders.")
    try:
        return await console.run_sync(db, provider, current_user, target)
    except console.SyncRefused as e:
        headers = {}
        if e.retry_at:
            headers["Retry-After"] = str(max(1, int((e.retry_at - datetime.now(timezone.utc)).total_seconds())))
        return JSONResponse(status_code=e.status, headers=headers,
                            content={"detail": e.detail, "retry_at": e.retry_at.isoformat() if e.retry_at else None})
