"""Stripe API simulator (M60), synthetic, local only. Contract per https://docs.stripe.com/api :
  Authorization: Bearer sk_test_povu_sim ; form-encoded bodies ; 401 {"error": {"type": "invalid_request_error", "message": "Invalid API Key provided"}}
  POST /v1/checkout/sessions (mode=payment, client_reference_id, success_url, line_items[0][price_data][currency|unit_amount], ...)
       -> {"id": "cs_test_...", "object": "checkout.session", "url": "https://checkout.stripe.com/c/pay/cs_test_...", "status": "open",
           "payment_status": "unpaid", "amount_total": minor, "currency": "kes"}; the same Idempotency-Key returns the same session
  GET  /v1/checkout/sessions/{id} (expand[]=payment_intent.latest_charge) -> session with payment_intent{id, status, latest_charge{refunded,
       amount_refunded, payment_method_details{type}}}
  POST /v1/refunds (payment_intent, amount) -> {"id": "re_...", "status": "succeeded"}; over-refund -> 400 charge_already_refunded;
       the same Idempotency-Key returns the first refund again (no second refund)
Controls (not Stripe): POST /_sim/pay {session, outcome: paid|expired|async_pending} ; GET /_sim/event/{session}?type= returns a signed webhook
(header Stripe-Signature, body) using SIM_WHSEC.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from typing import Optional
from urllib.parse import parse_qsl

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

SIM_SK, SIM_PK, SIM_WHSEC = "sk_test_povu_sim_0123456789", "pk_test_povu_sim_0123456789", "whsec_povu_sim_secret"
BASE = "http://stripe-sim.test"


def sign(body: bytes, secret: str = SIM_WHSEC, ts: Optional[int] = None) -> str:
    ts = int(time.time()) if ts is None else ts
    return f"t={ts},v1=" + hmac.new(secret.encode(), str(ts).encode() + b"." + body, hashlib.sha256).hexdigest()


def create_stripe_app() -> FastAPI:
    app = FastAPI()
    st = app.state.sim = {"sessions": {}, "idem": {}, "refunds": [], "calls": []}

    def _bad(authorization: Optional[str]):
        if authorization != f"Bearer {SIM_SK}":
            return JSONResponse({"error": {"type": "invalid_request_error", "message": "Invalid API Key provided"}}, status_code=401)
        return None

    def _view(s: dict, expand: bool) -> dict:
        out = {k: v for k, v in s.items() if not k.startswith("_")}
        if expand and s["_pi"]:
            out["payment_intent"] = {"id": s["_pi"], "status": s["_pi_status"], "latest_charge": {
                "id": "ch_" + s["_pi"][3:], "refunded": s["_refunded"] >= s["amount_total"] > 0, "amount_refunded": s["_refunded"],
                "payment_method_details": {"type": "card"}} if s["_pi_status"] == "succeeded" else None}
        return out

    @app.post("/v1/checkout/sessions")
    async def create(request: Request, authorization: Optional[str] = Header(None), idempotency_key: Optional[str] = Header(None)):
        if (bad := _bad(authorization)):
            return bad
        f = dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))
        st["calls"].append(("POST", "/v1/checkout/sessions"))
        if idempotency_key and idempotency_key in st["idem"]:
            return _view(st["sessions"][st["idem"][idempotency_key]], False)
        need = ("mode", "client_reference_id", "success_url", "line_items[0][price_data][currency]", "line_items[0][price_data][unit_amount]")
        if any(not f.get(k) for k in need):
            return JSONResponse({"error": {"type": "invalid_request_error", "message": "Missing required param"}}, status_code=400)
        sid = "cs_test_" + secrets.token_hex(12)
        st["sessions"][sid] = {"id": sid, "object": "checkout.session", "url": f"https://checkout.stripe.com/c/pay/{sid}", "status": "open",
                               "payment_status": "unpaid", "amount_total": int(f["line_items[0][price_data][unit_amount]"]),
                               "currency": f["line_items[0][price_data][currency]"], "client_reference_id": f["client_reference_id"],
                               "payment_method_types": ["card"], "_pi": None, "_pi_status": None, "_refunded": 0}
        if idempotency_key:
            st["idem"][idempotency_key] = sid
        return _view(st["sessions"][sid], False)

    @app.get("/v1/balance")
    async def balance(authorization: Optional[str] = Header(None)):
        if (bad := _bad(authorization)):
            return bad
        st["calls"].append(("GET", "/v1/balance"))
        return {"object": "balance", "available": [{"amount": 0, "currency": "usd"}], "livemode": False}

    @app.get("/v1/checkout/sessions/{sid}")
    async def get(sid: str, request: Request, authorization: Optional[str] = Header(None)):
        if (bad := _bad(authorization)):
            return bad
        s = st["sessions"].get(sid)
        if s is None:
            return JSONResponse({"error": {"type": "invalid_request_error", "code": "resource_missing", "message": f"No such checkout.session: '{sid}'"}}, status_code=404)
        st["calls"].append(("GET", "session"))
        return _view(s, "payment_intent.latest_charge" in request.query_params.getlist("expand[]") or "payment_intent" in request.query_params.getlist("expand[]"))

    @app.post("/v1/refunds")
    async def refund(request: Request, authorization: Optional[str] = Header(None), idempotency_key: Optional[str] = Header(None)):
        if (bad := _bad(authorization)):
            return bad
        if idempotency_key and ("refund", idempotency_key) in st["idem"]:      # Stripe replays the first answer for a reused key
            return st["idem"][("refund", idempotency_key)]
        f = dict(parse_qsl((await request.body()).decode()))
        s = next((x for x in st["sessions"].values() if x["_pi"] == f.get("payment_intent")), None)
        amt = int(f.get("amount") or 0)
        if s is None or s["_pi_status"] != "succeeded":
            return JSONResponse({"error": {"type": "invalid_request_error", "message": "No such payment_intent"}}, status_code=404)
        if amt <= 0 or s["_refunded"] + amt > s["amount_total"]:
            return JSONResponse({"error": {"type": "invalid_request_error", "code": "charge_already_refunded",
                                           "message": "Refund amount is greater than unrefunded amount on charge"}}, status_code=400)
        s["_refunded"] += amt
        st["refunds"].append(amt)
        out = {"id": "re_" + secrets.token_hex(6), "object": "refund", "status": "succeeded", "amount": amt}
        if idempotency_key:
            st["idem"][("refund", idempotency_key)] = out
        return out

    @app.post("/_sim/pay")
    async def pay(request: Request):
        b = await request.json()
        s = st["sessions"][b["session"]]
        if b["outcome"] == "paid":
            s.update(status="complete", payment_status="paid", _pi="pi_" + secrets.token_hex(8), _pi_status="succeeded")
            if "amount" in b:
                s["amount_total"] = b["amount"]
        elif b["outcome"] == "expired":
            s.update(status="expired")
        return {"ok": True, "payment_intent": s["_pi"]}

    @app.get("/_sim/event/{sid}")
    async def event(sid: str, type: str = "checkout.session.completed"):
        s = st["sessions"][sid]
        body = json.dumps({"id": "evt_" + secrets.token_hex(6), "object": "event", "type": type,
                           "data": {"object": {**_view(s, False), "payment_intent": s["_pi"]} if type.startswith("checkout") else
                                    {"id": "ch_x", "payment_intent": s["_pi"], "refunded": True}}})
        return {"headers": {"Stripe-Signature": sign(body.encode())}, "body": body}

    return app
