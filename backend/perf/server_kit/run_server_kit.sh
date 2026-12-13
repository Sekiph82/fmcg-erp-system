#!/usr/bin/env bash
# Server perf kit: capacity ramp of the ERP on the real server, against a STAGING stack with its own disposable database.
# Never run against production data. See README.md next to this file.
#
#   backend/perf/server_kit/run_server_kit.sh [init|up|seed|run|report|down|all]      (default: all = init up seed run report down)
#
# Knobs (environment): WEB_CONCURRENCY=2  STEPS=60,120,240,360,480,600  MIX=field=300,factory=50,hq=10  STEP_S=180  WARMUP_S=60
#   THINK=field=20-60,factory=10-40,hq=15-60  FIELD_N=300 FACTORY_N=50 HQ_N=10 (seeded users)  SETTLE_S=300  KEEP=1 (skip `down -v`)
#   PERF_PROJECT=fmcg-erp-perf  PERF_STATE=~/fmcg-erp-perf-results  OUT=$PERF_STATE/<timestamp> (set OUT when running steps one by one)
# Secrets stay in .env.staging (generated, never printed) and in the tokens file (mode 600, deleted at the end).
set -euo pipefail

REPO=$(cd "$(dirname "$0")/../../.." && pwd)
cd "$REPO"
PROJECT=${PERF_PROJECT:-fmcg-erp-perf}
ENVF=.env.staging
DC="docker compose -p $PROJECT --env-file $ENVF -f docker-compose.prod.yml -f docker-compose.staging.yml"
BASE=http://127.0.0.1:18000                      # docker-compose.staging.yml publishes the backend here (127.0.0.1 only)
STEPS=${STEPS:-60,120,240,360,480,600}; MIX=${MIX:-field=300,factory=50,hq=10}; STEP_S=${STEP_S:-180}; WARMUP_S=${WARMUP_S:-60}
THINK=${THINK:-field=20-60,factory=10-40,hq=15-60}
FIELD_N=${FIELD_N:-300}; FACTORY_N=${FACTORY_N:-50}; HQ_N=${HQ_N:-10}; SETTLE_S=${SETTLE_S:-300}
WEB_CONCURRENCY=${WEB_CONCURRENCY:-2}
STATE=${PERF_STATE:-$HOME/fmcg-erp-perf-results}   # outside the checkout; keeps the seed manifest between runs
OUT=${OUT:-$STATE/$(date +%Y%m%d_%H%M%S)}
mkdir -p "$OUT"
# owner DSN built INSIDE the containers from their own env (POSTGRES_* come from .env.staging); never expanded on the host
OWNER_DSN='postgresql://$POSTGRES_USER:$POSTGRES_PASSWORD@db:5432/$POSTGRES_DB'

die() { echo "server kit: $*" >&2; exit 1; }
setenv() {   # setenv KEY VALUE: replace or append a line in .env.staging without echoing it
  if grep -q "^$1=" "$ENVF"; then sed -i "s|^$1=.*|$1=$2|" "$ENVF"; else printf '%s=%s\n' "$1" "$2" >> "$ENVF"; fi
}
env_get() { grep "^$1=" "$ENVF" | head -1 | cut -d= -f2-; }

preflight() {
  command -v docker >/dev/null || die "docker missing"
  python3 -c "import httpx, psutil" 2>/dev/null || die "driver host needs python3 with httpx and psutil: python3 -m pip install --user httpx psutil"
  # docker-compose.prod.yml also loads .env.production when it exists: production provider keys (M-Pesa, SMS, mail) must never
  # reach the perf stack, so the kit runs from its own checkout that has no .env.production
  [ ! -e .env.production ] || die ".env.production present in $REPO: use a separate checkout for the perf kit (README)"
  [ "$PROJECT" != "$(basename "$REPO")" ] || die "PERF_PROJECT must differ from the production compose project ($(basename "$REPO"))"
  [ -f "$ENVF" ] || die "$ENVF missing: run '$0 init' first"
  case "$(env_get POSTGRES_DB)" in m52_*) ;; *) die "$ENVF must use a disposable database named m52_* (POSTGRES_DB), see README";; esac
}

