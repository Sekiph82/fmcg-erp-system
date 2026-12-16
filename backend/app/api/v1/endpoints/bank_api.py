"""Bank API / Open Banking endpoints."""
from __future__ import annotations

import uuid
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db, require_module_access
from app.core.integration_capabilities import (
    can_execute_in_environment, get_integration_capability, production_block_reason,
)
from app.models.bank_api import BankApiType, BankConnection
from app.models.user import User
from app.schemas.bank_api import (
    BankApiDashboard, BankConnectionCreate, BankConnectionRead, BankSyncResult,
    BankTransactionRead, ClassifyBankTransaction, ReconcileBankTransaction,
)
from app.services import bank_api_service as svc

router = APIRouter(dependencies=[Depends(require_module_access("finance"))])


@router.post("/connections", response_model=BankConnectionRead, status_code=201)
async def create_connection(
    body: BankConnectionCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    return await svc.create_connection(db, body)


@router.get("/connections", response_model=List[BankConnectionRead])
async def list_connections(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    return await svc.list_connections(db)


@router.get("/connections/{connection_id}", response_model=BankConnectionRead)
async def get_connection(
    connection_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        return await svc.get_connection(db, connection_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/connections/{connection_id}/sync", response_model=BankSyncResult)
async def sync_connection(
    connection_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    from app.core.config import settings
    capability = get_integration_capability("BANK_API")
    blocked = capability is not None and not can_execute_in_environment(capability)
    if blocked and not settings.BANK_API_CONFIGS_JSON:
        # Mock sync generates random demo transactions; never in production (rejected before any data is read).
        raise HTTPException(status_code=503, detail=production_block_reason(capability))
    conn = await db.get(BankConnection, connection_id)
    if conn is None:
        raise HTTPException(status_code=404, detail="Bank connection not found")
    if blocked and conn.api_type == BankApiType.MOCK:   # a DIRECT connection talks to the real bank through its adapter
        raise HTTPException(status_code=503, detail=production_block_reason(capability))
    try:
        return await svc.sync_connection(db, connection_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/connections/{connection_id}/balance")
async def bank_balance(connection_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Live balance from the bank API (DIRECT connections only)."""
    from app.core.config import settings
    from app.services.bank_adapters import BankAdapterError, load_adapter
    conn = await db.get(BankConnection, connection_id)
    if conn is None:
        raise HTTPException(status_code=404, detail="Bank connection not found")
    if conn.api_type != BankApiType.DIRECT:
        raise HTTPException(status_code=422, detail="Only DIRECT bank connections have a live balance")
    try:
        return {"balance": str(await load_adapter(conn.credentials_ref, settings).get_balance(conn.account_number)), "currency": conn.currency}
    except BankAdapterError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Bank API unreachable: {exc}"[:300])


@router.get("/payments/{connection_id}/{payment_ref}/status")
async def bank_payment_status(connection_id: uuid.UUID, payment_ref: str, db: AsyncSession = Depends(get_db),
                              _: User = Depends(get_current_user)):
    """Status of a payment the bank is processing (read only: this ERP does not initiate payments through the bank API)."""
    from app.core.config import settings
    from app.services.bank_adapters import BankAdapterError, load_adapter
    conn = await db.get(BankConnection, connection_id)
    if conn is None or conn.api_type != BankApiType.DIRECT:
        raise HTTPException(status_code=422, detail="A DIRECT bank connection is required")
    try:
        st = await load_adapter(conn.credentials_ref, settings).get_payment_status(payment_ref)
    except BankAdapterError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Bank API unreachable: {exc}"[:300])
    return {"reference": st.reference, "status": st.status, "normalized": st.normalized}


@router.get("/transactions", response_model=List[BankTransactionRead])
async def list_transactions(
    connection_id: Optional[uuid.UUID] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    reconciled: Optional[bool] = Query(None),
    limit: int = Query(100, le=500),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    return await svc.list_transactions(db, connection_id, start_date, end_date, reconciled, limit)


@router.post("/transactions/{transaction_id}/reconcile", response_model=BankTransactionRead)
async def reconcile_transaction(
    transaction_id: uuid.UUID,
    body: ReconcileBankTransaction,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        return await svc.reconcile_transaction(
            db, transaction_id, body.matched_record_type, body.matched_record_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/transactions/{transaction_id}/classify", response_model=BankTransactionRead)
async def classify_transaction(
    transaction_id: uuid.UUID,
    body: ClassifyBankTransaction,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        return await svc.classify_transaction(db, transaction_id, body.classification)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/dashboard", response_model=BankApiDashboard)
async def dashboard(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    return await svc.get_dashboard(db)
