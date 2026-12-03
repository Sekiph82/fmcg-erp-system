#!/usr/bin/env bash
# Creates connect/.local/idp/.env (never committed): Keycloak bootstrap admin, client secrets, the owner's one-time password
# (Keycloak makes the owner choose their own password and set up an authenticator app at first sign-in) and the synthetic
# test users' passwords and TOTP seeds. Re-running keeps existing values and adds missing ones. Nothing is printed.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .local/idp
F=.local/idp/.env
python - "$F" <<'EOF'
import base64, os, secrets, sys
tok = lambda: secrets.token_urlsafe(32)
seed = lambda: base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
vals = {
    "KC_ADMIN_USER": "povu-idp-admin", "KC_ADMIN_PASSWORD": tok(),
    "FORMULAB_SERVER_SECRET": tok(), "PACKLAB_SERVER_SECRET": tok(), "ERP_WEB_SECRET": tok(), "CONNECT_SECRET": tok(),
    "OWNER_TEMP_PASSWORD": tok(),
    "TEST_BUYER_PASSWORD": tok(), "TEST_BUYER_TOTP": seed(),
    "TEST_LOGISTICS_PASSWORD": tok(), "TEST_LOGISTICS_TOTP": seed(),
}
have = {l.split("=", 1)[0] for l in open(sys.argv[1])} if os.path.exists(sys.argv[1]) else set()
with open(sys.argv[1], "a", newline="\n") as f:
    f.write("".join(f"{k}={v}\n" for k, v in vals.items() if k not in have))
EOF
echo "connect/.local/idp/.env ready (values not printed)"
