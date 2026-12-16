"""Pesapal API 3.0 notifications (M48.S01.T010). Prefix /api/v1/public/card-ipn; no login (allow-listed in PUBLIC_ROUTES).

Pesapal IPNs are not signed (https://developer.pesapal.com/how-to-integrate/e-commerce/api-30-json/registeripnurl), so
nothing in the request is trusted: an IPN or the payer's return only names an OrderTrackingId we already issued; we then
ask GetTransactionStatus ourselves (card_payment_service.refresh) and act on that answer alone. Replays are idempotent
(row lock + settlement claim); inside a 5 s window a replay is not re-queried and is acknowledged only if our state is
already final — otherwise it gets status 500 so Pesapal retries (the hub tick also polls open payments).
  GET  /pesapal?OrderTrackingId=&OrderNotificationType=IPNCHANGE&OrderMerchantReference=   (we register GET)
  POST /pesapal {OrderTrackingId, OrderNotificationType, OrderMerchantReference}            (same, if registered as POST)
  GET  /return?OrderTrackingId=&OrderMerchantReference=   payer's browser after checkout (callback_url): plain page
"""
from __future__ import annotations

import html

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import rate_limit as rl
from app.core.config import settings
from app.core.deps import get_db
from app.models.m48_payments import CardPayment
from app.services import card_payment_service as cards

router = APIRouter(dependencies=[Depends(rl.limit_dep("payment_cb", 3000))])   # M52.S01.T016: provider callbacks must not fail closed on a Redis outage (degraded mode) and must survive provider bursts


async def _handle(db: AsyncSession, tracking_id: str, merchant_ref: str, force: bool = False) -> CardPayment | None:
    p = (await db.execute(select(CardPayment).where(CardPayment.order_tracking_id == tracking_id))).scalar_one_or_none()
    if p is None or (merchant_ref and merchant_ref != p.merchant_reference):
        return None
    try:
        p = await cards.refresh(db, p.id, notified=True, strict=True, force=force)
    except cards.CardError:
        await db.rollback()
        return None
    await db.commit()
    return p


async def _ipn(db: AsyncSession, tracking_id: str, kind: str, merchant_ref: str) -> JSONResponse:
    p = await _handle(db, tracking_id, merchant_ref)
    # documented acknowledgement; status 500 tells Pesapal to try again later (unknown order or status not verified)
    return JSONResponse({"orderNotificationType": kind, "orderTrackingId": tracking_id,
                         "orderMerchantReference": merchant_ref, "status": 200 if p is not None else 500})


@router.get("/pesapal")
async def ipn_get(OrderTrackingId: str = Query(..., min_length=8, max_length=64),
                  OrderNotificationType: str = Query("IPNCHANGE", max_length=20),
                  OrderMerchantReference: str = Query("", max_length=50), db: AsyncSession = Depends(get_db)):
    return await _ipn(db, OrderTrackingId, OrderNotificationType, OrderMerchantReference)


class IpnIn(BaseModel):
    OrderTrackingId: str = Field(min_length=8, max_length=64)
    OrderNotificationType: str = Field("IPNCHANGE", max_length=20)
    OrderMerchantReference: str = Field("", max_length=50)


@router.post("/pesapal")
async def ipn_post(body: IpnIn, db: AsyncSession = Depends(get_db)):
    return await _ipn(db, body.OrderTrackingId, body.OrderNotificationType, body.OrderMerchantReference)


@router.get("/return", response_class=HTMLResponse)
async def payer_return(OrderTrackingId: str = Query(..., min_length=8, max_length=64),
                       OrderMerchantReference: str = Query("", max_length=50), db: AsyncSession = Depends(get_db)):
    p = await _handle(db, OrderTrackingId, OrderMerchantReference)
    if p is None:
        msg = "We could not confirm this payment yet. If you paid, it will show on your invoice once Pesapal confirms it."
    elif p.status == "COMPLETED":
        msg = f"Thank you: {p.currency} {p.amount} received" + (" (test payment, no real money)." if p.simulated else ".")
    elif p.status in ("FAILED", "INVALID"):
        msg = "The card payment did not go through. You can try again from your payment link."
    else:
        msg = "Your payment is being processed. You can close this page."
    return HTMLResponse(f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                        f"<title>POVU payment</title><p style='font-family:sans-serif;margin:2rem'>{html.escape(msg)}</p>")


