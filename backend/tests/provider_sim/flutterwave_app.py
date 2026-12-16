"""Flutterwave v3 simulator (M52 R-E22), synthetic, local only. Contract per the Flutterwave API v3 reference:
  POST /v3/payments  (Bearer secret key)  {tx_ref, amount, currency, redirect_url, customer{email, phonenumber, name}, customizations}
       -> {"status": "success", "message": "Hosted Link", "data": {"link": ...}}
  GET  /v3/transactions/verify_by_reference?tx_ref=  -> {"status": "success", "message": "Transaction fetched successfully",
       "data": {id, tx_ref, flw_ref, amount, currency, charged_amount, status successful|failed|pending, payment_type, processor_response}};
       an unpaid reference answers {"status": "error", "message": "No transaction was found for this reference", "data": null}
  POST /v3/transactions/{id}/refund {"amount": n} -> {"status": "success", "message": "Transaction refund initiated",
       "data": {id, tx_id, amount_refunded, status "completed"}}; refunding twice or more than the amount answers status "error".
  Webhook body Flutterwave would POST: {"event": "charge.completed", "data": {id, tx_ref, flw_ref, amount, currency, status}} with header
       verif-hash = the dashboard secret hash (GET /_sim/webhook/{tx_ref} returns body + header for tests).
Controls (not Flutterwave): POST /_sim/pay {tx_ref, outcome: successful|failed|pending, amount?, currency?} is the payer's result on the hosted page.
"""
from __future__ import annotations

import secrets
from typing import Optional

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

SIM_PUBLIC, SIM_SECRET, SIM_HASH = "FLWPUBK_TEST-povu-sim", "FLWSECK_TEST-povu-sim", "povu-sim-secret-hash"
BASE = "http://flutterwave-sim.test/v3"


def create_flutterwave_app() -> FastAPI:
    app = FastAPI()
    st = app.state.sim = {"orders": {}, "txns": {}, "calls": []}

    def _bad_auth(authorization: Optional[str]):
        if authorization != f"Bearer {SIM_SECRET}":
            return JSONResponse({"status": "error", "message": "Invalid authorization key", "data": None}, status_code=401)
        return None

    @app.post("/v3/payments")
    async def payments(request: Request, authorization: Optional[str] = Header(None)):
        if (bad := _bad_auth(authorization)):
            return bad
        b = await request.json()
        st["calls"].append(("POST", "/v3/payments"))
        cust = b.get("customer") or {}
        if not (b.get("tx_ref") and b.get("amount") and b.get("currency") and b.get("redirect_url") and (cust.get("email") or cust.get("phonenumber"))):
            return JSONResponse({"status": "error", "message": "tx_ref, amount, currency, redirect_url and customer are required", "data": None}, status_code=400)
        if b["tx_ref"] in st["orders"]:
            return JSONResponse({"status": "error", "message": "Transaction reference already used", "data": None}, status_code=400)
        st["orders"][b["tx_ref"]] = {"amount": float(b["amount"]), "currency": b["currency"], "outcome": None}
        return {"status": "success", "message": "Hosted Link",
                "data": {"link": f"https://checkout.flutterwave.com/v3/hosted/pay/{secrets.token_hex(8)}"}}

    @app.get("/v3/balances")
    async def balances(authorization: Optional[str] = Header(None)):
        if (bad := _bad_auth(authorization)):
            return bad
        st["calls"].append(("GET", "/v3/balances"))
        return {"status": "success", "message": "Balances fetched", "data": [{"currency": "KES", "available_balance": 0}]}

    @app.get("/v3/transactions/verify_by_reference")
    async def verify(tx_ref: str = "", authorization: Optional[str] = Header(None)):
        if (bad := _bad_auth(authorization)):
            return bad
        st["calls"].append(("GET", "verify_by_reference"))
        t = st["txns"].get(tx_ref)
        if t is None:
            return JSONResponse({"status": "error", "message": "No transaction was found for this reference", "data": None}, status_code=400)
        return {"status": "success", "message": "Transaction fetched successfully", "data": {
            "id": t["id"], "tx_ref": tx_ref, "flw_ref": t["flw_ref"], "amount": t["amount"], "currency": t["currency"],
            "charged_amount": t["amount"], "status": t["status"], "payment_type": "card",
            "processor_response": "Approved. Successful" if t["status"] == "successful" else "Do not honour"}}

    @app.post("/v3/transactions/{tid}/refund")
    async def refund(tid: int, request: Request, authorization: Optional[str] = Header(None)):
        if (bad := _bad_auth(authorization)):
            return bad
        b = await request.json()
        st["calls"].append(("POST", f"/v3/transactions/{tid}/refund"))
        t = next((x for x in st["txns"].values() if x["id"] == tid), None)
        if t is None or t["status"] != "successful":
            return JSONResponse({"status": "error", "message": "Transaction not found or not successful", "data": None}, status_code=400)
        amt = float(b.get("amount") or t["amount"])
        if t.get("refunded") or amt <= 0 or amt > t["amount"]:
            return JSONResponse({"status": "error", "message": "Refund amount invalid or transaction already refunded", "data": None}, status_code=400)
        t["refunded"] = amt
        return {"status": "success", "message": "Transaction refund initiated",
                "data": {"id": 90000 + tid, "tx_id": tid, "amount_refunded": amt, "status": "completed"}}

    @app.post("/_sim/pay")
    async def sim_pay(request: Request):
        b = await request.json()
        o = st["orders"][b["tx_ref"]]
        if b["outcome"] == "pending":
            return {"ok": True}
        st["txns"][b["tx_ref"]] = {"id": 1000 + len(st["txns"]), "flw_ref": "FLW-SIM-" + secrets.token_hex(4).upper(),
                                   "amount": float(b.get("amount", o["amount"])), "currency": b.get("currency", o["currency"]),
                                   "status": b["outcome"]}
        return {"ok": True, "id": st["txns"][b["tx_ref"]]["id"]}

    @app.get("/_sim/webhook/{tx_ref}")
    async def sim_webhook(tx_ref: str):
        t = st["txns"].get(tx_ref, {"id": 0, "flw_ref": "", "amount": 0, "currency": "", "status": "pending"})
        return {"headers": {"verif-hash": SIM_HASH},
                "body": {"event": "charge.completed", "data": {"id": t["id"], "tx_ref": tx_ref, "flw_ref": t["flw_ref"], "amount": t["amount"],
                                                                "currency": t["currency"], "status": t["status"]}}}

    return app
