"""Safaricom Daraja simulator: OAuth, STK Push (Lipa Na M-Pesa Online) and the STK Push Query (M52.S01.T016).

Contracts followed (Safaricom Daraja public documentation):
- GET  /oauth/v1/generate?grant_type=client_credentials   Basic auth -> {"access_token", "expires_in": "3599"}
- POST /mpesa/stkpush/v1/processrequest   Bearer; BusinessShortCode, Password, Timestamp, TransactionType, Amount, PartyA, PartyB,
  PhoneNumber, CallBackURL, AccountReference, TransactionDesc -> {MerchantRequestID, CheckoutRequestID, ResponseCode "0",
  ResponseDescription, CustomerMessage}
- POST /mpesa/stkpushquery/v1/query   Bearer; BusinessShortCode, Password = base64(shortcode + passkey + timestamp), Timestamp
  (YYYYMMDDHHMMSS), CheckoutRequestID -> {ResponseCode, ResponseDescription, MerchantRequestID, CheckoutRequestID, ResultCode,
  ResultDesc}. A push still being processed answers HTTP 500 {errorCode "500.001.1001", errorMessage "The transaction is being processed"}.

- POST /mpesa/reversal/v1/request   Bearer; Initiator, SecurityCredential, CommandID "TransactionReversal", TransactionID (receipt), Amount,
  ReceiverParty (shortcode), RecieverIdentifierType "11", ResultURL, QueueTimeOutURL, Remarks, Occasion -> {OriginatorConversationID,
  ConversationID, ResponseCode "0", ResponseDescription "Accept the service request successfully."}; the outcome is NOT in this answer:
  GET /_control/reversal_result/{OriginatorConversationID}?code=0 returns the body Daraja would later POST to ResultURL
  ({"Result": {ResultType, ResultCode, ResultDesc, OriginatorConversationID, ConversationID, TransactionID, ResultParameters}}).

Fault injection: POST /_control/outcome {"checkout_id": ..., "code": "pending" | <ResultCode as string>} (default for a new push is pending);
POST /_control/reset. Synthetic data only.
"""
from __future__ import annotations

import base64
import re
import secrets
from typing import Optional

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

SHORTCODE = "174379"
PASSKEY = "sim-passkey-povu"
CONSUMER_KEY, CONSUMER_SECRET = "sim-consumer-key", "sim-consumer-secret"
RESULT_TEXT = {"0": "The service request is processed successfully.", "1032": "Request cancelled by user",
               "1037": "DS timeout user cannot be reached", "17": "Rule limited", "1": "The balance is insufficient for the transaction"}


def sim_settings(base: str) -> dict:
    return {"MPESA_CONSUMER_KEY": CONSUMER_KEY, "MPESA_CONSUMER_SECRET": CONSUMER_SECRET, "MPESA_SHORTCODE": SHORTCODE,
            "MPESA_PASSKEY": PASSKEY, "MPESA_BASE_URL_OVERRIDE": base.rstrip("/")}


def reversal_settings() -> dict:
    return {"MPESA_INITIATOR_NAME": "povu-sim-initiator", "MPESA_SECURITY_CREDENTIAL": "sim-credential-base64",
            "MPESA_REVERSAL_RESULT_URL": "http://erp.test/api/v1/integrations/mpesa/reversal-result", "MPESA_CALLBACK_SECRET": "sim-cb-secret"}


