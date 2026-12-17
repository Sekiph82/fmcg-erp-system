#!/usr/bin/env bash
# M52 closure gate (personas/run_stack.md section 5) on one frozen SHA, with the walk stack used since 2026-12-10:
# provider simulators (8765), TLS media (8766), CBK stand-in (8767), pdf-render sidecar (3270), Mailpit SMTP (41026),
# SAML IdP simulator (9440), web-phase backend through m52_walk_sims.py (8262, non-superuser erp_app role, RLS on),
# Next production build (3252), disposable Redis (46380). Synthetic POVU data, PROVIDER_EGRESS=local, disposable DB only.
# Every result file under personas/results is deleted first, so every cell runs again (a forced run).
# Usage: GATE_WORK_DIR=<dir with gatevenv> bash m52_closure_gate.sh     (template: GATE_TEMPLATE, default m52_tmpl)
set -u
export MSYS_NO_PATHCONV=1
SP=${GATE_WORK_DIR:-$HOME/.m52_gate}
export PATH="$SP/gatevenv/Scripts:$PATH"
ROOT=$(cd "$(dirname "$0")/../../../../.." && pwd)
cd "$ROOT"; SHA=$(git rev-parse --short HEAD)
EV=${GATE_EV:-$ROOT/coordination/milestones/M52/gate/closure_$SHA}; mkdir -p "$EV"
exec > "$EV/gate.log" 2>&1
dirty() { git -C "$ROOT" status --short backend/app backend/alembic backend/scripts frontend/src frontend/e2e | tr '\n' ' '; }
echo "candidate $SHA tree_dirty=[$(dirty)] $(date -Iseconds)"
TEMPLATE=${GATE_TEMPLATE:-m52_tmpl}
export M52_PERSONA_PASSWORD="Povu-Walk-$(date +%s)x"
export M52_PERSONA_TOTP_SEED=$(python -c "import base64,os;print(base64.b32encode(os.urandom(20)).decode())")
export APP_DB_PASSWORD="erpapp-$(python -c 'import secrets;print(secrets.token_hex(8))')"
export M52_INTERNAL_TOKEN="walk-$(python -c 'import secrets;print(secrets.token_hex(16))')"
OWNER=postgresql+asyncpg://postgres@127.0.0.1:25432/m52_walk
APPDB="postgresql+asyncpg://erp_app:$APP_DB_PASSWORD@127.0.0.1:25432/m52_walk"
step() { echo "== $1 $(date -Iseconds)"; }
killport() { for p in "$@"; do for pid in $(netstat -ano | grep ":$p .*LISTEN" | awk '{print $5}' | sort -u); do taskkill /F /T /PID $pid >/dev/null 2>&1; done; done; }
waitport() { for i in $(seq 1 90); do netstat -ano | grep -q ":$1 .*LISTEN" && return 0; sleep 2; done; echo "PORT $1 DID NOT OPEN"; return 1; }
PORTS="3252 8262 9440 8765 8766 8767 3270"
killport $PORTS
sleep 2; netstat -ano | grep -E ":(3252|8262|9440|8765|8766|8767|3270) .*LISTEN" && { echo "PORT STILL IN USE: an old server would answer the tests, abort"; exit 1; }

