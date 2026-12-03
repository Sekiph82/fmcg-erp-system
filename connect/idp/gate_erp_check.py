"""Gate ERP accepts tokens of the local Keycloak realm povu, end to end. Prints no secret.

Service accounts: packlab-server with scope feed.read -> change feed 200 and the PackLab packaging item PL-E2E-CASE-24 in it;
load_plan.solve -> a load proposal from the shared optimizer (403 without the scope); the same token on a scope it does not hold -> 403;
formulab-server asking for no scope -> 403 (least privilege). Person: povu-test-logistics signs in on packlab-desktop
(PKCE + password + TOTP); without a registered device -> 401; registers its first device (ERP step-up from amr/auth_time)
-> 201; with X-Device-Id -> 200; unknown device -> 401; after revoking the device -> 401.
Usage: python -I connect/idp/gate_erp_check.py connect/.local/idp/.env [http://127.0.0.1:8270]
"""
import base64, hashlib, hmac, html, json, re, secrets, struct, sys, time, urllib.parse, urllib.request, uuid
from http.cookiejar import CookieJar

ISS = "http://localhost:8180/realms/povu"
ERP = (sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8270").rstrip("/") + "/api/v1"
env = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if "=" in l)
meta = json.load(urllib.request.urlopen(ISS + "/.well-known/openid-configuration"))
ok = True


def check(name, cond, got=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  (got {got})"))


def call(method, url, data=None, headers=None, opener=urllib.request.build_opener(), form=False):
    body = urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode() if data is not None else None
    h = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json", **(headers or {})}
    try:
        r = opener.open(urllib.request.Request(url, body, h, method=method))
        return r.status, r.read().decode(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers


def service_token(cid, scope):
    s, body, _ = call("POST", meta["token_endpoint"], {"grant_type": "client_credentials", "client_id": cid,
                                                       "client_secret": env[cid.split("-")[0].upper() + "_SERVER_SECRET"],
                                                       **({"scope": scope} if scope else {})}, form=True)
    return json.loads(body)["access_token"]


def totp(secret):
    h = hmac.new(secret.encode(), struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    o = h[-1] & 15
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)


class LoopbackCookies(urllib.request.HTTPCookieProcessor):   # Keycloak cookies are Secure; http://localhost is a secure context
    def http_response(self, request, response):
        response = super().http_response(request, response)
        for ck in self.cookiejar:
            ck.secure = False
        return response


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def person_token(client_id, user, key):
    op = urllib.request.build_opener(LoopbackCookies(CookieJar()), NoRedirect())
    redirect = f"http://127.0.0.1:{secrets.randbelow(20000) + 40000}/callback"
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    page = op.open(meta["authorization_endpoint"] + "?" + urllib.parse.urlencode(
        {"client_id": client_id, "response_type": "code", "scope": "openid", "redirect_uri": redirect, "state": "s",
         "code_challenge": challenge, "code_challenge_method": "S256"})).read().decode()
    act = lambda p: html.unescape(re.search(r'action="([^"]+)"', p).group(1))
    _, page, _ = call("POST", act(page), {"username": user, "password": env[key + "_PASSWORD"]}, opener=op, form=True)
    time.sleep(31 - time.time() % 30)   # a fresh TOTP window: Keycloak refuses a code that was already used
    _, _, h = call("POST", act(page), {"otp": totp(env[key + "_TOTP"])}, opener=op, form=True)
    code = urllib.parse.parse_qs(urllib.parse.urlparse(h.get("Location", "")).query)["code"][0]
    _, body, _ = call("POST", meta["token_endpoint"], {"grant_type": "authorization_code", "client_id": client_id, "code": code,
                                                       "redirect_uri": redirect, "code_verifier": verifier}, form=True)
    return json.loads(body)["access_token"]


bearer = lambda t, dev=None: {"Authorization": "Bearer " + t, **({"X-Device-Id": dev} if dev else {})}

pl = service_token("packlab-server", "feed.read")
s, _, _ = call("GET", ERP + "/sync/feed?limit=1", headers=bearer(pl))
check("packlab-server (scope feed.read) reads the change feed -> 200", s == 200, s)
cursor, found = "", False
for _ in range(200):   # page the company feed as packlab-server sees it, looking for the PackLab packaging item
    s, body, _ = call("GET", ERP + "/sync/feed?limit=500&cursor=" + urllib.parse.quote(cursor), headers=bearer(pl))
    page = json.loads(body) if s == 200 else {}
    found = any("PL-E2E-CASE-24" in json.dumps(e) for e in page.get("events", []))
    if found or not page.get("has_more"):
        break
    cursor = page["next_cursor"]
check("packaging item PL-E2E-CASE-24 is in packlab-server's change feed", found)
plan = {"objective": "bin_packing", "time_limit_s": 2,
        "bins": [{"id": "pallet-1200x1000", "length_mm": 1200, "width_mm": 1000, "height_mm": 1500, "max_weight_kg": 1000}],
        "items": [{"id": "PL-E2E-CASE-24", "length_mm": 400, "width_mm": 300, "height_mm": 250, "weight_kg": 9.5, "copies": 20}]}
s, _, _ = call("POST", ERP + "/sync/load-plans/solve", plan, bearer(pl))
check("packlab-server without load_plan.solve -> solve 403", s == 403, s)
s, body, _ = call("POST", ERP + "/sync/load-plans/solve", plan, bearer(service_token("packlab-server", "load_plan.solve")))
check("packlab-server (scope load_plan.solve) gets a load proposal from the optimizer -> 200", s == 200, f"{s} {body[:200]}")
s, _, _ = call("POST", ERP + "/ecosystem/formula-releases", {}, bearer(pl))
check("packlab-server without formula_release.import -> 403", s == 403, s)
s, _, _ = call("GET", ERP + "/sync/feed?limit=1", headers=bearer(service_token("formulab-server", "")))
check("formulab-server asking for no scope -> feed 403", s == 403, s)

tok = person_token("packlab-desktop", "povu-test-logistics", "TEST_LOGISTICS")
s, _, _ = call("GET", ERP + "/identity/devices", headers=bearer(tok))
check("person token without a registered device -> 401", s == 401, s)
s, body, _ = call("POST", ERP + "/identity/devices", {"app": "packlab", "name": "PackLab gate check PC"}, bearer(tok))
dev = json.loads(body).get("id") if s == 201 else None
check("first device registered with IdP step-up (amr otp, fresh auth_time) -> 201", s == 201 and dev, s)
s, body, _ = call("GET", ERP + "/identity/devices", headers=bearer(tok, dev))
check("person token + X-Device-Id -> 200, device listed", s == 200 and dev in body, s)
s, _, _ = call("GET", ERP + "/identity/devices", headers=bearer(tok, str(uuid.uuid4())))
check("unknown device -> 401", s == 401, s)
s, _, _ = call("POST", ERP + f"/identity/devices/{dev}/revoke", {}, bearer(tok, dev))
check("device revoked by its user -> 200", s == 200, s)
s, _, _ = call("GET", ERP + "/identity/devices", headers=bearer(tok, dev))
check("revoked device -> 401", s == 401, s)
sys.exit(0 if ok else 1)
