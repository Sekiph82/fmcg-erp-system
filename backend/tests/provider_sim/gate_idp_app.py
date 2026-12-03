"""Stand-in company IdP for the M57 three-app rehearsal (not the S04 gate: that needs the real company IdP). No real account.

OIDC/OAuth2 on localhost with a config file kept OUTSIDE the repositories (client secrets):
  {"issuer": "http://127.0.0.1:9450",
   "clients": {"<client_id>": {"secret": "<secret or null for a public desktop client>", "audience": "povu-erp-api",
                               "scopes": ["feed.read", ...], "redirect_uris": ["http://127.0.0.1:53682/callback"]}},
   "users": {"<login_hint>": {"sub": "<stable subject>", "email": "...", "name": "..."}}}
- client_credentials: client authenticates (form or Basic); token aud = `audience` form field if the client lists it, else its default;
  scope = requested scopes that the client holds (all of them when none are requested); azp = client_id = sub.
- authorization_code + PKCE S256: /authorize auto-consents as ?login_hint= (a configured synthetic user); the token carries
  acr urn:povu:acr:mfa, amr [pwd, otp] and auth_time, so ERP step-up accepts it within its max age.
RS256 key generated per start (clients refetch the JWKS on an unknown kid).

    GATE_IDP_CONFIG=C:/path/outside/repo/gate_idp.json uvicorn tests.provider_sim.gate_idp_app:app --port 9450
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from urllib.parse import urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Form, HTTPException, Request
import html

from fastapi.responses import HTMLResponse, RedirectResponse

TTL = 900


def create_app(cfg: dict) -> FastAPI:
    app = FastAPI()
    iss = cfg["issuer"].rstrip("/")
    clients, users = cfg["clients"], cfg["users"]
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = secrets.token_hex(4)
    pub = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    pub.update({"kid": kid, "use": "sig", "alg": "RS256"})
    codes: dict[str, dict] = {}

    def sign(claims: dict) -> str:
        now = int(time.time())
        return jwt.encode({"iss": iss, "iat": now, "exp": now + TTL, "jti": secrets.token_hex(8), **claims}, key,
                          algorithm="RS256", headers={"kid": kid})

    def client_of(request: Request, cid: str | None, secret: str | None, public_ok: bool) -> tuple[str, dict]:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("basic "):
            cid, _, secret = base64.b64decode(auth[6:]).decode().partition(":")
        c = clients.get(cid or "")
        if c is None:
            raise HTTPException(401, detail={"error": "invalid_client"})
        if c.get("secret") is None:
            if not public_ok:
                raise HTTPException(401, detail={"error": "unauthorized_client"})
        elif not secrets.compare_digest(str(secret or ""), c["secret"]):
            raise HTTPException(401, detail={"error": "invalid_client"})
        return cid, c

    def redirect_ok(c: dict, uri: str | None) -> bool:   # RFC 8252 7.3: any port on a registered loopback redirect
        u = urlsplit(uri or "")
        return any(u.scheme == r.scheme and u.hostname == r.hostname and u.path == r.path and (u.port == r.port or r.hostname in ("127.0.0.1", "::1"))
                   for r in map(urlsplit, c.get("redirect_uris", [])))

    def scopes_for(c: dict, scope: str | None) -> list[str]:
        held = c.get("scopes", [])
        asked = (scope or "").split()
        return [s for s in asked if s in held] if asked else list(held)

    @app.get("/.well-known/openid-configuration")
    async def disco():
        return {"issuer": iss, "authorization_endpoint": f"{iss}/authorize", "token_endpoint": f"{iss}/token",
                "jwks_uri": f"{iss}/jwks", "grant_types_supported": ["authorization_code", "client_credentials"],
                "code_challenge_methods_supported": ["S256"], "id_token_signing_alg_values_supported": ["RS256"]}

    @app.get("/jwks")
    async def jwks():
        return {"keys": [pub]}

    @app.get("/authorize")
    async def authorize(request: Request):
        q = request.query_params
        c = clients.get(q.get("client_id", ""))
        if c is None or not redirect_ok(c, q.get("redirect_uri")):
            raise HTTPException(400, detail="unknown client or redirect_uri")
        if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
            raise HTTPException(400, detail="PKCE S256 is required")
        if q.get("login_hint") not in users:   # stand-in sign-in page: pick one of the configured synthetic users
            links = "".join(f'<li><a href="/authorize?{html.escape(urlencode({**q, "login_hint": h}))}">{html.escape(u.get("name") or h)} ({html.escape(h)})</a></li>'
                            for h, u in users.items())
            return HTMLResponse(f"<!doctype html><title>POVU stand-in IdP</title><h1>Sign in (rehearsal IdP)</h1><ul>{links}</ul>")
        code = secrets.token_urlsafe(24)
        codes[code] = {"client": q["client_id"], "challenge": q["code_challenge"], "redirect_uri": q["redirect_uri"],
                       "user": q["login_hint"], "nonce": q.get("nonce"), "scope": q.get("scope"), "at": int(time.time())}
        return RedirectResponse(f"{q['redirect_uri']}?{urlencode({'code': code, 'state': q.get('state', '')})}", 302)

    @app.post("/token")
    async def token(request: Request, grant_type: str = Form(...), client_id: str | None = Form(None),
                    client_secret: str | None = Form(None), scope: str | None = Form(None), audience: str | None = Form(None),
                    code: str | None = Form(None), redirect_uri: str | None = Form(None), code_verifier: str | None = Form(None)):
        if grant_type == "client_credentials":
            cid, c = client_of(request, client_id, client_secret, public_ok=False)
            aud = audience if audience and audience in c.get("audiences", [c["audience"]]) else c["audience"]
            got = scopes_for(c, scope)
            return {"access_token": sign({"sub": cid, "azp": cid, "client_id": cid, "aud": aud, "scope": " ".join(got)}),
                    "token_type": "Bearer", "expires_in": TTL, "scope": " ".join(got)}
        if grant_type == "authorization_code":
            cid, c = client_of(request, client_id, client_secret, public_ok=True)
            entry = codes.pop(code or "", None)
            if entry is None or entry["client"] != cid or entry["redirect_uri"] != redirect_uri or time.time() - entry["at"] > 120:
                raise HTTPException(400, detail={"error": "invalid_grant"})
            want = base64.urlsafe_b64encode(hashlib.sha256((code_verifier or "").encode()).digest()).rstrip(b"=").decode()
            if not secrets.compare_digest(want, entry["challenge"]):
                raise HTTPException(400, detail={"error": "invalid_grant", "error_description": "PKCE verifier mismatch"})
            u = users[entry["user"]]
            aud = audience if audience and audience in c.get("audiences", [c["audience"]]) else c["audience"]
            human = {"sub": u["sub"], "email": u.get("email"), "name": u.get("name"), "auth_time": entry["at"],
                     "acr": "urn:povu:acr:mfa", "amr": ["pwd", "otp"]}
            got = scopes_for(c, entry["scope"])
            return {"access_token": sign({**human, "aud": aud, "azp": cid, "scope": " ".join(got)}),
                    "id_token": sign({**human, "aud": cid, "nonce": entry["nonce"]}),
                    "token_type": "Bearer", "expires_in": TTL, "scope": " ".join(got)}
        raise HTTPException(400, detail={"error": "unsupported_grant_type"})

    return app


app = create_app(json.loads(open(os.environ["GATE_IDP_CONFIG"], encoding="utf-8").read())) if os.environ.get("GATE_IDP_CONFIG") else None
