"""
M-Pesa (Safaricom Daraja) payment service — sales module.

Delegates STK Push to mpesa_daraja_service, which handles OAuth2 token fetch,
real Daraja API calls, and simulation fallback when credentials are not configured.

When MPESA_CONFIGURED is False, mpesa_daraja_service returns a simulation response
(ws_CO_SIM_* prefix). When credentials are set, real Daraja calls are made.
No changes to this file or calling code are needed when credentials are added.
"""
from __future__ import annotations

import uuid
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from app.services import mpesa_daraja_service as _daraja

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.sales import (
    SalesOrder, MpesaTransaction, MpesaTxStatus, SOPaymentStatus, PaymentMethod,
)

logger = logging.getLogger(__name__)


# ── Daraja delegation ─────────────────────────────────────────────────────────

async def _stk_push_request(phone: str, amount: Decimal, reference: str) -> str:
    """
    Delegates to mpesa_daraja_service._stk_push_request.
    Returns the CheckoutRequestID (simulation ID when credentials absent, real ID otherwise).
    """
    checkout_id, _merchant_id, _resp = await _daraja._stk_push_request(
        phone=phone,
        amount=int(amount),
        reference=reference,
    )
    return checkout_id


# ── Public API ────────────────────────────────────────────────────────────────

async def initiate_payment(
    db: AsyncSession,
    so: SalesOrder,
    phone_number: str,
    amount: Decimal,
    user_id: uuid.UUID,
) -> MpesaTransaction:
    """
    Create a pending MpesaTransaction and fire an STK Push to the customer's phone.
    Multiple attempts are allowed on the same SO (e.g. wrong number, timeout).
    """
    if so.payment_method != PaymentMethod.MPESA:
        raise HTTPException(
            422,
            "Sales order payment method is not M-Pesa. "
            "Update payment_method to 'mpesa' before initiating.",
        )
    if so.payment_status == SOPaymentStatus.PAID:
        raise HTTPException(422, "Sales order is already fully paid.")

    checkout_request_id = await _stk_push_request(
        phone=phone_number,
        amount=amount,
        reference=so.order_no,
    )

    tx = MpesaTransaction(
        so_id=so.id,
        phone_number=phone_number,
        amount=amount,
        mpesa_request_id=checkout_request_id,
        status=MpesaTxStatus.PENDING,
        initiated_by_id=user_id,
    )
    db.add(tx)

    # Track latest request on the SO for quick lookup
    so.mpesa_request_id = checkout_request_id
    await db.flush()
    await db.refresh(tx)
    return tx