def make_app() -> FastAPI:
    app = FastAPI()
    pushes: dict[str, dict] = {}
    outcome: dict[str, str] = {}
    calls: list[dict] = []

    def err(status: int, code: str, msg: str):
        return JSONResponse({"requestId": secrets.token_hex(6), "errorCode": code, "errorMessage": msg}, status_code=status)

    @app.get("/oauth/v1/generate")
    async def token(authorization: Optional[str] = Header(None), grant_type: str = ""):
        want = "Basic " + base64.b64encode(f"{CONSUMER_KEY}:{CONSUMER_SECRET}".encode()).decode()
        if grant_type != "client_credentials" or authorization != want:
            return err(400, "400.008.01", "Invalid Authentication passed")
        return {"access_token": "sim-" + secrets.token_hex(8), "expires_in": "3599"}

    def _auth(authorization: Optional[str]):
        return None if (authorization or "").startswith("Bearer sim-") else err(401, "404.001.04", "Invalid Authentication passed")

    def _password_ok(b: dict) -> bool:
        ts = str(b.get("Timestamp", ""))
        return bool(re.fullmatch(r"\d{14}", ts)) and b.get("BusinessShortCode") == SHORTCODE and \
            b.get("Password") == base64.b64encode(f"{SHORTCODE}{PASSKEY}{ts}".encode()).decode()

    @app.post("/mpesa/stkpush/v1/processrequest")
    async def push(request: Request, authorization: Optional[str] = Header(None)):
        bad = _auth(authorization)
        if bad:
            return bad
        b = await request.json()
        if not _password_ok(b):
            return err(400, "400.002.02", "Bad Request - Invalid Password")
        for f in ("Amount", "PartyA", "PartyB", "PhoneNumber", "CallBackURL", "AccountReference", "TransactionType"):
            if not b.get(f):
                return err(400, "400.002.02", f"Bad Request - Invalid {f}")
        cid = "ws_CO_" + secrets.token_hex(10)
        pushes[cid] = {"merchant": "mr-" + secrets.token_hex(5), "amount": b["Amount"], "reference": b["AccountReference"]}
        return {"MerchantRequestID": pushes[cid]["merchant"], "CheckoutRequestID": cid, "ResponseCode": "0",
                "ResponseDescription": "Success. Request accepted for processing", "CustomerMessage": "Success. Request accepted for processing"}

    @app.post("/mpesa/stkpushquery/v1/query")
    async def query(request: Request, authorization: Optional[str] = Header(None)):
        bad = _auth(authorization)
        if bad:
            return bad
        b = await request.json()
        calls.append(b)
        if not _password_ok(b):
            return err(400, "400.002.02", "Bad Request - Invalid Password")
        cid = b.get("CheckoutRequestID")
        if cid not in pushes:
            return err(400, "400.002.02", "Bad Request - Invalid CheckoutRequestID")
        code = outcome.get(cid, "pending")
        if code == "pending":
            return err(500, "500.001.1001", "The transaction is being processed")
        return {"ResponseCode": "0", "ResponseDescription": "The service request has been accepted successfully",
                "MerchantRequestID": pushes[cid]["merchant"], "CheckoutRequestID": cid, "ResultCode": code,
                "ResultDesc": RESULT_TEXT.get(code, "Request failed")}

    reversals: dict[str, dict] = {}

    @app.post("/mpesa/reversal/v1/request")
    async def reversal(request: Request, authorization: Optional[str] = Header(None)):
        bad = _auth(authorization)
        if bad:
            return bad
        b = await request.json()
        calls.append(b)
        for f in ("Initiator", "SecurityCredential", "TransactionID", "Amount", "ResultURL", "QueueTimeOutURL", "Remarks"):
            if not b.get(f):
                return err(400, "400.002.02", f"Bad Request - Invalid {f}")
        if b.get("CommandID") != "TransactionReversal" or b.get("ReceiverParty") != SHORTCODE or b.get("RecieverIdentifierType") != "11":
            return err(400, "400.002.02", "Bad Request - Invalid CommandID, ReceiverParty or RecieverIdentifierType")
        oc = "rev-sim-" + secrets.token_hex(6)
        reversals[oc] = {"conversation": "AG_" + secrets.token_hex(8), "receipt": b["TransactionID"], "amount": b["Amount"], "result_url": b["ResultURL"]}
        return {"OriginatorConversationID": oc, "ConversationID": reversals[oc]["conversation"], "ResponseCode": "0",
                "ResponseDescription": "Accept the service request successfully."}

    @app.get("/_control/reversal_result/{oc}")
    async def reversal_result(oc: str, code: str = "0"):
        r = reversals[oc]
        ok = code == "0"
        return {"Result": {"ResultType": 0, "ResultCode": int(code), "OriginatorConversationID": oc, "ConversationID": r["conversation"],
                           "ResultDesc": "The service request is processed successfully." if ok else "The initiator information is invalid.",
                           "TransactionID": "SIMREV" + secrets.token_hex(3).upper(),
                           "ResultParameters": {"ResultParameter": [{"Key": "DebitAccountBalance", "Value": "Utility Account|KES|0.00|0.00|0.00|0.00"},
                                                                    {"Key": "Amount", "Value": r["amount"]},
                                                                    {"Key": "TransCompletedTime", "Value": "20261129120000"},
                                                                    {"Key": "OriginalTransactionID", "Value": r["receipt"]},
                                                                    {"Key": "Charge", "Value": 0}]} if ok else None}}

    @app.post("/_control/outcome")
    async def set_outcome(request: Request):
        b = await request.json()
        outcome[b["checkout_id"]] = str(b["code"])
        return {"ok": True}

    @app.post("/_control/reset")
    async def reset():
        pushes.clear(), outcome.clear(), calls.clear(), reversals.clear()
        return {"ok": True}

    @app.get("/_control/calls")
    async def get_calls():
        return calls

    return app
