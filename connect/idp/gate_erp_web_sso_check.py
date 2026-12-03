"""ERP web sign-in through the local Keycloak realm povu (client erp-web), end to end against the gate ERP. Prints no secret.

1. GET /api/v1/sso/start -> Keycloak login page; povu-test-buyer signs in with password + TOTP -> ERP callback sets the
   session cookie and redirects to /dashboard -> /api/v1/auth/me is m52_procurement_officer.
2. Replaying the same state and code is refused (state_replay); a fresh start with a tampered code is refused.
3. A Keycloak user whose e-mail matches no ERP account is refused (unknown_user): the ERP e-mail of m52_logistics_officer is
   moved aside for this check only (docker exec psql on the gate database) and restored afterwards.
Usage: python -I connect/idp/gate_erp_web_sso_check.py connect/.local/idp/.env [http://127.0.0.1:8270] [pg container] [db]
"""
import hashlib, hmac, html, json, re, struct, subprocess, sys, time, urllib.parse, urllib.request
from http.cookiejar import CookieJar

ERP = (sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8270").rstrip("/")
PG, DB = (sys.argv[3] if len(sys.argv) > 3 else "m49-gate-pg"), (sys.argv[4] if len(sys.argv) > 4 else "idp_gate")
env = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if "=" in l)
ok = True


def check(name, cond, got=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  (got {got})"))


class LoopbackCookies(urllib.request.HTTPCookieProcessor):   # Secure cookies over http://localhost / 127.0.0.1 (secure contexts)
    def http_response(self, request, response):
        response = super().http_response(request, response)
        for ck in self.cookiejar:
            ck.secure = False
        return response


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def browser():
    jar = CookieJar()
    return urllib.request.build_opener(LoopbackCookies(jar), NoRedirect()), jar


def go(op, method, url, data=None, headers=None):
    req = urllib.request.Request(url, urllib.parse.urlencode(data).encode() if data else None, headers or {}, method=method)
    try:
        r = op.open(req)
        return r.status, r.read().decode(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers


def totp(secret):
    h = hmac.new(secret.encode(), struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    o = h[-1] & 15
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)


def keycloak_code(op, user=None, key=None):
    """ERP start -> Keycloak (login with password + TOTP unless the browser already has a Keycloak session) -> ERP callback URL."""
    s, _, h = go(op, "GET", ERP + "/api/v1/sso/start")
    assert s == 302, f"sso/start {s}"
    s, page, h = go(op, "GET", h["Location"])
    if s == 200:   # login page
        act = lambda p: html.unescape(re.search(r'action="([^"]+)"', p).group(1))
        _, page, _ = go(op, "POST", act(page), {"username": user, "password": env[key + "_PASSWORD"]})
        time.sleep(31 - time.time() % 30)   # a fresh TOTP window: Keycloak refuses a code that was already used
        s, _, h = go(op, "POST", act(page), {"otp": totp(env[key + "_TOTP"])})
    assert s == 302 and h["Location"].startswith(ERP + "/api/v1/sso/callback"), f"keycloak {s}"
    return h["Location"]


def sso_error(h):
    return urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlparse(h.get("Location", "")).query).get("sso_error", [""])[0])


op, jar = browser()
cb = keycloak_code(op, "povu-test-buyer", "TEST_BUYER")
s, _, h = go(op, "GET", cb)
loc = h.get("Location", "")
check("callback signs in and redirects to /dashboard", s == 302 and loc.endswith("/dashboard") and "sso_error" not in loc, loc[:120])
s, body, _ = go(op, "GET", ERP + "/api/v1/auth/me")
me = json.loads(body) if s == 200 else {}
check("session cookie -> /api/v1/auth/me is m52_procurement_officer", me.get("username") == "m52_procurement_officer", s)
check("signed-in user is not a superuser", me.get("is_superuser") is False, me.get("is_superuser"))
s, _, h = go(op, "GET", cb)
check("replayed state + code refused (already used)", s == 302 and "already used" in sso_error(h), sso_error(h))

cb = keycloak_code(op)   # same browser: Keycloak session reused, new ERP state
u = urllib.parse.urlparse(cb)
q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
q["code"] = q["code"][:-4] + "beef"
s, _, h = go(op, "GET", u._replace(query=urllib.parse.urlencode(q)).geturl())
check("tampered code refused by the identity provider", s == 302 and "refused the sign-in code" in sso_error(h), sso_error(h))

psql = lambda sql: subprocess.run(["docker", "exec", PG, "psql", "-U", "postgres", "-d", DB, "-Atc", sql],
                                  capture_output=True, text=True, check=True).stdout.strip()
email = "povu-test-logistics@povu-demo.example.com"
psql(f"UPDATE users SET email = 'moved-aside.{email}' WHERE username = 'm52_logistics_officer' AND email = '{email}'")
try:
    op2, _ = browser()
    s, _, h = go(op2, "GET", keycloak_code(op2, "povu-test-logistics", "TEST_LOGISTICS"))
    check("Keycloak user with no ERP account refused (unknown_user)", s == 302 and "No ERP account" in sso_error(h), sso_error(h))
finally:
    psql(f"UPDATE users SET email = '{email}' WHERE username = 'm52_logistics_officer' AND email = 'moved-aside.{email}'")
check("m52_logistics_officer e-mail restored", psql("SELECT email FROM users WHERE username = 'm52_logistics_officer'") == email)
sys.exit(0 if ok else 1)
