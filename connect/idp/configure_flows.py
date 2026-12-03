"""Makes person tokens say how the person signed in (amr: pwd, otp), which the ERP step-up check reads.

Keycloak's amr mapper only reports authenticators whose execution carries a reference config, and a realm import cannot
add one to the built-in browser flow without redefining every flow. This copies "browser" to "povu browser", tags the
password form (pwd) and the OTP form (otp), and binds it as the realm's browser flow. Safe to re-run; prints no secret.
Usage: python -I connect/idp/configure_flows.py connect/.local/idp/.env
"""
import json, sys, urllib.parse, urllib.request

KC = "http://localhost:8180"
env = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if "=" in l)
form = urllib.parse.urlencode({"grant_type": "password", "client_id": "admin-cli",
                               "username": env["KC_ADMIN_USER"], "password": env["KC_ADMIN_PASSWORD"]}).encode()
token = json.load(urllib.request.urlopen(KC + "/realms/master/protocol/openid-connect/token", form))["access_token"]


def api(method, path, body=None):
    req = urllib.request.Request(KC + "/admin/realms/povu" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    raw = urllib.request.urlopen(req).read()
    return json.loads(raw) if raw else None


FLOW = "povu browser"
if FLOW not in [f["alias"] for f in api("GET", "/authentication/flows")]:
    api("POST", "/authentication/flows/browser/copy", {"newName": FLOW})
refs = {"auth-username-password-form": "pwd", "auth-otp-form": "otp"}
for ex in api("GET", "/authentication/flows/" + urllib.parse.quote(FLOW) + "/executions"):
    ref = refs.get(ex.get("providerId"))
    if ref and not ex.get("authenticationConfig"):
        api("POST", f"/authentication/executions/{ex['id']}/config",
            {"alias": "amr-" + ref, "config": {"default.reference.value": ref, "default.reference.maxAge": "36000"}})
        print("tagged", ex["providerId"], "->", ref)
api("PUT", "", {"browserFlow": FLOW})
print("browser flow:", api("GET", "")["browserFlow"])
