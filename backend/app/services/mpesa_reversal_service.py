"""M-Pesa reversal / refund of a completed sales-order payment through the Daraja Reversal API (M52 R-E22).

Flow: request_reversal() records the intent (one per transaction, unique), asks Daraja (POST /mpesa/reversal/v1/request) and keeps the
OriginatorConversationID we generated; Safaricom answers asynchronously on the ResultURL (POST /integrations/mpesa/reversal-result),
which calls handle_result(): ResultCode 0 -> COMPLETED and the order's payment status is recalculated without the reversed money.
handle_result is idempotent (row lock, a settled row never changes), so a replay or a late result reconciles exactly once.
The request is refused when the initiator credentials are not configured: nothing is faked."""
from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.m52_payments import MpesaReversal
from app.models.sales import MpesaTransaction, MpesaTxStatus
from app.services import mpesa_daraja_service as _daraja
from app.services import mpesa_service as _mpesa


async def request_reversal(db: AsyncSession, tx_id: uuid.UUID, amount: Optional[Decimal], reason: str, user_id: Optional[uuid.UUID]) -> MpesaReversal:
    if not (settings.MPESA_CONFIGURED and settings.MPESA_INITIATOR_NAME and settings.MPESA_SECURITY_CREDENTIAL and settings.MPESA_REVERSAL_RESULT_URL):
        raise HTTPException(409, "M-Pesa reversals need the Daraja initiator name, security credential and result URL to be configured.")
    tx = (await db.execute(select(MpesaTransaction).where(MpesaTransaction.id == tx_id).with_for_update()
                           .execution_options(populate_existing=True))).scalar_one_or_none()
    if tx is None:
        raise HTTPException(404, "Transaction not found")
    if tx.status != MpesaTxStatus.COMPLETED or not tx.mpesa_reference:
        raise HTTPException(409, "Only a completed M-Pesa payment with a receipt number can be reversed.")
    if (await db.execute(select(MpesaReversal.id).where(MpesaReversal.mpesa_transaction_id == tx.id))).first():
        raise HTTPException(409, "This payment already has a reversal request.")
    amt = Decimal(amount) if amount is not None else Decimal(tx.amount)
    if amt <= 0 or amt > Decimal(tx.amount) or amt != amt.quantize(Decimal("1")):
        raise HTTPException(422, f"Reverse a whole number of shillings between 1 and {int(tx.amount)}.")   # Daraja amounts are integers
    rev = MpesaReversal(mpesa_transaction_id=tx.id, receipt_number=tx.mpesa_reference, amount=amt, reason=reason.strip()[:255],
                        originator_conversation_id="rev-" + secrets.token_hex(12), requested_by_id=user_id)
    db.add(rev)
    await db.flush()
    base = settings.MPESA_REVERSAL_RESULT_URL.rstrip("/")
    sep = "&" if "?" in base else "?"
    url = f"{base}{sep}token={settings.MPESA_CALLBACK_SECRET}&cid={tx.mpesa_request_id}"
    resp = await _daraja._reversal_request(tx.mpesa_reference, int(amt), reason, url, url)
    if "error" in resp:
        if resp.get("unknown_outcome"):                       # transport failure: Safaricom may have received it, so do not reuse the row
            rev.status, rev.result_desc = "ACCEPTED", "No answer from Daraja: outcome unknown, wait for the result callback or ask Safaricom."
        else:
            rev.status, rev.result_desc = "REJECTED", str(resp["error"])[:255]
        return rev
    if str(resp.get("ResponseCode")) != "0":
        rev.status, rev.result_desc = "REJECTED", str(resp.get("ResponseDescription"))[:255]
        return rev
    rev.status, rev.conversation_id = "ACCEPTED", str(resp.get("ConversationID") or "")[:64]
    if resp.get("OriginatorConversationID"):
        rev.originator_conversation_id = str(resp["OriginatorConversationID"])[:64]
    return rev


async def handle_result(db: AsyncSession, payload: dict) -> Optional[MpesaReversal]:
    """Daraja Reversal result: {"Result": {ResultType, ResultCode, ResultDesc, OriginatorConversationID, ConversationID, TransactionID,
    ResultParameters: {ResultParameter: [{Key, Value}, ...]}}}. Returns None for an unknown conversation."""
    res = (payload or {}).get("Result") or {}
    oc = str(res.get("OriginatorConversationID") or "")
    rev = (await db.execute(select(MpesaReversal).where(MpesaReversal.originator_conversation_id == oc).with_for_update()
                            .execution_options(populate_existing=True))).scalar_one_or_none() if oc else None
    if rev is None:
        return None
    if rev.status in ("COMPLETED", "FAILED"):                 # settled: a replay or a late duplicate changes nothing
        return rev
    code = str(res.get("ResultCode"))
    rev.result_code, rev.result_desc = code, str(res.get("ResultDesc") or "")[:1000]
    rev.conversation_id = rev.conversation_id or str(res.get("ConversationID") or "")[:64]
    if code != "0":
        rev.status = "FAILED"
        return rev
    rev.status, rev.completed_at = "COMPLETED", datetime.now(timezone.utc)
    rev.reversal_receipt = str(res.get("TransactionID") or "")[:100] or None
    tx = (await db.execute(select(MpesaTransaction).where(MpesaTransaction.id == rev.mpesa_transaction_id).with_for_update())).scalar_one()
    await db.flush()
    await _mpesa.settle_so_total(db, tx.so_id)
    return rev
