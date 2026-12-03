"""The rehearsal stand-in IdP issues what ERP's Bearer path expects (client-credentials service token, PKCE human token). No DB."""
import base64
import hashlib

import jwt
from fastapi.testclient import TestClient

from tests.provider_sim.gate_idp_app import create_app

CFG = {"issuer": "http://idp.gate.test",
       "clients": {"formulab-server": {"secret": "s3", "audience": "povu-erp-api", "scopes": ["feed.read", "commands.write"]},
                   "formulab-desktop": {"secret": None, "audience": "povu-erp-api", "scopes": ["openid"],
                                        "redirect_uris": ["http://127.0.0.1:53682/callback"]}},
       "users": {"approver": {"sub": "sub-approver", "email": "approver@povu-demo.example.com", "name": "POVU Approver"}}}


def _claims(c, tok):
    k = jwt.PyJWK(c.get("/jwks").json()["keys"][0])
    return jwt.decode(tok, k.key, algorithms=["RS256"], audience="povu-erp-api", issuer=CFG["issuer"])


def test_client_credentials_token_carries_only_held_scopes():
    c = TestClient(create_app(CFG))
    r = c.post("/token", data={"grant_type": "client_credentials", "client_id": "formulab-server", "client_secret": "s3",
                               "scope": "feed.read admin"})
    assert r.status_code == 200
    cl = _claims(c, r.json()["access_token"])
    assert cl["azp"] == cl["sub"] == "formulab-server" and cl["scope"] == "feed.read"
    assert c.post("/token", data={"grant_type": "client_credentials", "client_id": "formulab-server",
                                  "client_secret": "wrong"}).status_code == 401
    assert c.post("/token", data={"grant_type": "client_credentials", "client_id": "formulab-desktop"}).status_code == 401


def test_pkce_code_flow_checks_the_verifier():
    c = TestClient(create_app(CFG))
    ver = "v" * 50
    ch = base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).rstrip(b"=").decode()
    q = {"client_id": "formulab-desktop", "redirect_uri": "http://127.0.0.1:53682/callback", "code_challenge": ch,
         "code_challenge_method": "S256", "login_hint": "approver", "state": "x"}
    loc = c.get("/authorize", params=q, follow_redirects=False).headers["location"]
    code = loc.split("code=")[1].split("&")[0]
    bad = c.post("/token", data={"grant_type": "authorization_code", "client_id": "formulab-desktop", "code": code,
                                 "redirect_uri": q["redirect_uri"], "code_verifier": "w" * 50})
    assert bad.status_code == 400
    code = c.get("/authorize", params=q, follow_redirects=False).headers["location"].split("code=")[1].split("&")[0]
    ok = c.post("/token", data={"grant_type": "authorization_code", "client_id": "formulab-desktop", "code": code,
                                "redirect_uri": q["redirect_uri"], "code_verifier": ver})
    assert ok.status_code == 200
    cl = _claims(c, ok.json()["access_token"])
    assert cl["sub"] == "sub-approver" and cl["acr"] == "urn:povu:acr:mfa"


def test_loopback_redirect_accepts_any_port_only_on_the_loopback_ip():
    c = TestClient(create_app(CFG))
    q = {"client_id": "formulab-desktop", "code_challenge": "x" * 43, "code_challenge_method": "S256", "login_hint": "approver"}
    assert c.get("/authorize", params={**q, "redirect_uri": "http://127.0.0.1:61234/callback"}, follow_redirects=False).status_code == 302
    assert c.get("/authorize", params={**q, "redirect_uri": "http://127.0.0.1:61234/other"}, follow_redirects=False).status_code == 400
    assert c.get("/authorize", params={**q, "redirect_uri": "http://evil.test:53682/callback"}, follow_redirects=False).status_code == 400


def test_authorize_without_login_hint_shows_a_user_chooser():
    c = TestClient(create_app(CFG))
    q = {"client_id": "formulab-desktop", "redirect_uri": "http://127.0.0.1:53682/callback", "code_challenge": "x" * 43,
         "code_challenge_method": "S256", "state": "s"}
    r = c.get("/authorize", params=q, follow_redirects=False)
    assert r.status_code == 200 and "login_hint=approver" in r.text and "state=s" in r.text
