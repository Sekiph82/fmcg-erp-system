#!/usr/bin/env bash
# Gate ERP wired to the local Keycloak realm povu (TEST ONLY, synthetic data, disposable database).
# Needs: Keycloak up and configured (connect/idp/README section), a disposable ERP database with the M52 personas, a Redis.
#   GATE_DB_URL=postgresql+asyncpg://...:25432/idp_gate GATE_REDIS_URL=redis://...:46380/5 [GATE_PORT=8270] [PYTHON=...] \
#     bash connect/idp/gate_erp_up.sh
# Links: povu-test-buyer -> m52_procurement_officer, povu-test-logistics -> m52_logistics_officer (neither can approve).
# Service accounts formulab-server / packlab-server with the scopes of connect/idp/configure_realm.py. Prints no secret.
# Stop: kill the uvicorn listening on GATE_PORT (Windows: taskkill /F /T /PID <pid from netstat -ano>).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && (pwd -W 2>/dev/null || pwd))   # Windows path for a Windows python
PORT=${GATE_PORT:-8270}
PY=${PYTHON:-python}
export DATABASE_URL=$GATE_DB_URL REDIS_URL=$GATE_REDIS_URL PROVIDER_EGRESS=local
export PUBLIC_API_URL=http://127.0.0.1:$PORT ECOSYSTEM_PUBLIC_BASE_URL=http://127.0.0.1:$PORT
export GATE_IDP_ISSUER=http://localhost:8180/realms/povu
export GATE_IDP_CONFIG=${GATE_IDP_CONFIG:-$(cd ~ && (pwd -W 2>/dev/null || pwd))/povu-gate/kc_gate_users.json}   # outside every repository
export GATE_USERS='{"m52_procurement_officer": "povu-test-buyer", "m52_logistics_officer": "povu-test-logistics"}'

# Keycloak subjects of the synthetic users -> the seed links them (the file holds only subjects, no secret)
"$PY" -I - "$ROOT/connect/.local/idp/.env" "$GATE_IDP_CONFIG" <<'EOF'
import json, os, sys, urllib.parse, urllib.request
env = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if "=" in l)
form = urllib.parse.urlencode({"grant_type": "password", "client_id": "admin-cli",
                               "username": env["KC_ADMIN_USER"], "password": env["KC_ADMIN_PASSWORD"]}).encode()
tok = json.load(urllib.request.urlopen("http://localhost:8180/realms/master/protocol/openid-connect/token", form))["access_token"]
users = {}
for name in ("povu-test-buyer", "povu-test-logistics"):
    req = urllib.request.Request("http://localhost:8180/admin/realms/povu/users?exact=true&username=" + name,
                                 headers={"Authorization": "Bearer " + tok})
    users[name] = {"sub": json.load(urllib.request.urlopen(req))[0]["id"]}
os.makedirs(os.path.dirname(sys.argv[2]), exist_ok=True)
json.dump({"users": users}, open(sys.argv[2], "w"))
EOF
cd "$ROOT/backend"
"$PY" scripts/m57_gate_seed.py | "$PY" -c "import json,sys; d=json.load(sys.stdin); print('seeded', d['issuer'], {k: v['erp_username'] for k, v in d['users'].items()})"
rm -f "$GATE_IDP_CONFIG"   # the seed adds stand-in client secrets to it; Keycloak's are the real ones

for pid in $(netstat -ano 2>/dev/null | grep ":$PORT .*LISTEN" | awk '{print $5}' | sort -u); do taskkill -F -T -PID "$pid" >/dev/null 2>&1 || kill "$pid" 2>/dev/null || true; done
TRUSTED_PROXIES=127.0.0.1/32 nohup "$PY" -m uvicorn app.main:app --port "$PORT" --host 127.0.0.1 >> "${GATE_LOG:-/tmp/idp_gate_erp.log}" 2>&1 &
for i in $(seq 1 60); do [ "$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:$PORT/health" 2>/dev/null)" = 200 ] && { echo "gate ERP up on http://127.0.0.1:$PORT"; exit 0; }; sleep 2; done
echo "gate ERP did not come up; see ${GATE_LOG:-/tmp/idp_gate_erp.log}"; exit 1