@router.post("/flutterwave")
async def flutterwave_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """M52 R-E22: Flutterwave v3 webhook. `verif-hash` must equal our dashboard secret hash; the body only names a tx_ref we issued
    (order_tracking_id = tx_ref), and the settlement comes from re-verifying through the API, so a late or replayed callback is harmless.
    Non-200 makes Flutterwave retry, so an unverified-yet payment answers 409 and an unknown reference is acknowledged and ignored."""
    from app.services.flutterwave_adapter import verify_hash
    if not verify_hash(request.headers.get("verif-hash"), settings.FLUTTERWAVE_SECRET_HASH):
        return JSONResponse({"status": "error", "message": "bad signature"}, status_code=401)
    try:
        ref = str(((await request.json()).get("data") or {}).get("tx_ref") or "")[:50]
    except (ValueError, AttributeError):
        ref = ""
    exists = (await db.execute(select(CardPayment.id).where(CardPayment.order_tracking_id == ref, CardPayment.provider == "FLUTTERWAVE"))).first() if ref else None
    if exists is None:
        return JSONResponse({"status": "ignored"})
    p = await _handle(db, ref, ref)
    return JSONResponse({"status": "success" if p is not None else "retry"}, status_code=200 if p is not None else 409)


@router.post("/stripe")
async def stripe_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """M60 Stripe webhook. `Stripe-Signature` (HMAC-SHA256 over "<t>.<raw body>" with the endpoint's signing secret, 5 minute window) must verify;
    the event only names a Checkout Session we issued (order_tracking_id = session id) and the settlement comes from re-fetching the Session,
    so a replayed, reordered or late event is harmless. Non-200 makes Stripe retry: an unverified-yet payment answers 409, an unknown session is
    acknowledged and ignored. charge.refunded (a refund made in the Stripe dashboard, full or partial) re-checks the payment it belongs to; the
    company is found by its PaymentIntent. On a multi-company server an event no company could be found for answers 503, so Stripe retries
    it instead of the refund being dropped (INT-R019)."""
    import json
    from app.services.stripe_adapter import verify_signature
    raw = await request.body()
    if not verify_signature(raw, request.headers.get("stripe-signature"), settings.STRIPE_WEBHOOK_SECRET):
        return JSONResponse({"status": "error", "message": "bad signature"}, status_code=401)
    try:
        event = json.loads(raw)
        etype, obj = str(event.get("type") or ""), (event.get("data") or {}).get("object") or {}
    except (ValueError, AttributeError):
        return JSONResponse({"status": "ignored"})
    if etype.startswith("checkout.session."):
        q = select(CardPayment.id).where(CardPayment.order_tracking_id == str(obj.get("id") or ""), CardPayment.provider == "STRIPE")
        ref = str(obj.get("id") or "")
    elif etype == "charge.refunded":
        pi = str(obj.get("payment_intent") or "")
        row = (await db.execute(select(CardPayment.order_tracking_id).where(CardPayment.confirmation_code == pi, CardPayment.provider == "STRIPE"))).first() if pi else None
        ref = row[0] if row else ""
        q = select(CardPayment.id).where(CardPayment.order_tracking_id == ref, CardPayment.provider == "STRIPE")
    else:
        return JSONResponse({"status": "ignored"})
    if not ref or (await db.execute(q)).first() is None:
        from app.core.public_resolver import NIL
        from app.core.tenant_context import current_company_id
        if current_company_id.get() == NIL:
            return JSONResponse({"status": "retry", "message": "no company found for this event"}, status_code=503)
        return JSONResponse({"status": "ignored"})
    # a signed refund event changes a payment we may have checked seconds ago: always ask Stripe again (INT-R019)
    p = await _handle(db, ref, "", force=etype == "charge.refunded")
    return JSONResponse({"status": "success" if p is not None else "retry"}, status_code=200 if p is not None else 409)
