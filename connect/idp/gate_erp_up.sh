#!/usr/bin/env bash
# Gate ERP wired to the local Keycloak realm povu (TEST ONLY, synthetic data, disposable database).
# Needs: Keycloak up and configured (connect/idp/README section), a disposable ERP database with the M52 personas, a Redis.
#   GATE_DB_URL=postgresql+asyncpg://...:25432/idp_gate GATE_REDIS_URL=redis://...:46380/5 [GATE_PORT=8270] [PYTHON=...] \
#     bash connect/idp/gate_erp_up.sh      (GATE_SEED_ONLY=1: re-seed without restarting anything)
# Links: povu-test-buyer -> m52_procurement_officer, povu-test-logistics -> m52_logistics_officer (neither can approve);
#        the owner's own Keycloak user "owner" -> ERP user povu_owner (created, roles quality_officer + procurement_officer: the human approver of PackLab
#        releases and FormuLab price proposals; signs in through Keycloak only; the owner sets their own password and TOTP at first sign-in).
# ERP web UI for the gate: a frontend built with NEXT_PUBLIC_API_URL=http://127.0.0.1:$PORT served on GATE_APP_URL (default :3270).
# Service accounts formulab-server / packlab-server with the scopes of connect/idp/configure_realm.py. Prints no secret.
# Stop: kill the uvicorn listening on GATE_PORT (Windows: taskkill /F /T /PID <pid from netstat -ano>);
#       docker rm -f idp-gate-load-optimizer.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && (pwd -W 2>/dev/null || pwd))   # Windows path for a Windows python
PORT=${GATE_PORT:-8270}
PY=${PYTHON:-python}
export DATABASE_URL=$GATE_DB_URL REDIS_URL=$GATE_REDIS_URL PROVIDER_EGRESS=local
export PUBLIC_API_URL=http://127.0.0.1:$PORT ECOSYSTEM_PUBLIC_BASE_URL=http://127.0.0.1:$PORT
export GATE_IDP_ISSUER=http://localhost:8180/realms/povu
export GATE_IDP_CONFIG=${GATE_IDP_CONFIG:-$(cd ~ && (pwd -W 2>/dev/null || pwd))/povu-gate/kc_gate_users.json}   # outside every repository
export GATE_ERP_WEB_SECRET=$(grep '^ERP_WEB_SECRET=' "$ROOT/connect/.local/idp/.env" | cut -d= -f2-)   # not printed
export GATE_USER_EMAIL_DOMAIN=povu-demo.example.com   # Keycloak sends <username>@povu-demo.example.com, verified
export GATE_USERS='{"m52_procurement_officer": "povu-test-buyer", "m52_logistics_officer": "povu-test-logistics", "povu_owner": "owner", "gate_qc_synthetic": "povu-test-qc"}'
export GATE_NEW_USERS='{"povu_owner": {"roles": ["quality_officer", "procurement_officer"], "full_name": "POVU owner", "email": "povu.owner@povu-demo.example.com"}, "gate_qc_synthetic": {"roles": ["gate_qc_proposer"], "full_name": "Synthetic QC proposer (test)", "email": "povu-test-qc@povu-demo.example.com"}}'
# povu-test-qc: synthetic issuer for PackLab qc_result/revision_evidence rehearsals; quality.create only, never quality.approve,
# and no Keycloak credentials (it cannot sign in; PackLab's server token only names it as the issuer)
export GATE_NEW_ROLES='{"gate_qc_proposer": ["quality.view", "quality.create"]}'
export PUBLIC_APP_URL=${GATE_APP_URL:-http://127.0.0.1:3270}
export BACKEND_CORS_ORIGINS="[\"$PUBLIC_APP_URL\"]"

# Keycloak subjects of the synthetic users -> the seed links them (the file holds only subjects, no secret)
"$PY" -I - "$ROOT/connect/.local/idp/.env" "$GATE_IDP_CONFIG" <<'EOF'
import json, os, sys, urllib.parse, urllib.request
env = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if "=" in l)
form = urllib.parse.urlencode({"grant_type": "password", "client_id": "admin-cli",
                               "username": env["KC_ADMIN_USER"], "password": env["KC_ADMIN_PASSWORD"]}).encode()
