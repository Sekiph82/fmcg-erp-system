#!/bin/bash
# Committed 2026-12-19 (it ran as a scratch file for P-2 on 2026-12-14; re-score 25/26 noted it was not in the repo). Secrets are generated at run time, never written to the repo.
# P-2 laptop run of the mixed field/factory/HQ profile (perf/profile_driver.py) on m52_perf: web uvicorn --workers $1,
# RUN_BACKGROUND_JOBS_IN_WEB=false + separate app.worker, restricted role m52perf_app, worker settled 5 min. Lower bound only.
# usage: p2.sh <workers> <tag>      (walk stack must be stopped first: RAM)
set -euo pipefail
W=${1:?workers}; TAG=${2:?tag}
SP=$HOME/AppData/Local/Temp/claude/f1dd17e88af255b2/01ec6d4a-cc22-4238-9fe1-48b09d22e914/scratchpad
REPO=$HOME/Desktop/fmcg-erp-system
PERF=$REPO/coordination/milestones/M52/perf
VENV_PY=$SP/gatevenv/Scripts/python
SYS_PY=python
M52ENV=$SP/m52perfenv.sh
DB=m52_perf; PG_HOST=127.0.0.1; PG_PORT=25432
OUT=$PERF/p2_$TAG.json
cd "$REPO/backend"
[ -z "$(git status --porcelain -- app)" ] || { echo "backend/app dirty"; exit 1; }
docker ps --format "{{.Names}}" | grep -qx m52walk-redis || docker run -d --name m52walk-redis -p 127.0.0.1:46380:6379 redis:7-alpine >/dev/null   # disposable Redis

$SYS_PY - <<'PY'
import psutil
for p in psutil.process_iter(["cmdline"]):
    c = p.info["cmdline"] or []
    if c[-2:] == ["-m", "app.worker"]:
        p.kill(); print("killed old worker", p.pid)
PY

if [ ! -f "$M52ENV" ]; then
  PW=$($VENV_PY -c "import secrets;print(secrets.token_hex(16))")
  MIGRATION_DATABASE_URL=postgresql+asyncpg://postgres@$PG_HOST:$PG_PORT/$DB DATABASE_URL=postgresql+asyncpg://postgres@$PG_HOST:$PG_PORT/$DB \
    $VENV_PY -m alembic upgrade head
  MIGRATION_DATABASE_URL=postgresql+asyncpg://postgres@$PG_HOST:$PG_PORT/$DB APP_DB_USER=m52perf_app APP_DB_PASSWORD=$PW \
    $VENV_PY scripts/ensure_app_role.py >/dev/null
  cat > $M52ENV <<ENVEOF
export DATABASE_URL=postgresql+asyncpg://m52perf_app:$PW@$PG_HOST:$PG_PORT/$DB
export REDIS_URL=redis://127.0.0.1:46380/13
export AUTH_SNAPSHOT_TTL_S=10
export PROVIDER_EGRESS=local
export SEED_INITIAL_ADMIN=false
export SEED_DEMO_DATA=false
export RUN_BACKGROUND_JOBS_IN_WEB=false
export PATH="$SP/gatevenv/Scripts:\$PATH"
ENVEOF
  chmod 600 $M52ENV
fi

M52_ENV=$M52ENV bash perf/restart_workers.sh "$W"
( set -a; source $M52ENV; set +a; nohup $VENV_PY -m app.worker > $SP/m52worker.log 2>&1 & )

# tokens for the 300/50/10 perf users (already seeded; the script only adds what is missing), minted through the app
( set -a; source $M52ENV; set +a; PYTHONPATH=. $VENV_PY perf/seed_field_reps.py --dsn postgresql://postgres@$PG_HOST:$PG_PORT/$DB \
    --field 300 --factory 50 --hq 10 --tokens-out $SP/p2_tokens.json > $SP/p2_seed_$TAG.log 2>&1 )

sleep 300   # worker settles

$SYS_PY perf/profile_driver.py --base http://127.0.0.1:8252 --tokens $SP/p2_tokens.json --steps "${STEPS:-30,60,120,240,360}" \
  --step-duration "${STEP_S:-120}" --warmup "${WARMUP_S:-30}" --stop-after-fail --out "$OUT"
rm -f $SP/p2_tokens.json
$SYS_PY perf/report.py "$OUT" > "${OUT%.json}.md"
FO=$($SYS_PY -c "import json,sys;print(json.load(open(sys.argv[1])).get('field_orders_ok',0))" "$OUT")
$SYS_PY perf/integrity_check.py --dsn postgresql://postgres@$PG_HOST:$PG_PORT/$DB --manifest "$PERF/seed_manifest.json" \
  --field-orders "$FO" --out "$PERF/p2_${TAG}_integrity.json" || echo "INTEGRITY CHECK FAILED"
grep -E "max users within budget|first step outside" "${OUT%.json}.md" || true
echo "done $TAG"
