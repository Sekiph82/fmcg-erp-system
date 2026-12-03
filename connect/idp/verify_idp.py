"""Checks the local POVU realm end to end without printing any secret.

1. formulab-server / packlab-server client credentials -> access token with aud povu-erp-api, azp = client id.
2. The synthetic test buyer (and the PackLab test logistics user) signs in through the real browser flow (password + TOTP) on packlab-desktop with PKCE S256
   and a loopback redirect on a random port -> token with aud povu-erp-api, amr containing otp, auth_time.
3. A wrong client secret and a non-loopback redirect are refused.
Usage: python connect/idp/verify_idp.py connect/.local/idp/.env
"""
import base64, hashlib, hmac, html, json, re, secrets, struct, sys, time, urllib.parse, urllib.request
from http.cookiejar import CookieJar

ISS = "http://localhost:8180/realms/povu"
env = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if "=" in l)
ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


def claims(tok):
    p = tok.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))


def post(url, data, opener=urllib.request.build_opener()):
    try:
        r = opener.open(urllib.request.Request(url, urllib.parse.urlencode(data).encode()))
        return r.status, r.read().decode(), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), url


def totp(secret):
    key = secret.encode()   # Keycloak keys TOTP with the stored secret's bytes (its QR code shows their base32)
    h = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    o = h[-1] & 15
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)


meta = json.load(urllib.request.urlopen(ISS + "/.well-known/openid-configuration"))
check("discovery issuer", meta["issuer"] == ISS)

for cid, key in (("formulab-server", "FORMULAB_SERVER_SECRET"), ("packlab-server", "PACKLAB_SERVER_SECRET")):
    s, body, _ = post(meta["token_endpoint"], {"grant_type": "client_credentials", "client_id": cid, "client_secret": env[key]})
    c = claims(json.loads(body)["access_token"]) if s == 200 else {}
    aud = c.get("aud") if isinstance(c.get("aud"), list) else [c.get("aud")]
    check(f"{cid} client credentials -> aud povu-erp-api, azp {cid}", s == 200 and "povu-erp-api" in aud and c.get("azp") == cid)
s, body, _ = post(meta["token_endpoint"], {"grant_type": "client_credentials", "client_id": "packlab-server",
                                           "client_secret": env["PACKLAB_SERVER_SECRET"], "scope": "feed.read packaging_release.import"})
got = set(claims(json.loads(body)["access_token"]).get("scope", "").split()) if s == 200 else set()
check("packlab-server asks for ERP scopes -> scope has feed.read packaging_release.import", {"feed.read", "packaging_release.import"} <= got)
s, _, _ = post(meta["token_endpoint"], {"grant_type": "client_credentials", "client_id": "formulab-server",
                                        "client_secret": env["FORMULAB_SERVER_SECRET"], "scope": "packaging_release.import"})
check("formulab-server cannot ask for a PackLab scope", s == 400)
s, _, _ = post(meta["token_endpoint"], {"grant_type": "client_credentials", "client_id": "formulab-server", "client_secret": "wrong"})
check("wrong client secret refused", s == 401)


class LoopbackCookies(urllib.request.HTTPCookieProcessor):
    """Keycloak marks its cookies Secure; browsers treat http://localhost as secure, Python's cookie jar does not."""
    def http_response(self, request, response):
        response = super().http_response(request, response)
        for ck in self.cookiejar:
            ck.secure = False
        return response
    https_response = http_response


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def browser_login(client_id, redirect, user="povu-test-buyer", key="TEST_BUYER", scope="openid"):
    jar = CookieJar()
    op = urllib.request.build_opener(LoopbackCookies(jar), NoRedirect())
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = {"client_id": client_id, "response_type": "code", "scope": scope, "redirect_uri": redirect, "state": "s",
         "code_challenge": challenge, "code_challenge_method": "S256"}
    try:
        page = op.open(meta["authorization_endpoint"] + "?" + urllib.parse.urlencode(q)).read().decode()
    except urllib.error.HTTPError as e:
        return e.code, None
    act = lambda p: html.unescape(re.search(r'action="([^"]+)"', p).group(1))
    s, page, _ = post(act(page), {"username": user, "password": env[key + "_PASSWORD"]}, op)
    if "otp" not in page:
        return s, None
    time.sleep(31 - time.time() % 30)   # a fresh TOTP window: Keycloak refuses a code that was already used
    try:
        op.open(urllib.request.Request(act(page), urllib.parse.urlencode({"otp": totp(env[key + "_TOTP"])}).encode()))
        return 200, None   # a page instead of the redirect (wrong code or a required action)
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location", "")
    code = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query).get("code", [None])[0]
    if not loc.startswith(redirect) or not code:
        return 0, None
    s, body, _ = post(meta["token_endpoint"], {"grant_type": "authorization_code", "client_id": client_id, "code": code,
                                               "redirect_uri": redirect, "code_verifier": verifier})
    global last_tokens
    last_tokens = json.loads(body) if s == 200 else {}
    return s, last_tokens.get("access_token")


port = secrets.randbelow(20000) + 40000
s, tok = browser_login("packlab-desktop", f"http://127.0.0.1:{port}/callback")
c = claims(tok) if tok else {}
aud = c.get("aud") if isinstance(c.get("aud"), list) else [c.get("aud")]
check(f"test buyer PKCE sign-in with password + TOTP on loopback port {port}", s == 200 and tok)
check("person token aud povu-erp-api", "povu-erp-api" in aud)
check("person token amr has otp", "otp" in (c.get("amr") or []))
check("person token auth_time fresh", isinstance(c.get("auth_time"), int) and time.time() - c["auth_time"] < 120)
print("claims seen:", {k: c.get(k) for k in ("iss", "azp", "aud", "acr", "amr", "preferred_username")})
s, tok = browser_login("packlab-desktop", f"http://127.0.0.1:{port}/callback", "povu-test-logistics", "TEST_LOGISTICS",
                       "openid offline_access")
check("PackLab test logistics user PKCE sign-in with password + TOTP", s == 200 and tok and "otp" in claims(tok).get("amr", []))
check("packlab-desktop may keep an offline refresh token (scope offline_access)",
      bool(last_tokens.get("refresh_token")) and claims(last_tokens["refresh_token"]).get("typ") == "Offline")
s, _ = browser_login("packlab-desktop", "http://evil.example.com/callback")
check("non-loopback redirect refused", s == 400)
sys.exit(0 if ok else 1)