step "matrix regen"; PYTHONIOENCODING=utf-8 python backend/scripts/persona_matrix.py 2>&1 | tail -1
echo "after regen tree_dirty=[$(dirty)]"
docker exec m49-gate-pg psql -U postgres -qc "DROP DATABASE IF EXISTS m52_walk WITH (FORCE)" -c "CREATE DATABASE m52_walk TEMPLATE $TEMPLATE"
echo "walk db head $(docker exec m49-gate-pg psql -U postgres -d m52_walk -At -c 'select version_num from alembic_version')"
R=coordination/milestones/M52/personas/results
rm -rf $R/*.json $R/shots $R/social_ads

step "services"
docker rm -f -v m52walk-redis m52gate-mailpit >/dev/null 2>&1
docker run -d --name m52walk-redis -p 127.0.0.1:46380:6379 redis:7-alpine >/dev/null
docker run -d --name m52gate-mailpit -p 127.0.0.1:41026:1025 axllent/mailpit:latest >/dev/null
export REDIS_URL=redis://127.0.0.1:46380/0 PROVIDER_EGRESS=local M52_REDIS_CONTAINER=m52walk-redis
(cd services/pdf-render && INTERNAL_SERVICE_TOKEN="$M52_INTERNAL_TOKEN" PORT=3270 HOST=127.0.0.1 node server.mjs > "$SP/pdfrender.log" 2>&1) & PDF=$!
cd backend
MIGRATION_DATABASE_URL=$OWNER python scripts/ensure_app_role.py
python scripts/m52_walk_sims.py sims > "$SP/sims.log" 2>&1 & SIMS=$!
python scripts/m52_walk_sims.py https-media > "$SP/media.log" 2>&1 & MEDIA=$!
python -m uvicorn tests.provider_sim.cbk_app:create_cbk_app --factory --host 127.0.0.1 --port 8767 > "$SP/cbk.log" 2>&1 & CBK=$!
export PUBLIC_API_URL=http://localhost:8262 PUBLIC_APP_URL=http://localhost:3252
python -m uvicorn tests.provider_sim.saml_idp_m50_app:app --port 9440 > "$SP/idp.log" 2>&1 & IDP=$!
for p in 8765 8766 8767 9440 3270; do waitport $p || exit 1; done
export SSL_CERT_FILE="$(grep -a '^cert ' "$SP/media.log" | awk '{print $2}')"
export M52_CBK_URL=http://127.0.0.1:8767/ M52_PDF_RENDER=127.0.0.1:3270 M52_SMTP=127.0.0.1:41026

step "seed"
DATABASE_URL=$OWNER python scripts/seed_personas.py > "$SP/seed.log" 2>&1 || { echo "SEED FAILED"; tail -5 "$SP/seed.log"; exit 1; }; tail -3 "$SP/seed.log"
grep -a ": ERROR" "$SP/seed.log" && { echo "SEED FIXTURE ERRORS: results would be invalid, abort"; exit 1; }

webbe() {   # web-phase backend (OAuth/mail/SEO/LLM/voice/warehouse/CBK/pdf-render/SMTP simulators)
  killport 8262; sleep 2
  DATABASE_URL="$APPDB" python scripts/m52_walk_sims.py backend web > "$SP/be_walk.log" 2>&1 &
  BE=$!; waitport 8262 || exit 1; sleep 5
  grep -aq "error while attempting to bind" "$SP/be_walk.log" && { echo "BACKEND DID NOT START (port busy), abort"; exit 1; }
}
webbe
cd ../frontend
rm -rf .next-m52gate
NEXT_DIST_DIR=.next-m52gate NEXT_PUBLIC_API_URL=http://localhost:8262 npx next build > "$SP/fe_build.log" 2>&1; echo "next build exit $?"
NEXT_DIST_DIR=.next-m52gate NEXT_PUBLIC_API_URL=http://localhost:8262 npx next start --port 3252 > "$SP/fe_walk.log" 2>&1 & FE=$!
waitport 3252 || exit 1; sleep 10
export E2E_BASE_URL=http://localhost:3252 E2E_API_URL=http://localhost:8262 DATABASE_URL=postgresql://postgres@127.0.0.1:25432/m52_walk
export M52_BACKEND_LOG="$(cygpath -w "$SP/be_walk.log")"   # dev delivery mode logs the quote signer code; the driver reads it there
M="node e2e/persona-matrix.mjs"
W=${GATE_WORKERS:-4}
step "flows";   $M --flows --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -5
step "matrix";  $M --persona all --locale en,sw,tr --viewport desktop,mobile --workers $W --merge-matrix --no-shots 2>&1 | tail -5
step "retry";   $M --persona all --locale en,sw,tr --viewport desktop,mobile --workers $W --retry --merge-matrix --no-shots 2>&1 | tail -5
step "audit";   $M --audit --prune 2>&1 | tail -3; $M --audit 2>&1 | tail -5
step "actions"; $M --actions --locale en,sw,tr --viewport desktop,mobile --workers 3 2>&1 | tail -8
step "a11y";    $M --a11y --locale en --viewport desktop,mobile --workers 3 2>&1 | tail -5
step "layout";  $M --layout 2>&1 | tail -5

# provider-simulator domains: backend restarted per phase (the provider URL settings are shared), run serially
cd ../backend
sa() {   # sa <phase> <tier> <domain...>
  local ph=$1 tier=$2; shift 2
  killport 8262; sleep 2
  DATABASE_URL="$APPDB" M52_LINKEDIN_TIER=$tier python scripts/m52_walk_sims.py backend $ph > "$SP/be_$ph.log" 2>&1 &
  waitport 8262 || exit 1; sleep 8
  for d in "$@"; do step "social-ads $d ($ph/$tier)"; (cd ../frontend && node e2e/social-ads-matrix.mjs --domain $d --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -6); done
}
sa social standard social dmm
sa ads standard ads ads-formats studio
sa audience standard audience
sa ads development ads-tier
PYTHONIOENCODING=utf-8 python scripts/m52_social_ads_matrix.py --merge 2>&1 | tail -3
webbe
cd ../frontend
step "actions delegated"; $M --actions --flow AD,AU,SO --viewport desktop 2>&1 | tail -5
step "done"
echo "end tree_dirty=[$(dirty)] $(git rev-parse --short HEAD)"

kill $FE $BE $IDP $SIMS $MEDIA $CBK $PDF 2>/dev/null; sleep 3
killport $PORTS
docker rm -f -v m52walk-redis m52gate-mailpit >/dev/null; rm -rf .next-m52gate
echo "teardown done $(date -Iseconds)"
