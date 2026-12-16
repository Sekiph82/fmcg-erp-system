"""Local stand-in for a bank REST API with OAuth2 client credentials (synthetic, local only).
Token at POST /oauth/token (basic auth bank-client / bank-secret-sim), data under /v1. All numbers are invented."""
from __future__ import annotations

import base64

from fastapi import FastAPI, Form, Header, HTTPException, Query

CLIENT = ("bank-client", "bank-secret-sim")


def create_bank_oauth_app() -> FastAPI:
    app = FastAPI(title="POVU bank OAuth2 REST simulator (synthetic, local only)")
    app.state.tokens_issued = 0
    app.state.down = False
    app.state.txns = [
        {"id": "TX-1", "bookingDate": "2026-12-10T09:00:00", "narrative": "CUSTOMER EFT POVU SAFI DUKA", "amount": 12000.0, "type": "CREDIT", "runningBalance": 112000.0},
        {"id": "TX-2", "bookingDate": "2026-12-12T10:30:00", "narrative": "SUPPLIER PAYMENT POVU PACKAGING", "amount": 4500.5, "type": "DEBIT", "runningBalance": 107499.5},
    ]

    def need_token(authorization):
        if app.state.down:
            raise HTTPException(503, "maintenance")
        if authorization != f"Bearer SIM-TOKEN-{app.state.tokens_issued}":
            raise HTTPException(401, "bad token")

    @app.post("/oauth/token")
    async def token(grant_type: str = Form(...), authorization: str = Header("")):
        want = "Basic " + base64.b64encode(f"{CLIENT[0]}:{CLIENT[1]}".encode()).decode()
        if grant_type != "client_credentials" or authorization != want:
            raise HTTPException(401, "invalid client")
        app.state.tokens_issued += 1
        return {"access_token": f"SIM-TOKEN-{app.state.tokens_issued}", "expires_in": 3600, "token_type": "Bearer"}

    @app.get("/v1/accounts/{account}/balance")
    async def balance(account: str, authorization: str = Header("")):
        need_token(authorization)
        return {"data": {"availableBalance": 107499.5, "currency": "KES"}}

    @app.get("/v1/accounts/{account}/transactions")
    async def txns(account: str, authorization: str = Header(""), frm: str = Query(..., alias="from"), to: str = Query(...)):
        need_token(authorization)
        return {"data": {"items": [t for t in app.state.txns if frm <= t["bookingDate"][:10] <= to]}}

    @app.get("/v1/payments/{ref}")
    async def payment(ref: str, authorization: str = Header("")):
        need_token(authorization)
        return {"data": {"status": "Processing" if ref.endswith("1") else "COMPLETED"}}

    return app
