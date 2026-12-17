"""M60 Stripe adapter, the third hosted-checkout provider behind card_payment_service (next to Pesapal and Flutterwave).

Contract (Stripe API, https://docs.stripe.com/api): base https://api.stripe.com, `Authorization: Bearer <secret key>` (sk_test_... / sk_live_...),
form-encoded bodies, `Idempotency-Key` on POST. Hosted card page = Checkout Session (mode=payment), which creates the PaymentIntent:
  POST /v1/checkout/sessions  mode, client_reference_id, customer_email, success_url / cancel_url, line_items[0][price_data][currency|unit_amount|
       product_data][name], line_items[0][quantity], payment_intent_data[metadata][merchant_reference]  -> {id: cs_..., url}
  GET  /v1/checkout/sessions/{id}?expand[]=payment_intent.latest_charge -> {status open|complete|expired, payment_status paid|unpaid|
       no_payment_required, amount_total (minor units), currency, client_reference_id, payment_intent{id, status, latest_charge{refunded,
       amount_refunded, payment_method_details{type}}}}
  POST /v1/refunds  payment_intent, amount (minor units), reason  -> {id, status succeeded|pending|failed|requires_action}
Money is in minor units (KES and USD both have 2 decimals). Webhook: POST of the Event JSON with header
  Stripe-Signature: t=<unix>,v1=<hex>[,v1=<hex>...]; v1 = HMAC-SHA256(whsec_ secret, f"{t}.{raw body}"); reject when |now - t| > 300 s.
The event is only a hint (checkout.session.completed / async_payment_succeeded / async_payment_failed / expired name our Session id):
the endpoint re-fetches the Session and settles on that answer alone (card_payment_service.refresh).
tracking id = Checkout Session id; confirmation_code = PaymentIntent id (needed to refund). Every call goes through provider_client.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from decimal import Decimal
from typing import Optional

import httpx

from app.core.provider_http import EgressBlocked, provider_client
from app.services.card_payment_service import CardError, ProviderUnknown

STRIPE_BASE = "https://api.stripe.com"
API_VERSION = "2024-06-20"
TOLERANCE_S = 300


def minor(amount: Decimal) -> int:
    return int((Decimal(amount) * 100).quantize(Decimal("1")))


def verify_signature(raw_body: bytes, header: Optional[str], secret: str, now: Optional[float] = None) -> bool:
    """Stripe-Signature check: any v1 value equal to HMAC-SHA256(secret, "<t>.<body>") within the 5 minute window; unset secret rejects all."""
    if not secret or not header:
        return False
    parts = [p.split("=", 1) for p in header.split(",") if "=" in p]
    ts = next((v for k, v in parts if k.strip() == "t"), "")
    sigs = [v.strip() for k, v in parts if k.strip() == "v1"]
    try:
        if abs((now if now is not None else time.time()) - int(ts)) > TOLERANCE_S:
            return False
    except ValueError:
        return False
    want = hmac.new(secret.encode(), ts.encode() + b"." + raw_body, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(want, s) for s in sigs)


class Stripe:
    name = "STRIPE"

    def __init__(self, base_url: str, publishable_key: str, secret_key: str):
        self.base, self.public_key, self.secret = base_url.rstrip("/"), publishable_key, secret_key

    async def _call(self, method: str, path: str, *, retry: bool, idem: Optional[str] = None, **kw) -> dict:
        tries = 3 if retry else 1
        headers = {"Authorization": f"Bearer {self.secret}", "Stripe-Version": API_VERSION, "Accept": "application/json"}
        if idem:
            headers["Idempotency-Key"] = idem
        async with provider_client() as client:
            for i in range(tries):
                try:
                    r = await client.request(method, self.base + path, headers=headers, **kw)
                except EgressBlocked as e:
                    raise CardError(503, str(e)) from None
                except httpx.TransportError as e:
                    if i == tries - 1:
                        raise ProviderUnknown(f"No answer from Stripe ({type(e).__name__}).") from None
                    await asyncio.sleep(0.2 * 2 ** i)
                    continue
                if r.status_code in (401, 403):
                    raise CardError(502, "Stripe refused our secret key.")
                if (r.status_code >= 500 or r.status_code == 429) and i < tries - 1:
                    await asyncio.sleep(0.2 * 2 ** i)
                    continue
                try:
                    body = r.json()
                except ValueError:
                    raise CardError(502, "Stripe answered with something that is not JSON.") from None
                if r.status_code >= 400:
                    msg = str((body.get("error") or {}).get("message") or f"HTTP {r.status_code}")[:150] if isinstance(body, dict) else f"HTTP {r.status_code}"
                    raise CardError(422 if r.status_code < 500 else 502, f"Stripe: {msg}")   # 422 = Stripe rejected the request itself
                return body
        raise ProviderUnknown("No answer from Stripe.")

    async def create_order(self, *, reference, amount, currency, description, callback_url, email, phone, name) -> dict:
        sep = "&" if "?" in callback_url else "?"
        ret = f"{callback_url}{sep}OrderTrackingId={{CHECKOUT_SESSION_ID}}&OrderMerchantReference={reference}"
        form = {"mode": "payment", "client_reference_id": reference, "success_url": ret, "cancel_url": ret,
                "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": currency.lower(),
                "line_items[0][price_data][unit_amount]": str(minor(amount)),
                "line_items[0][price_data][product_data][name]": description[:100] or "POVU invoice",
                "payment_intent_data[metadata][merchant_reference]": reference, "metadata[merchant_reference]": reference}
        if email:
            form["customer_email"] = email
        d = await self._call("POST", "/v1/checkout/sessions", retry=True, idem=f"povu-{reference}", data=form)   # idempotency key makes a retry safe
        if not d.get("id") or not d.get("url"):
            raise CardError(502, "Stripe did not return a checkout page.")
        return {"tracking_id": d["id"], "redirect_url": d["url"]}

    async def status(self, tracking_id: str) -> dict:
        d = await self._call("GET", f"/v1/checkout/sessions/{tracking_id}", retry=True,
                             params=[("expand[]", "payment_intent.latest_charge")])
        pi = d.get("payment_intent") if isinstance(d.get("payment_intent"), dict) else {}
        charge = pi.get("latest_charge") if isinstance(pi.get("latest_charge"), dict) else {}
        amount = Decimal(str(d.get("amount_total") or 0)) / 100
        paid = d.get("payment_status") == "paid" or pi.get("status") == "succeeded"
        refunded = amount if charge.get("refunded") else Decimal(str(charge.get("amount_refunded") or 0)) / 100
        if paid and refunded > 0:          # a partial refund leaves charge.refunded false: still a reversal, of amount_refunded
            state = "REVERSED"
            text = "refunded" if refunded >= amount else f"partly refunded: {refunded.quantize(Decimal('0.01'))} of {amount.quantize(Decimal('0.01'))}"
        elif paid:
            state, text = "COMPLETED", "paid"
        elif d.get("status") == "expired" or pi.get("status") == "canceled":
            state, text = "FAILED", str(d.get("status") or pi.get("status"))
        else:
            state, text = "PENDING", "Awaiting payment"
        method = (charge.get("payment_method_details") or {}).get("type") or (d.get("payment_method_types") or [None])[0]
        return {"state": state, "code": 0, "description": text, "confirmation_code": pi.get("id"),
                "method": str(method)[:40] if method else None, "amount": amount.quantize(Decimal("0.01")),
                "currency": str(d.get("currency") or "").upper(), "merchant_reference": d.get("client_reference_id"),
                "refunded_amount": refunded.quantize(Decimal("0.01")) if state == "REVERSED" else None}

    async def refund(self, *, confirmation_code, amount, username, remarks, idempotency_key=None) -> tuple[bool, str]:
        try:
            d = await self._call("POST", "/v1/refunds", retry=False, idem=idempotency_key, data={
                "payment_intent": confirmation_code, "amount": str(minor(amount)), "reason": "requested_by_customer",
                "metadata[remarks]": remarks[:200]})
        except CardError as e:
            if e.status == 422:                                   # e.g. more than is left to refund: a refusal, not an unknown outcome
                return False, str(e)[:255]
            raise
        status = str(d.get("status") or "")
        if status in ("failed", "canceled"):
            return False, f"Stripe refund {status}: {d.get('failure_reason') or ''}"[:255]
        return True, f"{'succeeded' if status == 'succeeded' else status or 'pending'}: refund {d.get('id') or ''}".strip()[:255]
