"""Safaricom Daraja simulator with SEVERAL merchants (M60.G10b: every dealer has its own shortcode and credentials).

Contracts followed (Daraja public documentation), per merchant:
- GET  /oauth/v1/generate?grant_type=client_credentials   Basic consumerKey:consumerSecret -> {"access_token", "expires_in"}; the token belongs to that merchant
- POST /mpesa/stkpush/v1/processrequest   Bearer; BusinessShortCode, Password = base64(shortcode + passkey + Timestamp), Timestamp, TransactionType
  (CustomerPayBillOnline | CustomerBuyGoodsOnline), Amount, PartyA, PartyB, PhoneNumber, CallBackURL, AccountReference, TransactionDesc
  -> {MerchantRequestID, CheckoutRequestID, ResponseCode "0", ResponseDescription, CustomerMessage}
- POST /mpesa/stkpushquery/v1/query   -> {ResultCode, ResultDesc, ...}; HTTP 500 500.001.1001 while the push is still being processed
- POST /mpesa/c2b/v2/registerurl   Bearer; ShortCode, ResponseType, ConfirmationURL, ValidationURL -> {ResponseCode "0", ResponseDescription}

Test controls (not Daraja): POST /_control/outcome {checkout_id, code}; GET /_control/stk_callback/{checkout_id}?amount=&receipt= returns the body
Daraja would POST to the push's CallBackURL (the amount defaults to what was pushed); GET /_control/pushes lists what each merchant was asked;
GET /_control/c2b_urls/{shortcode} the registered C2B addresses; POST /_control/reset. Synthetic data only.
"""
from __future__ import annotations

import base64
import re
import secrets
from typing import Optional

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

RESULT_TEXT = {"0": "The service request is processed successfully.", "1032": "Request cancelled by user",
               "1037": "DS timeout user cannot be reached", "1": "The balance is insufficient for the transaction"}


