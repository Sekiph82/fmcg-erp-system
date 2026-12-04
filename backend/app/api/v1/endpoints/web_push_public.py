"""M54.S01.T001 PUBLIC web push device receipt (prefix /public/push, no login).

  POST /receipt/{delivery_id}  {"event": "shown" | "clicked"}  ->  204 for any id

The service worker has no session: the delivery id is an unguessable per-push token, the status only moves forward and the
answer is the same whether the id exists or not.
"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db

router = APIRouter()


class PushReceiptIn(BaseModel):
    event: Literal["shown", "clicked"]


@router.post("/receipt/{delivery_id}", status_code=204)
async def web_push_receipt(delivery_id: uuid.UUID, body: PushReceiptIn, db: AsyncSession = Depends(get_db)):
    from app.services.web_push_service import record_receipt
    await record_receipt(db, delivery_id, body.event)
    return Response(status_code=204)