tok = json.load(urllib.request.urlopen("http://localhost:8180/realms/master/protocol/openid-connect/token", form))["access_token"]
users = {}
H = {"Authorization": "Bearer " + tok, "Content-Type": "application/json"}
QC = {"username": "povu-test-qc", "firstName": "Test QC", "lastName": "Synthetic", "email": "povu-test-qc@povu-demo.example.com",
      "emailVerified": True, "enabled": True, "attributes": {"synthetic": ["true"],
      "povu_role_note": ["Synthetic QC issuer for PackLab rehearsals: no credentials, proposes only, never approves"]}}
if not json.load(urllib.request.urlopen(urllib.request.Request(
        "http://localhost:8180/admin/realms/povu/users?exact=true&username=povu-test-qc", headers=H))):
    urllib.request.urlopen(urllib.request.Request("http://localhost:8180/admin/realms/povu/users", json.dumps(QC).encode(), H, method="POST"))
for name in ("povu-test-buyer", "povu-test-logistics", "owner", "povu-test-qc"):
    u = json.load(urllib.request.urlopen(urllib.request.Request(
        "http://localhost:8180/admin/realms/povu/users?exact=true&username=" + name, headers=H)))[0]
    users[name] = {"sub": u["id"]}
    if name == "owner" and u.get("email") != "povu.owner@povu-demo.example.com":   # ERP web sign-in matches this verified address
        body = json.dumps({"email": "povu.owner@povu-demo.example.com", "emailVerified": True}).encode()
        urllib.request.urlopen(urllib.request.Request("http://localhost:8180/admin/realms/povu/users/" + u["id"], body, H, method="PUT"))
os.makedirs(os.path.dirname(sys.argv[2]), exist_ok=True)
json.dump({"users": users}, open(sys.argv[2], "w"))
EOF
cd "$ROOT/backend"
"$PY" scripts/m57_gate_seed.py | "$PY" -c "import json,sys; d=json.load(sys.stdin); print('seeded', d['issuer'], {k: v['erp_username'] for k, v in d['users'].items()}, 'packaging item', d['packaging_item']['code'])"
rm -f "$GATE_IDP_CONFIG"   # the seed adds stand-in client secrets to it; Keycloak's are the real ones
[ "${GATE_SEED_ONLY:-}" = 1 ] && { echo "seed only: backend and optimizer left running"; exit 0; }

# Shared load optimizer (services/load-optimizer, PackingSolver), loopback only, fresh bearer token per start
LO_PORT=${GATE_LOAD_OPTIMIZER_PORT:-18090}
docker image inspect povu-load-optimizer:gate >/dev/null 2>&1 || docker build -q -t povu-load-optimizer:gate "$ROOT/services/load-optimizer" >/dev/null
export LOAD_OPTIMIZER_URL=http://127.0.0.1:$LO_PORT LOAD_OPTIMIZER_TOKEN=$("$PY" -c "import secrets; print(secrets.token_urlsafe(32))")
docker rm -f idp-gate-load-optimizer >/dev/null 2>&1 || true
docker run -d --name idp-gate-load-optimizer --read-only -e LOAD_OPTIMIZER_TOKEN -p "127.0.0.1:$LO_PORT:8090" povu-load-optimizer:gate >/dev/null
for i in $(seq 1 30); do [ "$(curl -s -o /dev/null -w "%{http_code}" "$LOAD_OPTIMIZER_URL/health" 2>/dev/null)" = 200 ] && { echo "load optimizer up on $LOAD_OPTIMIZER_URL"; break; }; sleep 1; done

for pid in $(netstat -ano 2>/dev/null | grep ":$PORT .*LISTEN" | awk '{print $5}' | sort -u); do taskkill -F -T -PID "$pid" >/dev/null 2>&1 || kill "$pid" 2>/dev/null || true; done
TRUSTED_PROXIES=127.0.0.1/32 nohup "$PY" -m uvicorn app.main:app --port "$PORT" --host 127.0.0.1 >> "${GATE_LOG:-/tmp/idp_gate_erp.log}" 2>&1 &
for i in $(seq 1 60); do [ "$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:$PORT/health" 2>/dev/null)" = 200 ] && { echo "gate ERP up on http://127.0.0.1:$PORT"; exit 0; }; sleep 2; done
echo "gate ERP did not come up; see ${GATE_LOG:-/tmp/idp_gate_erp.log}"; exit 1
