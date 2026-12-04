#!/usr/bin/env bash
# Creates the ERP connector account (@povu-erp-connector, Synapse admin) once and stores its access token for the ERP in
# connect/.local/.env as CONNECT_ADMIN_URL / CONNECT_ADMIN_TOKEN. The one-time password is never stored or printed; the account
# signs in only with this token (rotate: delete the two lines and the account's devices, run again). Prints no secret.
set -euo pipefail
cd "$(dirname "$0")/.."
grep -q '^CONNECT_ADMIN_TOKEN=' .local/.env && { echo "connector token already present (not printed)"; exit 0; }
PORT=$(grep '^CONNECT_ADMIN_PORT=' .local/.env | cut -d= -f2- || true); PORT=${PORT:-8449}
PW=$(python -c "import secrets;print(secrets.token_urlsafe(32))")
export MSYS_NO_PATHCONV=1
DC="docker compose -f docker-compose.connect.yml --env-file .local/.env exec -T"
if ! $DC synapse register_new_matrix_user -u povu-erp-connector -p "$PW" --admin -c /data/secrets.yaml http://localhost:8008 >/dev/null 2>&1; then
  # account exists from an earlier run: give it the fresh password and the admin flag directly in the CONNECT database
  H=$($DC synapse hash_password -p "$PW" -c /data/secrets.yaml | tail -1)
  $DC connect-db psql -U synapse -d synapse -qc \
    "UPDATE users SET password_hash='$H', admin=1 WHERE name LIKE '@povu-erp-connector:%'" >/dev/null
fi
TOKEN=$(PW="$PW" PORT="$PORT" python -I - <<'PY'
import json, os, urllib.request
body = json.dumps({"type": "m.login.password", "identifier": {"type": "m.id.user", "user": "povu-erp-connector"},
                   "password": os.environ["PW"], "initial_device_display_name": "POVU ERP connector"}).encode()
req = urllib.request.Request(f"http://127.0.0.1:{os.environ['PORT']}/_matrix/client/v3/login", body, {"Content-Type": "application/json"})
print(json.load(urllib.request.urlopen(req))["access_token"])
PY
)
printf 'CONNECT_ADMIN_URL=http://127.0.0.1:%s\nCONNECT_ADMIN_TOKEN=%s\n' "$PORT" "$TOKEN" >> .local/.env
echo "connector account ready; CONNECT_ADMIN_URL/TOKEN written to connect/.local/.env (not printed)"
