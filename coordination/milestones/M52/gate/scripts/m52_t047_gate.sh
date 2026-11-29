#!/usr/bin/env bash
# M52 T047 closure gate (personas/run_stack.md section 5) on the frozen candidate, one disposable stack:
# flows, full persona matrix en/sw/tr with sweep, retry, coverage audit, actions, a11y, 390 px layout, social/ads/audience simulators.
# App runs as the non-superuser erp_app role (RLS enforced), PROVIDER_EGRESS=local, synthetic POVU data only.
set -u
export MSYS_NO_PATHCONV=1
SP=${GATE_WORK_DIR:-$HOME/.m52_gate}
export PATH="$SP/gatevenv/Scripts:$PATH"
ROOT=/c/Users/sekip/Desktop/fmcg-erp-system
cd "$ROOT"; SHA=$(git rev-parse --short HEAD)
EV=$ROOT/coordination/milestones/M52/gate/rerun_$SHA; mkdir -p "$EV"
exec > "$EV/06_t047_gate.log" 2>&1
echo "candidate $SHA $(date -Iseconds)"
PW="Povu-Walk-$(date +%s)x"; export M52_PERSONA_PASSWORD="$PW" M52_PERSONA_TOTP_SEED=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP APP_DB_PASSWORD="erpapp-$RANDOM-walk"
OWNER=postgresql+asyncpg://postgres@127.0.0.1:25432/m52_walk
APPDB="postgresql+asyncpg://erp_app:$APP_DB_PASSWORD@127.0.0.1:25432/m52_walk"
step() { echo "== $1 $(date -Iseconds)"; }
killport() { for p in "$@"; do for pid in $(netstat -ano | grep ":$p .*LISTEN" | awk '{print $5}' | sort -u); do taskkill /F /T /PID $pid >/dev/null 2>&1; done; done; }
killport 3252 8262 9440 8765 8766
sleep 2; netstat -ano | grep -E ":(3252|8262|9440|8765|8766) .*LISTEN" && { echo "PORT STILL IN USE: an old server would answer the tests, abort"; exit 1; }