def make_app(merchants: dict[str, dict]) -> FastAPI:
    """merchants: shortcode -> {"consumer_key", "consumer_secret", "passkey"}."""
    app = FastAPI()
    by_key = {m["consumer_key"]: (code, m) for code, m in merchants.items()}
    tokens: dict[str, str] = {}
    pushes: dict[str, dict] = {}
    outcome: dict[str, str] = {}
    registered: dict[str, dict] = {}

    def err(status: int, code: str, msg: str):
        return JSONResponse({"requestId": secrets.token_hex(6), "errorCode": code, "errorMessage": msg}, status_code=status)

    @app.get("/oauth/v1/generate")
    async def token(authorization: Optional[str] = Header(None), grant_type: str = ""):
        try:
            key, secret = base64.b64decode((authorization or "")[6:]).decode().split(":", 1)
        except (ValueError, UnicodeDecodeError):
            return err(400, "400.008.01", "Invalid Authentication passed")
        hit = by_key.get(key)
        if grant_type != "client_credentials" or hit is None or hit[1]["consumer_secret"] != secret:
            return err(400, "400.008.01", "Invalid Authentication passed")
        t = "sim-" + secrets.token_hex(8)
        tokens[t] = hit[0]
        return {"access_token": t, "expires_in": "3599"}

    def _merchant(authorization: Optional[str]):
        t = (authorization or "")[7:]
        return tokens.get(t)

    def _password_ok(code: str, b: dict) -> bool:
        ts = str(b.get("Timestamp", ""))
        return bool(re.fullmatch(r"\d{14}", ts)) and b.get("BusinessShortCode") == code and \
            b.get("Password") == base64.b64encode(f"{code}{merchants[code]['passkey']}{ts}".encode()).decode()

    @app.post("/mpesa/stkpush/v1/processrequest")
    async def push(request: Request, authorization: Optional[str] = Header(None)):
        code = _merchant(authorization)
        if code is None:
            return err(401, "404.001.04", "Invalid Authentication passed")
        b = await request.json()
        if not _password_ok(code, b):
            return err(400, "400.002.02", "Bad Request - Invalid Password")
        for f in ("Amount", "PartyA", "PartyB", "PhoneNumber", "CallBackURL", "AccountReference", "TransactionType"):
            if not b.get(f):
                return err(400, "400.002.02", f"Bad Request - Invalid {f}")
        if b["TransactionType"] not in ("CustomerPayBillOnline", "CustomerBuyGoodsOnline") or len(str(b["AccountReference"])) > 12:
            return err(400, "400.002.02", "Bad Request - Invalid TransactionType or AccountReference")
        cid = "ws_CO_" + secrets.token_hex(10)
        pushes[cid] = {"merchant_request": "mr-" + secrets.token_hex(5), "shortcode": code, "amount": b["Amount"], "reference": b["AccountReference"],
                       "phone": b["PhoneNumber"], "callback_url": b["CallBackURL"], "type": b["TransactionType"], "party_b": b["PartyB"]}
        return {"MerchantRequestID": pushes[cid]["merchant_request"], "CheckoutRequestID": cid, "ResponseCode": "0",
                "ResponseDescription": "Success. Request accepted for processing", "CustomerMessage": "Success. Request accepted for processing"}

    @app.post("/mpesa/stkpushquery/v1/query")
    async def query(request: Request, authorization: Optional[str] = Header(None)):
        code = _merchant(authorization)
        if code is None:
            return err(401, "404.001.04", "Invalid Authentication passed")
        b = await request.json()
        if not _password_ok(code, b):
            return err(400, "400.002.02", "Bad Request - Invalid Password")
        cid = b.get("CheckoutRequestID")
        if cid not in pushes or pushes[cid]["shortcode"] != code:
            return err(400, "400.002.02", "Bad Request - Invalid CheckoutRequestID")
        res = outcome.get(cid, "pending")
        if res == "pending":
            return err(500, "500.001.1001", "The transaction is being processed")
        return {"ResponseCode": "0", "ResponseDescription": "The service request has been accepted successfully",
                "MerchantRequestID": pushes[cid]["merchant_request"], "CheckoutRequestID": cid, "ResultCode": res,
                "ResultDesc": RESULT_TEXT.get(res, "Request failed")}

    @app.post("/mpesa/c2b/v2/registerurl")
    async def register(request: Request, authorization: Optional[str] = Header(None)):
        code = _merchant(authorization)
        if code is None:
            return err(401, "404.001.04", "Invalid Authentication passed")
        b = await request.json()
        if b.get("ShortCode") != code or b.get("ResponseType") not in ("Completed", "Cancelled") or not b.get("ConfirmationURL") or not b.get("ValidationURL"):
            return err(400, "400.002.02", "Bad Request - Invalid ShortCode, ResponseType or URL")
        registered[code] = {"confirmation": b["ConfirmationURL"], "validation": b["ValidationURL"]}
        return {"OriginatorCoversationID": secrets.token_hex(8), "ResponseCode": "0", "ResponseDescription": "Success"}

    @app.post("/_control/outcome")
    async def set_outcome(request: Request):
        b = await request.json()
        outcome[b["checkout_id"]] = str(b["code"])
        return {"ok": True}

    @app.get("/_control/stk_callback/{cid}")
    async def stk_callback(cid: str, amount: Optional[str] = None, receipt: Optional[str] = None, code: str = "0"):
        p = pushes[cid]
        body = {"MerchantRequestID": p["merchant_request"], "CheckoutRequestID": cid, "ResultCode": int(code),
                "ResultDesc": RESULT_TEXT.get(code, "Request failed")}
        if code == "0":
            body["CallbackMetadata"] = {"Item": [{"Name": "Amount", "Value": float(amount if amount is not None else p["amount"])},
                                                 {"Name": "MpesaReceiptNumber", "Value": receipt or "S" + secrets.token_hex(4).upper()},
                                                 {"Name": "TransactionDate", "Value": 20261216120000}, {"Name": "PhoneNumber", "Value": int(p["phone"])}]}
        return {"Body": {"stkCallback": body}}

    @app.get("/_control/pushes")
    async def get_pushes():
        return pushes

    @app.get("/_control/c2b_urls/{code}")
    async def c2b_urls(code: str):
        return registered.get(code, {})

    @app.post("/_control/reset")
    async def reset():
        pushes.clear(), outcome.clear(), registered.clear(), tokens.clear()
        return {"ok": True}

    return app


def c2b_confirmation(shortcode: str, receipt: str, amount, bill_ref: str, msisdn: str = "254708374149") -> dict:
    """The body Daraja POSTs to the ConfirmationURL when someone pays a Paybill / till by hand."""
    return {"TransactionType": "Pay Bill", "TransID": receipt, "TransTime": "20261216120000", "TransAmount": str(amount), "BusinessShortCode": shortcode,
            "BillRefNumber": bill_ref, "InvoiceNumber": "", "OrgAccountBalance": "0.00", "ThirdPartyTransID": "", "MSISDN": msisdn,
            "FirstName": "Amina", "MiddleName": "", "LastName": "Wanjiru"}
