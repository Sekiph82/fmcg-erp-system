"""Post-import settings for realm povu that a realm import cannot add without redefining Keycloak's built-ins. Safe to re-run.

1. amr: Keycloak's amr mapper only reports authenticators whose execution carries a reference config. Copies "browser" to
   "povu browser", tags the password form (pwd) and the OTP form (otp), binds it as the browser flow. The ERP step-up reads amr.
2. ERP service scopes: one client scope per ERP service scope (backend/app/services/ecosystem_identity.py SERVICE_SCOPES),
   optional on the server client that may ask for it. The ERP grants only scopes the token asks for AND the ERP service
   account holds, so a server client requests e.g. scope="feed.read commands.write".
3. Every user gets the realm default role (offline_access for desktop refresh tokens).
Prints no secret. Usage: python -I connect/idp/configure_realm.py connect/.local/idp/.env
"""
import json, sys, urllib.parse, urllib.request

KC = "http://localhost:8180"
SCOPES = {
    "formulab-server": ["feed.read", "commands.write", "formula_release.import", "artifacts.write"],
    "packlab-server": ["feed.read", "commands.write", "packaging_release.import", "artifacts.write", "load_plan.solve"],
}
env = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if "=" in l)
form = urllib.parse.urlencode({"grant_type": "password", "client_id": "admin-cli",
                               "username": env["KC_ADMIN_USER"], "password": env["KC_ADMIN_PASSWORD"]}).encode()


def api(method, path=None, body=None):
    if path is None:
        method, path = "GET", method   # a fresh admin token per call: master admin tokens live 60 s
    token = json.load(urllib.request.urlopen(KC + "/realms/master/protocol/openid-connect/token", form))["access_token"]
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
api("PUT", "", {"browserFlow": FLOW})
print("browser flow:", api("GET", "")["browserFlow"])

# 3. Imported users get no realm roles; give each the realm's default role (offline_access, account) so desktops may ask for
#    offline_access (a refresh token kept by the desktop's OS key store).
default = api("/roles/default-roles-povu")
for u in api("/users"):
    if not any(r["name"] == default["name"] for r in api(f"/users/{u['id']}/role-mappings/realm")):
        api("POST", f"/users/{u['id']}/role-mappings/realm", [default])
print("users with the default role:", sorted(u["username"] for u in api("/users")))

for name in sorted({s for v in SCOPES.values() for s in v}):
    if not any(cs["name"] == name for cs in api("GET", "/client-scopes")):
        api("POST", "/client-scopes", {"name": name, "protocol": "openid-connect", "description": "POVU ERP service scope",
                                       "attributes": {"include.in.token.scope": "true", "display.on.consent.screen": "false"}})
ids = {cs["name"]: cs["id"] for cs in api("GET", "/client-scopes")}
for client_id, names in SCOPES.items():
    cid = api("GET", "/clients?clientId=" + client_id)[0]["id"]
    for name in names:
        api("PUT", f"/clients/{cid}/optional-client-scopes/{ids[name]}")
    print(client_id, "optional scopes:", sorted(s["name"] for s in api("GET", f"/clients/{cid}/optional-client-scopes")))
