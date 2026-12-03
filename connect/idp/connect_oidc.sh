#!/usr/bin/env bash
# Points POVU CONNECT (Synapse) at the local POVU identity provider (realm povu, client povu-connect) and restarts Synapse.
# Writes connect/.local/synapse/oidc.yaml (gitignored; holds the client secret). Prints no secret.
# The browser goes to http://localhost:8180; Synapse itself reaches Keycloak as host.docker.internal:8180 (the issuer stays
# http://localhost:8180/realms/povu, which is what the tokens carry). skip_verification allows plain HTTP for this local
# gate only; production uses the HTTPS issuer with discovery.
set -euo pipefail
cd "$(dirname "$0")/.."
python -I - .local/idp/.env .local/synapse/oidc.yaml <<'PY'
import json, sys
env = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if "=" in l)
pub, internal = "http://localhost:8180/realms/povu", "http://host.docker.internal:8180/realms/povu"
oidc = f"{internal}/protocol/openid-connect"
cfg = {"oidc_providers": [{
    "idp_id": "povu", "idp_name": "POVU", "issuer": pub, "discover": False, "skip_verification": True,
    "authorization_endpoint": f"{pub}/protocol/openid-connect/auth", "token_endpoint": f"{oidc}/token",
    "jwks_uri": f"{oidc}/certs", "userinfo_endpoint": f"{oidc}/userinfo",
    "client_id": "povu-connect", "client_secret": env["CONNECT_SECRET"], "client_auth_method": "client_secret_post",
    "scopes": ["openid", "profile"], "pkce_method": "always", "allow_existing_users": False,
    "user_mapping_provider": {"config": {"subject_claim": "sub", "localpart_template": "{{ user.preferred_username }}",
                                         "display_name_template": "{{ user.given_name }}"}},
}]}
open(sys.argv[2], "w", newline="\n").write(json.dumps(cfg, indent=2))   # JSON is valid YAML
PY
docker compose -f docker-compose.connect.yml --env-file .local/.env up -d synapse >/dev/null
echo "Synapse restarted with the POVU identity provider (secret not printed)"
