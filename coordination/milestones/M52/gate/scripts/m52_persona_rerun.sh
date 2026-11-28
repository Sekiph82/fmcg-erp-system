#!/usr/bin/env bash
# M52 gate: full persona matrix on the frozen candidate, app running as the non-superuser erp_app role (RLS enforced).
set -u
# Gate work dir (not in the repo): a venv built with `pip install -r backend/requirements.txt pytest pytest-asyncio pytest-timeout`
# at $GATE_WORK_DIR/gatevenv, plus run logs. Default: ~/.m52_gate
export MSYS_NO_PATHCONV=1
SP=${GATE_WORK_DIR:-$HOME/.m52_gate}
export PATH="$SP/gatevenv/Scripts:$PATH"
ROOT=/c/Users/sekip/Desktop/fmcg-erp-system
LOG=$ROOT/coordination/milestones/M52/gate/08_persona_rerun.log
exec > "$LOG" 2>&1
cd "$ROOT"; echo "candidate $(git rev-parse --short HEAD) $(date -Iseconds)"
PW="Povu-Walk-$(date +%s)x"; export M52_PERSONA_PASSWORD="$PW" M52_PERSONA_TOTP_SEED=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP APP_DB_PASSWORD="erpapp-$RANDOM-walk"
OWNER=postgresql+asyncpg://postgres@127.0.0.1:25432/m52_walk
docker exec m49-gate-pg psql -U postgres -qc "DROP DATABASE IF EXISTS m52_walk WITH (FORCE)" -c "CREATE DATABASE m52_walk TEMPLATE m52_tmpl"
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
echo "== rerun group 1 $(date -Iseconds)"; node e2e/persona-matrix.mjs --retry --workers 3 --persona S.owner,S.admin,S.company_admin,S.scoped_finance_manager 2>&1 | tail -5
echo "== rerun group 2 $(date -Iseconds)"; node e2e/persona-matrix.mjs --retry --workers 3 --persona M52.S02.T045.P01,M52.S02.T045.P02,M52.S02.T045.P03,M52.S02.T045.P04,M52.S02.T045.P05,M52.S02.T045.P06,M52.S02.T045.P07,M52.S02.T045.P08,M52.S02.T045.P09,M52.S02.T045.P10,M52.S02.T045.P12,M52.S02.T045.P14,M52.S02.T045.P18,M52.S02.T045.P19,M52.S02.T045.P20,M52.S02.T045.P21,M52.S02.T045.P22,M52.S02.T045.P23,M52.S02.T045.P24,M52.S02.T045.P25,M52.S02.T045.P26,M52.S02.T045.P27,M52.S02.T045.P28,M52.S02.T045.P30,M52.S02.T045.P31,M52.S02.T045.P32,M52.S02.T045.P33,M52.S02.T045.P34,M52.S02.T045.P35,M52.S02.T045.P36 2>&1 | tail -5
echo "== rerun group 3 $(date -Iseconds)"; node e2e/persona-matrix.mjs --retry --workers 3 --persona S.ceo,S.coo,S.cto,S.cfo,S.cmo,S.brand_manager,S.digital_marketing_manager,S.marketing_manager,S.trade_marketing_manager,S.field_marketing_agent,S.read_only_auditor,S.shop_floor_operator,S.payroll_officer,S.data_manager,S.factory_manager,S.procurement_manager,S.procurement_officer,S.production_manager,S.production_supervisor,S.quality_manager,S.warehouse_manager,S.finance_manager --merge-matrix 2>&1 | tail -5
echo "== done $(date -Iseconds)"
kill $FE $BE $IDP 2>/dev/null; sleep 3
for p in 3252 8262 9440; do for pid in $(netstat -ano | grep ":$p .*LISTEN" | awk '{print $5}' | sort -u); do taskkill //F //PID $pid >/dev/null 2>&1; done; done
docker rm -f -v m52walk-redis >/dev/null; rm -rf .next-m52walk; git checkout -- tsconfig.json 2>/dev/null
echo "teardown done"
