from __future__ import annotations
from typing import List, Optional
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.core.deps import get_current_user, require_permission
from app.crud import returns_mgmt as crud
from app.models.returns_mgmt import ReturnStatus
from app.schemas.returns_mgmt import (
    ReturnOrderCreate, ReturnOrderUpdate, ReturnOrderRead, ReturnableRead,
)
from app.services import return_lines_service

router = APIRouter()


def _read(r) -> ReturnOrderRead:
    rd = ReturnOrderRead.model_validate(r)
    if r.customer:
        rd.customer_name = r.customer.name
    rd.line_count = len(r.lines)
    by_id = {line.id: line for line in r.lines}
    for ld in rd.lines:
        line = by_id.get(ld.id)
        if line is not None:
            ld.product_name = line.product.name if line.product else None
            ld.lot_number = line.lot.lot_number if line.lot else None
    return rd


@router.get("/", response_model=List[ReturnOrderRead],
            dependencies=[Depends(require_permission("sales", "view"))])
async def list_returns(
    customer_id: Optional[uuid.UUID] = Query(None),
    status: Optional[ReturnStatus] = Query(None),
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_db),
):
    returns = await crud.list_returns(db, customer_id=customer_id, status=status, limit=limit)
    return [_read(r) for r in returns]


@router.get("/returnable", response_model=ReturnableRead,
            dependencies=[Depends(require_permission("sales", "view"))])
async def returnable_on_order(
    original_so_id: uuid.UUID = Query(...),
    db: AsyncSession = Depends(get_db),
):
    """Per product and lot: sold on the order, already returned, and what can still be returned."""
    return await return_lines_service.returnable(db, original_so_id)


@router.post("/", response_model=ReturnOrderRead, status_code=201,
             dependencies=[Depends(require_permission("sales", "create"))])
async def create_return(
    data: ReturnOrderCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from app.models.returns_mgmt import ReturnOrder

    if (await db.execute(select(ReturnOrder.id).where(ReturnOrder.return_no == data.return_no))).first() is not None:
        raise HTTPException(status_code=409, detail="Return number already exists")
    lines = await return_lines_service.check_lines(db, data)   # sold on the order, capped, prices from the invoice
    ret = await crud.create_return(db, data.model_copy(update={"lines": lines}), current_user.id)
    await db.commit()
    return _read(await crud.get_return(db, ret.id))


@router.get("/{return_id}", response_model=ReturnOrderRead,
            dependencies=[Depends(require_permission("sales", "view"))])
async def get_return(return_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    ret = await crud.get_return(db, return_id)
    if not ret:
        raise HTTPException(status_code=404, detail="Return order not found")
    return _read(ret)


@router.patch("/{return_id}", response_model=ReturnOrderRead,
              dependencies=[Depends(require_permission("sales", "edit"))])
async def update_return(
    return_id: uuid.UUID,
    data: ReturnOrderUpdate,
    db: AsyncSession = Depends(get_db),
):
    ret = await crud.get_return(db, return_id)
    if not ret:
        raise HTTPException(status_code=404, detail="Return order not found")
    ret = await crud.update_return(db, ret, data)
    await db.commit()
    return _read(await crud.get_return(db, ret.id))


@router.post("/{return_id}/approve",
             dependencies=[Depends(require_permission("sales", "approve"))])
async def approve_return(
    return_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from app.models.returns_mgmt import ReturnOrder
    from app.services.sales_return_service import process_approved_return

    await db.execute(select(ReturnOrder.id).where(ReturnOrder.id == return_id).with_for_update())   # one approval at a time
    ret = await crud.get_return(db, return_id)
    if not ret:
        raise HTTPException(status_code=404, detail="Return order not found")
    if ret.status in (ReturnStatus.APPROVED, ReturnStatus.PROCESSED):
        raise HTTPException(status_code=409, detail="Return is already approved")
    if ret.status != ReturnStatus.SUBMITTED:
        raise HTTPException(status_code=400, detail="Return must be SUBMITTED to approve")
    ret.status = ReturnStatus.APPROVED
    ret.approved_by_id = current_user.id
    ret.approved_at = datetime.now(timezone.utc)
    credit_note_no = await process_approved_return(db, ret, current_user.id)   # stock, credit note, ledger; PROCESSED
    await db.commit()
    return {"status": ret.status.value, "credit_note_no": credit_note_no}