step "matrix regen"; PYTHONIOENCODING=utf-8 python backend/scripts/persona_matrix.py 2>&1 | tail -2
docker exec m49-gate-pg psql -U postgres -qc "DROP DATABASE IF EXISTS m52_walk WITH (FORCE)" -c "CREATE DATABASE m52_walk TEMPLATE m52_tmpl"
rm -rf coordination/milestones/M52/personas/results/*.json coordination/milestones/M52/personas/results/shots coordination/milestones/M52/personas/results/social_ads
cd backend
MIGRATION_DATABASE_URL=$OWNER python scripts/ensure_app_role.py
export PUBLIC_API_URL=http://localhost:8262 PUBLIC_APP_URL=http://localhost:3252
python -m uvicorn tests.provider_sim.saml_idp_m50_app:app --port 9440 > "$SP/idp.log" 2>&1 & IDP=$!
sleep 5
DATABASE_URL=$OWNER python scripts/seed_personas.py > "$SP/seed.log" 2>&1 || { echo "SEED FAILED"; tail -5 "$SP/seed.log"; kill $IDP; exit 1; }; tail -3 "$SP/seed.log"
grep -a ": ERROR" "$SP/seed.log" && { echo "SEED FIXTURE ERRORS: results would be invalid, abort"; kill $IDP; exit 1; }
docker rm -f -v m52walk-redis >/dev/null 2>&1; docker run -d --name m52walk-redis -p 127.0.0.1:46380:6379 redis:7-alpine >/dev/null
export REDIS_URL=redis://127.0.0.1:46380/0 PROVIDER_EGRESS=local BACKEND_CORS_ORIGINS='["http://localhost:3252","http://127.0.0.1:3252"]'
DATABASE_URL="$APPDB" TRUSTED_PROXIES=127.0.0.1/32 python -m uvicorn app.main:app --port 8262 --host 127.0.0.1 > "$SP/be_walk.log" 2>&1 & BE=$!
cd ../frontend
NEXT_DIST_DIR=.next-m52walk NEXT_PUBLIC_API_URL=http://localhost:8262 npx next build > "$SP/fe_build.log" 2>&1; echo "next build exit $?"
NEXT_DIST_DIR=.next-m52walk NEXT_PUBLIC_API_URL=http://localhost:8262 npx next start --port 3252 > "$SP/fe_walk.log" 2>&1 & FE=$!
sleep 15
export E2E_BASE_URL=http://localhost:3252 E2E_API_URL=http://localhost:8262 DATABASE_URL=$OWNER M52_REDIS_CONTAINER=m52walk-redis
export M52_BACKEND_LOG="$(cygpath -w "$SP/be_walk.log")"   # dev delivery mode logs the quote signer code; the driver reads it there
grep -aq "error while attempting to bind" "$SP/be_walk.log" && { echo "BACKEND DID NOT START (port busy), abort"; exit 1; }
M="node e2e/persona-matrix.mjs"
step "flows";        $M --flows --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -5
step "matrix";       $M --persona all --locale en,sw,tr --viewport desktop,mobile --workers 6 --merge-matrix 2>&1 | tail -5
step "retry";        $M --persona all --locale en,sw,tr --viewport desktop,mobile --workers 6 --retry --merge-matrix 2>&1 | tail -5
step "audit";        $M --audit --prune 2>&1 | tail -3; $M --audit 2>&1 | tail -5
step "actions";      $M --actions --locale en,sw,tr --viewport desktop,mobile --workers 3 2>&1 | tail -8
step "a11y";         $M --a11y --locale en --viewport desktop,mobile --workers 3 2>&1 | tail -5
step "layout";       $M --layout 2>&1 | tail -5
kill $BE 2>/dev/null; sleep 3; killport 8262

# provider-simulator domains: backend restarted per phase (shared provider URL settings), run serially
cd ../backend
python scripts/m52_walk_sims.py sims > "$SP/sims.log" 2>&1 & SIMS=$!
python scripts/m52_walk_sims.py https-media > "$SP/media.log" 2>&1 & MEDIA=$!
sleep 8
export SSL_CERT_FILE="$(grep -a '^cert ' "$SP/media.log" | awk '{print $2}')"
sa() {   # sa <phase> <tier> <domain...>
  local ph=$1 tier=$2; shift 2
  killport 8262
  DATABASE_URL="$APPDB" M52_LINKEDIN_TIER=$tier python scripts/m52_walk_sims.py backend $ph > "$SP/be_$ph.log" 2>&1 &
  sleep 12
  for d in "$@"; do step "social-ads $d ($ph/$tier)"; (cd ../frontend && node e2e/social-ads-matrix.mjs --domain $d --viewport desktop,mobile 2>&1 | tail -6); done
}
sa social standard social
sa ads standard ads ads-formats studio
sa audience standard audience
sa ads development ads-tier
killport 8262
PYTHONIOENCODING=utf-8 python scripts/m52_social_ads_matrix.py --merge 2>&1 | tail -3
DATABASE_URL="$APPDB" TRUSTED_PROXIES=127.0.0.1/32 python -m uvicorn app.main:app --port 8262 --host 127.0.0.1 > "$SP/be_walk2.log" 2>&1 & BE=$!
sleep 12
cd ../frontend
step "actions delegated"; $M --actions --flow AD,AU,SO --viewport desktop 2>&1 | tail -5
step "done"

kill $FE $BE $IDP $SIMS $MEDIA 2>/dev/null; sleep 3
killport 3252 8262 9440 8765 8766
docker rm -f -v m52walk-redis >/dev/null; rm -rf .next-m52walk; git checkout -- tsconfig.json 2>/dev/null
echo "teardown done $(date -Iseconds)"
