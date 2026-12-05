"""Local simulator for M56.S04.T002 SMS: Twilio Programmable Messaging and Africa's Talking bulk SMS. Synthetic only, never a carrier.

Contracts followed (public docs, 2026-12):
- Twilio POST /2010-04-01/Accounts/{sid}/Messages.json (HTTP Basic sid:token; To, From, Body) -> 201 {"sid": "SM..", "status":
  "queued", "price": null, "price_unit": "USD"}; errors {"code", "message", "more_info", "status"} (21211 invalid To = 400).
- Africa's Talking POST /version1/messaging (header apiKey; form username, to, message[, from]) -> 201 {"SMSMessageData":
  {"Message": "Sent to 1/1 Total Cost: KES 0.8000", "Recipients": [{"statusCode": 101, "number", "status": "Success",
  "cost": "KES 0.8000", "messageId": "ATXid_.."}]}}; statusCode 406 = UserInBlacklist, 403 = InvalidPhoneNumber.
Fault injection: POST /_control {"faults": [500, 503, "timeout", 406, ...]} consumed one per send; GET /_control/calls lists sends.
"""
from __future__ import annotations

import base64
import secrets
from typing import Optional

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

ACCOUNT_SID = "ACsimulatedsms0000000000000000001"
AUTH_TOKEN = "sim-sms-token"
AT_USER = "povu-sim"
AT_KEY = "sim-at-key"
SENDER = "+254700000009"


def sim_settings(base: str, provider: str = "twilio") -> dict:
    base = base.rstrip("/")
    if provider == "africastalking":
        return {"SMS_PROVIDER": "africastalking", "SMS_ACCOUNT_SID": AT_USER, "SMS_AUTH_TOKEN": AT_KEY, "SMS_SENDER_ID": "POVU",
                "SMS_AT_BASE_URL": f"{base}/at"}
    return {"SMS_PROVIDER": "twilio", "SMS_ACCOUNT_SID": ACCOUNT_SID, "SMS_AUTH_TOKEN": AUTH_TOKEN, "SMS_SENDER_ID": SENDER,
            "SMS_TWILIO_BASE_URL": f"{base}/twilio"}


def create_app() -> FastAPI:
    app = FastAPI()
    state: dict = {"faults": [], "calls": []}

    @app.post("/_control")
    async def control(request: Request):
        body = await request.json()
        state["faults"] = list(body.get("faults", []))
        if body.get("reset"):
            state["calls"] = []
        return {"ok": True}

    @app.get("/_control/calls")
    async def calls():
        return state["calls"]

    def fault():
        if not state["faults"]:
            return None
        f = state["faults"].pop(0)
        if f == "timeout":
            raise httpx.ReadTimeout("simulated timeout")
        return f

    @app.post("/twilio/2010-04-01/Accounts/{sid}/Messages.json")
    async def twilio(sid: str, request: Request, authorization: Optional[str] = Header(None)):
        want = "Basic " + base64.b64encode(f"{ACCOUNT_SID}:{AUTH_TOKEN}".encode()).decode()
        if sid != ACCOUNT_SID or authorization != want:
            return JSONResponse({"code": 20003, "message": "Authenticate", "status": 401}, 401)
        form = dict(await request.form())
        f = fault()
        if isinstance(f, int) and f >= 400:
            return JSONResponse({"code": 21211 if f == 400 else 20500, "message": "simulated", "status": f}, f)
        if not str(form.get("To", "")).startswith("+") or not form.get("Body"):
            return JSONResponse({"code": 21211, "message": "The 'To' number is not a valid phone number.", "status": 400}, 400)
        msid = "SM" + secrets.token_hex(16)
        state["calls"].append({"provider": "twilio", "to": form["To"], "body": form["Body"], "id": msid})
        return JSONResponse({"sid": msid, "status": "queued", "to": form["To"], "price": None, "price_unit": "USD"}, 201)

    @app.post("/at/version1/messaging")
    async def at(request: Request, apikey: Optional[str] = Header(None)):
        form = dict(await request.form())
        if apikey != AT_KEY or form.get("username") != AT_USER:
            return JSONResponse({"error": "The supplied authentication is invalid"}, 401)
        f = fault()
        if isinstance(f, int) and f >= 500:
            return JSONResponse({"error": "simulated"}, f)
        to = str(form.get("to", ""))
        if f == 406:
            rec = {"statusCode": 406, "number": to, "status": "UserInBlacklist", "cost": "0", "messageId": "None"}
        else:
            rec = {"statusCode": 101, "number": to, "status": "Success", "cost": "KES 0.8000", "messageId": "ATXid_" + secrets.token_hex(8)}
            state["calls"].append({"provider": "africastalking", "to": to, "body": form.get("message"), "id": rec["messageId"]})
        return JSONResponse({"SMSMessageData": {"Message": "Sent to 1/1 Total Cost: KES 0.8000", "Recipients": [rec]}}, 201)

    return app
