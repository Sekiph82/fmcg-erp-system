"""Flutterwave v3 adapter (M52 R-E22), the second hosted-checkout provider behind card_payment_service.

Official contract (Flutterwave API v3 reference, https://developer.flutterwave.com/v3.0/docs):
  Base https://api.flutterwave.com/v3, header Authorization: Bearer <secret key> (test keys FLWSECK_TEST-..., live FLWSECK-...).
  POST /payments {tx_ref, amount, currency, redirect_url, customer{email, phonenumber, name}, customizations{title, description}}
       -> {"status": "success", "message": "Hosted Link", "data": {"link": "https://checkout.flutterwave.com/v3/hosted/pay/..."}}
  GET  /transactions/verify_by_reference?tx_ref=  -> {"status": "success", "data": {id, tx_ref, flw_ref, amount, currency,
       charged_amount, status "successful"|"failed"|"pending", payment_type, processor_response, ...}}
       an unknown reference answers {"status": "error", "message": "No transaction was found for this reference", "data": null}
  POST /transactions/{id}/refund {"amount": n} -> {"status": "success", "message": "Transaction refund initiated",
       "data": {id, tx_id, amount_refunded, status "completed"|"pending", ...}}
  Webhook: Flutterwave POSTs {"event": "charge.completed", "data": {id, tx_ref, flw_ref, amount, currency, status, ...}} with the header
       `verif-hash` equal to the secret hash configured on the dashboard (plain equality, not an HMAC). The payload is only a hint:
       the endpoint re-verifies through verify_by_reference and settles on that answer alone (card_payment_service.refresh).
tracking id = our tx_ref (Flutterwave issues no id until the payer pays); confirmation_code = Flutterwave's transaction id (needed to refund).
Every call goes through provider_client (egress guard); money is real only through the same LIVE gates as Pesapal.
"""
from __future__ import annotations

import asyncio
import hmac
from decimal import Decimal
from typing import Optional

import httpx

from app.core.provider_http import EgressBlocked, provider_client
from app.services.card_payment_service import CardError, ProviderUnknown

FLW_BASE = "https://api.flutterwave.com/v3"
STATES = {"successful": "COMPLETED", "failed": "FAILED", "pending": "PENDING"}


def verify_hash(sent: Optional[str], configured: str) -> bool:
    """Constant-time check of the webhook's verif-hash header; an unset secret hash rejects everything."""
    return bool(configured) and hmac.compare_digest((sent or "").encode(), configured.encode())


class Flutterwave:
    name = "FLUTTERWAVE"

    def __init__(self, base_url: str, public_key: str, secret_key: str):
        self.base, self.public_key, self.secret = base_url.rstrip("/"), public_key, secret_key

    async def _call(self, method: str, path: str, *, retry: bool, **kw) -> dict:
        tries = 3 if retry else 1
        async with provider_client() as client:
            for i in range(tries):
                try:
                    r = await client.request(method, self.base + path, headers={"Authorization": f"Bearer {self.secret}",
                                                                                "Accept": "application/json"}, **kw)
                except EgressBlocked as e:
                    raise CardError(503, str(e)) from None
                except httpx.TransportError as e:
                    if i == tries - 1:
                        raise ProviderUnknown(f"No answer from Flutterwave ({type(e).__name__}).") from None
                    await asyncio.sleep(0.2 * 2 ** i)
                    continue
                if r.status_code in (401, 403):
                    raise CardError(502, "Flutterwave refused our secret key.")
                if (r.status_code >= 500 or r.status_code == 429) and i < tries - 1:
                    await asyncio.sleep(0.2 * 2 ** i)
                    continue
                try:
                    body = r.json()
                except ValueError:
                    raise CardError(502, "Flutterwave answered with something that is not JSON.") from None
                if r.status_code >= 400 and not (isinstance(body, dict) and body.get("status") == "error"):
                    raise CardError(502, f"Flutterwave answered HTTP {r.status_code}.")
                return body
        raise ProviderUnknown("No answer from Flutterwave.")

    async def create_order(self, *, reference, amount, currency, description, callback_url, email, phone, name) -> dict:
        body = {"tx_ref": reference, "amount": f"{Decimal(amount):.2f}", "currency": currency, "redirect_url": callback_url,
                "customer": {"email": email or "", "phonenumber": phone or "", "name": (name or "Customer")[:100]},
                "customizations": {"title": "POVU", "description": description[:100]}}
        d = await self._call("POST", "/payments", retry=False, json=body)          # not idempotent: never retried
        link = (d.get("data") or {}).get("link")
        if d.get("status") != "success" or not link:
            raise CardError(502, f"Flutterwave did not accept the order: {str(d.get('message'))[:150]}")
        return {"tracking_id": reference, "redirect_url": link}

    async def status(self, tracking_id: str) -> dict:
        d = await self._call("GET", "/transactions/verify_by_reference", retry=True, params={"tx_ref": tracking_id})
        t = d.get("data")
        if d.get("status") != "success" or not t:
            if "no transaction" in str(d.get("message", "")).lower():              # the payer has not reached the payment yet
                return {"state": "PENDING", "code": 0, "description": "Awaiting payment", "confirmation_code": None, "method": None,
                        "amount": Decimal("0.00"), "currency": "", "merchant_reference": tracking_id}
            raise CardError(502, f"Flutterwave verification failed: {str(d.get('message'))[:150]}")
        return {"state": STATES.get(str(t.get("status")).lower(), "INVALID"), "code": 0,
                "description": str(t.get("processor_response") or t.get("status") or "")[:200],
                "confirmation_code": str(t["id"]) if t.get("id") is not None else None,
                "method": str(t["payment_type"])[:40] if t.get("payment_type") else None,
                "amount": Decimal(str(t.get("amount") or 0)).quantize(Decimal("0.01")),
                "currency": str(t.get("currency") or "").upper(), "merchant_reference": t.get("tx_ref")}

    async def refund(self, *, confirmation_code, amount, username, remarks, idempotency_key=None) -> tuple[bool, str]:
        d = await self._call("POST", f"/transactions/{confirmation_code}/refund", retry=False,
                             json={"amount": float(Decimal(amount))})
        data = d.get("data") or {}
        if d.get("status") != "success":
            return False, str(d.get("message") or "refund rejected")[:255]
        return True, f"{data.get('status') or 'pending'}: {d.get('message') or 'refund initiated'}"[:255]
