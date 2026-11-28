#!/usr/bin/env bash
# M52 gate: full persona matrix on the frozen candidate, app running as the non-superuser erp_app role (RLS enforced).
set -u
# Gate work dir (not in the repo): a venv built with `pip install -r backend/requirements.txt pytest pytest-asyncio pytest-timeout`
# at $GATE_WORK_DIR/gatevenv, plus run logs. Default: ~/.m52_gate
export MSYS_NO_PATHCONV=1
SP=${GATE_WORK_DIR:-$HOME/.m52_gate}
export PATH="$SP/gatevenv/Scripts:$PATH"
ROOT=/c/Users/sekip/Desktop/fmcg-erp-system
LOG=$ROOT/coordination/milestones/M52/gate/06_persona_run.log
exec > "$LOG" 2>&1
cd "$ROOT"; echo "candidate $(git rev-parse --short HEAD) $(date -Iseconds)"
PW="Povu-Walk-$(date +%s)x"; export M52_PERSONA_PASSWORD="$PW" M52_PERSONA_TOTP_SEED=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP APP_DB_PASSWORD="erpapp-$RANDOM-walk"
OWNER=postgresql+asyncpg://postgres@127.0.0.1:25432/m52_walk
docker exec m49-gate-pg psql -U postgres -qc "DROP DATABASE IF EXISTS m52_walk WITH (FORCE)" -c "CREATE DATABASE m52_walk TEMPLATE m52_tmpl"
rm -rf coordination/milestones/M52/personas/results/*.json coordination/milestones/M52/personas/results/shots   # before the seed writes _ids/_tokens
cd backend
MIGRATION_DATABASE_URL=$OWNER python scripts/ensure_app_role.py
export PUBLIC_API_URL=http://localhost:8262 PUBLIC_APP_URL=http://localhost:3252
python -m uvicorn tests.provider_sim.saml_idp_m50_app:app --port 9440 > "$SP/idp.log" 2>&1 & IDP=$!
sleep 5
DATABASE_URL=$OWNER python scripts/seed_personas.py > "$SP/seed.log" 2>&1 || { echo "SEED FAILED"; tail -5 "$SP/seed.log"; kill $IDP; exit 1; }; tail -3 "$SP/seed.log"
docker rm -f m52walk-redis >/dev/null 2>&1; docker run -d --name m52walk-redis -p 127.0.0.1:46380:6379 redis:7-alpine >/dev/null
export REDIS_URL=redis://127.0.0.1:46380/0 PROVIDER_EGRESS=local BACKEND_CORS_ORIGINS='["http://localhost:3252","http://127.0.0.1:3252"]'
DATABASE_URL="postgresql+asyncpg://erp_app:$APP_DB_PASSWORD@127.0.0.1:25432/m52_walk" TRUSTED_PROXIES=127.0.0.1/32 \
  python -m uvicorn app.main:app --port 8262 --host 127.0.0.1 > "$SP/be_walk.log" 2>&1 & BE=$!
cd ../frontend
NEXT_DIST_DIR=.next-m52walk NEXT_PUBLIC_API_URL=http://localhost:8262 npx next build > "$SP/fe_build.log" 2>&1; echo "next build exit $?"
NEXT_DIST_DIR=.next-m52walk NEXT_PUBLIC_API_URL=http://localhost:8262 npx next start --port 3252 > "$SP/fe_walk.log" 2>&1 & FE=$!
sleep 15
export E2E_BASE_URL=http://localhost:3252 E2E_API_URL=http://localhost:8262 DATABASE_URL=$OWNER
echo "== flows $(date -Iseconds)"; node e2e/persona-matrix.mjs --flows --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -5
echo "== wide roles en (sweep) $(date -Iseconds)"; node e2e/persona-matrix.mjs --persona owner,admin,ceo,coo,cto,data_manager --locale en --viewport desktop,mobile --workers 4 2>&1 | tail -5
echo "== all en (sweep) $(date -Iseconds)"; node e2e/persona-matrix.mjs --persona all --locale en --viewport desktop,mobile --workers 6 2>&1 | tail -5
echo "== all sw,tr (no sweep) $(date -Iseconds)"; node e2e/persona-matrix.mjs --persona all --locale sw,tr --viewport desktop,mobile --workers 6 --no-sweep --merge-matrix 2>&1 | tail -5
echo "== retry $(date -Iseconds)"; node e2e/persona-matrix.mjs --persona all --locale en,sw,tr --viewport desktop,mobile --workers 6 --retry --no-sweep --merge-matrix 2>&1 | tail -5
echo "== done $(date -Iseconds)"
kill $FE $BE $IDP 2>/dev/null; sleep 3
for p in 3252 8262 9440; do for pid in $(netstat -ano | grep ":$p .*LISTEN" | awk '{print $5}' | sort -u); do taskkill //F //PID $pid >/dev/null 2>&1; done; done
docker rm -f -v m52walk-redis >/dev/null; rm -rf .next-m52walk; git checkout -- tsconfig.json 2>/dev/null
echo "teardown done"
