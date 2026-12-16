"""Local mock of Google OAuth (service-account JWT bearer) and the Sheets API v4 values endpoints (M60.G4).

Install with provider_http.set_test_transport(httpx.ASGITransport(app=app)). `register(email, public_pem, shared)` makes a service
account known; only spreadsheets in `shared` are readable/writable by it (like a sheet shared with the service-account e-mail)."""
from __future__ import annotations

import time
import urllib.parse

import jwt
from fastapi import FastAPI, Form, Header, HTTPException, Request

app = FastAPI()
ACCOUNTS: dict[str, dict] = {}        # email -> {"pub": pem, "shared": set(sheet ids)}
TOKENS: dict[str, str] = {}           # token -> email
SHEETS: dict[str, dict[str, list[list]]] = {}     # spreadsheet id -> sheet name -> rows
CALLS: list[tuple[str, str]] = []
FAIL_NEXT: list[int] = []             # status codes to answer once, in order (429/503 retry tests)


def reset() -> None:
    ACCOUNTS.clear(); TOKENS.clear(); SHEETS.clear(); CALLS.clear(); FAIL_NEXT.clear()


def register(email: str, public_pem: str, shared: set[str]) -> None:
    ACCOUNTS[email] = {"pub": public_pem, "shared": set(shared)}


@app.post("/token")
async def token(grant_type: str = Form(...), assertion: str = Form(...)):
    CALLS.append(("POST", "/token"))
    try:
        claims = jwt.decode(assertion, options={"verify_signature": False})
        acc = ACCOUNTS[claims["iss"]]
        jwt.decode(assertion, acc["pub"], algorithms=["RS256"], audience=claims["aud"])
    except Exception:
        raise HTTPException(400, "invalid_grant")
    if grant_type != "urn:ietf:params:oauth:grant-type:jwt-bearer" or "spreadsheets" not in claims.get("scope", ""):
        raise HTTPException(400, "invalid_grant")
    tok = f"tok-{len(TOKENS)}-{int(time.time())}"
    TOKENS[tok] = claims["iss"]
    return {"access_token": tok, "expires_in": 3600, "token_type": "Bearer"}


def _auth(sid: str, authorization: str) -> None:
    if FAIL_NEXT:
        raise HTTPException(FAIL_NEXT.pop(0), "transient")
    email = TOKENS.get(authorization[7:] if authorization.lower().startswith("bearer ") else "")
    if email is None:
        raise HTTPException(401, "unauthenticated")
    if sid not in ACCOUNTS[email]["shared"]:
        raise HTTPException(403, "The caller does not have permission")
    if sid not in SHEETS:
        raise HTTPException(404, "not found")


def _sheet(rng: str) -> str:
    return urllib.parse.unquote(rng).split("!")[0].strip("'")


@app.get("/v4/spreadsheets/{sid}")
async def meta(sid: str, authorization: str = Header("")):
    CALLS.append(("GET", sid))
    _auth(sid, authorization)
    return {"properties": {"title": f"POVU sheet {sid}"}}


@app.get("/v4/spreadsheets/{sid}/values/{rng:path}")
async def read(sid: str, rng: str, authorization: str = Header("")):
    CALLS.append(("GET", f"{sid}/{rng}"))
    _auth(sid, authorization)
    rows = SHEETS[sid].get(_sheet(rng))
    if rows is None:
        raise HTTPException(400, "Unable to parse range")
    return {"range": rng, "majorDimension": "ROWS", "values": [[str(c) for c in r] for r in rows]} if rows else {"range": rng}


@app.post("/v4/spreadsheets/{sid}/values/{rng:path}")
async def clear(sid: str, rng: str, authorization: str = Header("")):
    CALLS.append(("POST", f"{sid}/{rng}"))
    _auth(sid, authorization)
    if not rng.endswith(":clear"):
        raise HTTPException(404, "")
    SHEETS[sid][_sheet(rng[:-6])] = []
    return {"clearedRange": rng}


@app.put("/v4/spreadsheets/{sid}/values/{rng:path}")
async def write(sid: str, rng: str, request: Request, valueInputOption: str = "", authorization: str = Header("")):
    CALLS.append(("PUT", f"{sid}/{rng}"))
    _auth(sid, authorization)
    if valueInputOption not in ("RAW", "USER_ENTERED"):
        raise HTTPException(400, "valueInputOption required")
    body = await request.json()
    SHEETS[sid][_sheet(rng)] = body["values"]
    return {"updatedRows": len(body["values"]), "updatedRange": rng}
