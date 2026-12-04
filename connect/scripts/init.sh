#!/usr/bin/env bash
# Creates connect/.local/ (never committed): DB password, Synapse secrets and signing key. Re-running keeps existing secrets.
set -euo pipefail
cd "$(dirname "$0")/.."
SYNAPSE_IMAGE=$(python -c "import json;print(json.load(open('UPSTREAM.lock.json'))['components']['synapse']['image'])")
mkdir -p .local/synapse .local/pg .local/caddy
rnd() { python -c "import secrets;print(secrets.token_urlsafe(32))"; }
if [ ! -f .local/.env ]; then
  printf 'CONNECT_DB_PASSWORD=%s\nCONNECT_PORT=8448\n' "$(rnd)" > .local/.env
fi
DBPW=$(grep '^CONNECT_DB_PASSWORD=' .local/.env | cut -d= -f2-)
if [ ! -f .local/synapse/secrets.yaml ]; then
  cat > .local/synapse/secrets.yaml <<EOF
registration_shared_secret: "$(rnd)"
macaroon_secret_key: "$(rnd)"
form_secret: "$(rnd)"
database:
  name: psycopg2
  args: {user: synapse, password: "$DBPW", database: synapse, host: connect-db, cp_min: 2, cp_max: 10}
EOF
fi
# single sign-on providers (filled by connect/idp/connect_oidc.sh from the POVU identity provider); none until then
[ -f .local/synapse/oidc.yaml ] || echo "oidc_providers: []" > .local/synapse/oidc.yaml
# partner phone sign-in (M53.S01.T003): the ERP signs a 2-minute JWT after the SMS code; Synapse accepts it with the same secret
if [ ! -f .local/synapse/jwt.yaml ]; then
  grep -q '^CONNECT_JWT_SECRET=' .local/.env || printf 'CONNECT_JWT_SECRET=%s
' "$(rnd)" >> .local/.env
  JS=$(grep '^CONNECT_JWT_SECRET=' .local/.env | cut -d= -f2-)
  printf 'jwt_config:
  enabled: true
  secret: "%s"
  algorithm: HS256
  subject_claim: sub
  issuer: povu-erp
  audiences: [povu-connect]
' "$JS" > .local/synapse/jwt.yaml
fi
if [ ! -f .local/synapse/signing.key ]; then
  MSYS_NO_PATHCONV=1 docker run --rm --entrypoint python "$SYNAPSE_IMAGE" -m synapse._scripts.generate_signing_key > .local/synapse/signing.key
fi
echo "connect/.local ready (secrets not printed)"