async def handle_callback(
    db: AsyncSession,
    checkout_request_id: str,
    result_code: int,
    result_description: str,
    mpesa_receipt_number: Optional[str] = None,
    amount: Optional[Decimal] = None,
) -> MpesaTransaction:
    """
    Process a Daraja STK Push callback.
    Updates the transaction and recalculates SO payment_status.
    """
    result = await db.execute(      # M52.S01.T016: row lock + fresh read, so a concurrent callback and query_status serialise
        select(MpesaTransaction)
        .where(MpesaTransaction.mpesa_request_id == checkout_request_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    tx = result.scalar_one_or_none()
    if not tx:
        raise HTTPException(404, f"No pending transaction for CheckoutRequestID {checkout_request_id}")

    # M52.S01.T016: idempotent with the status-query tick and with callback replays. A COMPLETED transaction never changes again
    # (a replayed or late failing callback used to flip it to FAILED); a replayed success may only add the receipt it did not have.
    if tx.status == MpesaTxStatus.COMPLETED:
        if result_code == 0 and mpesa_receipt_number and not tx.mpesa_reference:
            tx.mpesa_reference = mpesa_receipt_number
            so = (await db.execute(select(SalesOrder).where(SalesOrder.id == tx.so_id).with_for_update())).scalar_one()
            so.mpesa_reference = so.mpesa_reference or mpesa_receipt_number
            await db.flush()
        return tx

    if result_code == 0 and not _daraja.amount_matches(tx.amount, amount):
        # M57.S01.T006 (audit D9): a success for another amount (or none) never settles the order; reconciliation decides
        result_code, result_description = -1, f"Amount mismatch: requested {int(tx.amount)}, callback {amount}"
        from app.services import reliability_service as rel
        await rel.record_isolated("mpesa_callback", f"mpesa-amount:{checkout_request_id}", kind="UNKNOWN_OUTCOME", provider="mpesa",
                                  reference_type="checkout_request", reference_id=checkout_request_id, error=result_description,
                                  error_code="amount_mismatch", payload={"requested": str(tx.amount), "paid": str(amount)})

    tx.result_code = result_code
    tx.result_description = result_description

    if result_code == 0:
        tx.status = MpesaTxStatus.COMPLETED
        tx.mpesa_reference = mpesa_receipt_number or tx.mpesa_reference     # never blank an existing reference
        # Update SO
        so_result = await db.execute(
            select(SalesOrder).where(SalesOrder.id == tx.so_id).with_for_update()
        )
        so = so_result.scalar_one()
        so.mpesa_reference = mpesa_receipt_number or so.mpesa_reference

        # Recalculate total paid across completed transactions
        paid_result = await db.execute(
            select(MpesaTransaction).where(
                MpesaTransaction.so_id == so.id,
                MpesaTransaction.status == MpesaTxStatus.COMPLETED,
            )
        )
        completed = list(paid_result.scalars().all())
        total_paid = sum(t.amount for t in completed)

        # We need the SO total to determine fully vs partially paid.
        # The SO total is derived from lines; use a simple threshold.
        # If we don't have lines loaded we treat any payment as partially paid
        # until the caller (endpoint) confirms the full amount.
        so.payment_status = SOPaymentStatus.PARTIALLY_PAID if total_paid > 0 else SOPaymentStatus.PENDING
        # Caller may upgrade to PAID via _maybe_mark_paid after checking SO total.
    else:
        tx.status = MpesaTxStatus.FAILED
        # If there's no completed transaction on this SO, mark payment as failed
        paid_result = await db.execute(
            select(MpesaTransaction).where(
                MpesaTransaction.so_id == tx.so_id,
                MpesaTransaction.status == MpesaTxStatus.COMPLETED,
            )
        )
        any_paid = paid_result.scalar_one_or_none()
        if not any_paid:
            so_result = await db.execute(
                select(SalesOrder).where(SalesOrder.id == tx.so_id).with_for_update()
            )
            so = so_result.scalar_one()
            so.payment_status = SOPaymentStatus.FAILED

    await db.flush()
    await db.refresh(tx)
    return tx


async def settle_so_total(db: AsyncSession, so_id: uuid.UUID) -> None:
    """Upgrade the order to PAID when its completed M-Pesa payments cover the order total (what the callback endpoint does)."""
    from sqlalchemy.orm import selectinload
    so = (await db.execute(select(SalesOrder).options(selectinload(SalesOrder.lines)).where(SalesOrder.id == so_id))).scalar_one_or_none()
    if so is not None and so.lines:
        total = sum(l.ordered_quantity * l.unit_price * (1 - l.discount_pct) * (1 + l.tax_rate) for l in so.lines)
        await recalculate_payment_status(db, so, Decimal(str(total)))


async def query_status(db: AsyncSession, tx_id: uuid.UUID) -> MpesaTransaction:
    """M52.S01.T016 reconcile one sales-order STK push through the official Daraja STK Push Query
    (POST /mpesa/stkpushquery/v1/query, via provider_client). Same settlement path as the callback, so a callback arriving before,
    after or during the query changes nothing twice. A push that is still being processed (Daraja answers 500.001.1001) stays PENDING."""
    tx = (await db.execute(select(MpesaTransaction).where(MpesaTransaction.id == tx_id)
                           .execution_options(populate_existing=True))).scalar_one_or_none()
    if tx is None:
        raise HTTPException(404, "Transaction not found")
    if tx.status != MpesaTxStatus.PENDING or not tx.mpesa_request_id:
        return tx
    request_id = tx.mpesa_request_id
    await db.commit()   # L4: no row lock and no open transaction across the Daraja HTTP call
    resp = await _daraja._query_stk_status(request_id)
    # re-lock and settle idempotently: a callback that arrived meanwhile has already moved the status
    tx = (await db.execute(select(MpesaTransaction).where(MpesaTransaction.id == tx_id).with_for_update()
                           .execution_options(populate_existing=True))).scalar_one()
    if tx.status != MpesaTxStatus.PENDING:
        return tx
    try:
        code = int(resp.get("ResultCode", -1))
    except (TypeError, ValueError):
        code = -1
    if "error" in resp or code < 0:
        return tx                                       # still processing, or the query itself failed: try again later
    await handle_callback(db, tx.mpesa_request_id, code, str(resp.get("ResultDesc", ""))[:500], None, tx.amount)
    if code in (17, 1032, 1037):
        tx.status = MpesaTxStatus.CANCELLED
    elif code == 0:
        await settle_so_total(db, tx.so_id)
    await db.flush()
    return tx


async def recalculate_payment_status(db: AsyncSession, so: SalesOrder, so_total: Decimal) -> None:
    """
    Re-examine completed transactions for `so` and set payment_status accordingly.
    Call this after handle_callback when you have access to the SO total.
    """
    paid_result = await db.execute(
        select(MpesaTransaction).where(
            MpesaTransaction.so_id == so.id,
            MpesaTransaction.status == MpesaTxStatus.COMPLETED,
        )
    )
    completed = list(paid_result.scalars().all())
    total_paid = sum(t.amount for t in completed)
    from app.models.m52_payments import MpesaReversal   # M52 R-E22: money Safaricom has reversed no longer counts as paid
    reversed_amt = (await db.execute(select(func.coalesce(func.sum(MpesaReversal.amount), 0)).where(
        MpesaReversal.mpesa_transaction_id.in_([t.id for t in completed] or [None]), MpesaReversal.status == "COMPLETED"))).scalar_one()
    total_paid -= Decimal(reversed_amt)

    if total_paid >= so_total - Decimal("0.005"):
        so.payment_status = SOPaymentStatus.PAID
    elif total_paid > 0:
        so.payment_status = SOPaymentStatus.PARTIALLY_PAID
    elif reversed_amt:
        so.payment_status = SOPaymentStatus.PENDING
    await db.flush()


# ── Dispatch guard ────────────────────────────────────────────────────────────

def assert_payment_cleared_for_dispatch(so: SalesOrder, customer_is_prepaid: bool) -> None:
    """
    Raises HTTPException if dispatch is blocked by unpaid prepaid requirement.
    Call this before dispatching a shipment.
    """
    if not customer_is_prepaid:
        return  # postpaid / credit customers ship first, pay later
    if so.payment_status != SOPaymentStatus.PAID:
        raise HTTPException(
            422,
            detail={
                "error": "PAYMENT_REQUIRED",
                "message": (
                    "This customer requires prepayment. "
                    f"Current payment status: {so.payment_status.value}. "
                    "Complete M-Pesa payment before dispatching."
                ),
                "payment_status": so.payment_status.value,
            },
        )