init() {   # a fresh staging env file pointed at the disposable database m52_perf
  [ ! -e .env.production ] || die ".env.production present in $REPO: use a separate checkout for the perf kit (README)"
  [ ! -f "$ENVF" ] || { case "$(env_get POSTGRES_DB)" in m52_*) echo "$ENVF already set up for perf"; return;; *) die "$ENVF exists for another staging use; move it away first";; esac; }
  python3 scripts/make_staging_env.py
  local pw; pw=$(env_get POSTGRES_PASSWORD)
  setenv POSTGRES_DB m52_perf
  setenv DATABASE_URL "postgresql+asyncpg://$(env_get POSTGRES_USER):$pw@db:5432/m52_perf"
  setenv APP_DB_USER m52perf_app
  setenv APP_DB_PASSWORD "$(python3 -c 'import secrets;print(secrets.token_hex(16))')"
  setenv ECOSYSTEM_PUBLIC_BASE_URL "$BASE"
  setenv SEED_INITIAL_ADMIN false
  chmod 600 "$ENVF"; echo "wrote $ENVF for m52_perf (secrets not shown)"
}

up() {
  preflight
  setenv WEB_CONCURRENCY "$WEB_CONCURRENCY"      # read by the backend command (gunicorn --workers) from the env file
  $DC up -d --build db redis migrate backend worker
  for i in $(seq 1 60); do curl -fsS -o /dev/null "$BASE/health" && break; sleep 5; done
  curl -fsS "$BASE/health" >/dev/null || die "backend not healthy at $BASE"
  echo "staging up: WEB_CONCURRENCY=$WEB_CONCURRENCY, separate worker container"
}

seed() {
  preflight
  local n; n=$($DC exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select count(*) from customers where code like '"'"'PERF-C%'"'"'"')
  if [ "$n" = "0" ]; then   # 25k customers, 250k orders/invoices, 500k movements, ... (several minutes)
    $DC exec -T backend sh -c "python perf/seed_synthetic.py --dsn \"$OWNER_DSN\" --manifest /tmp/perf_seed_manifest.json"
    $DC cp backend:/tmp/perf_seed_manifest.json "$STATE/seed_manifest.json"
  fi
  [ -f "$STATE/seed_manifest.json" ] || die "database already seeded but $STATE/seed_manifest.json is missing: '$0 down' and start over"
  $DC exec -T backend sh -c "PYTHONPATH=. python perf/seed_field_reps.py --dsn \"$OWNER_DSN\" --field $FIELD_N --factory $FACTORY_N --hq $HQ_N --tokens-out /tmp/perf_tokens.json"
  ( umask 077; $DC cp backend:/tmp/perf_tokens.json "$OUT/tokens.json" ); chmod 600 "$OUT/tokens.json"
  $DC exec -T backend rm -f /tmp/perf_tokens.json
  echo "settling ${SETTLE_S}s (worker loops start, caches warm)"; sleep "$SETTLE_S"
}

run() {
  preflight
  [ -f "$OUT/tokens.json" ] || die "no tokens in $OUT: run seed (same OUT) first"
  python3 backend/perf/profile_driver.py --base "$BASE" --tokens "$OUT/tokens.json" --steps "$STEPS" --mix "$MIX" \
    --step-duration "$STEP_S" --warmup "$WARMUP_S" --think "$THINK" \
    --containers "$PROJECT-backend-1,$PROJECT-worker-1,$PROJECT-db-1" --out "$OUT/profile.json"
  rm -f "$OUT/tokens.json"
}

report() {
  preflight
  python3 backend/perf/report.py "$OUT/profile.json" > "$OUT/profile.md"
  local fo; fo=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('field_orders_ok',0))" "$OUT/profile.json")
  $DC cp "$STATE/seed_manifest.json" backend:/tmp/perf_seed_manifest.json
  $DC exec -T backend sh -c "python perf/integrity_check.py --dsn \"$OWNER_DSN\" --manifest /tmp/perf_seed_manifest.json --field-orders $fo --out /tmp/integrity.json" \
    || echo "INTEGRITY CHECK FAILED (see $OUT/integrity.json)"
  $DC cp backend:/tmp/integrity.json "$OUT/integrity.json" || true
  grep -E "max users within budget" "$OUT/profile.md" || true
  echo "results: $OUT/profile.md  $OUT/profile.json  $OUT/integrity.json"
}

down() {
  rm -f "$OUT/tokens.json"
  if [ "${KEEP:-0}" = "1" ]; then echo "KEEP=1: staging stack and m52_perf volume kept"; return; fi
  $DC down -v   # removes the perf stack and ITS volumes (project $PROJECT only)
  rm -f "$STATE/seed_manifest.json"
}

case "${1:-all}" in
  init) init;; up) up;; seed) seed;; run) run;; report) report;; down) down;;
  all) init; up; seed; run; report; down;;
  *) die "usage: $0 [init|up|seed|run|report|down|all]";;
esac
