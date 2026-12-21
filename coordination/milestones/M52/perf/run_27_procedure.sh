#!/bin/bash
# Procedure for M52 perf runs 27/28 (2026-12-21, re-score 27 point 1): repeat of run 26 with the network stall probes beside the load
# (backend/perf/net_stall_probe.py over TCP through the Docker port forward, backend/perf/net_stall_inside.sh over the unix socket inside the
# Postgres container). Usage: RUN=27 bash run_27_procedure.sh (RUN=28 for the second run). Secrets are generated at run time and never written to the repo.
# RUN_BACKGROUND_JOBS_IN_WEB=false + separate `python -m app.worker`, restricted app role, heavy endpoints included,
# 45 s/phase, worker settled 5 min first). Run from anywhere; ~15 min total. Needs a clean backend/app tree (load_driver stamps tree_dirty).
# Run it with run_in_background (the 300 s sleep). Nothing else heavy should be running on the host (stop walk/persona stacks; RAM was 96-98% in runs 21-22).
set -euo pipefail
SP=$HOME/AppData/Local/Temp/claude/f1dd17e88af255b2/01ec6d4a-cc22-4238-9fe1-48b09d22e914/scratchpad
REPO=$HOME/Desktop/fmcg-erp-system
PERF=$REPO/coordination/milestones/M52/perf
VENV_PY=$SP/gatevenv/Scripts/python     # backend deps (uvicorn, alembic, app.*)
SYS_PY=python                           # SYSTEM python: has psutil + httpx; load_driver.py/report.py/integrity_check.py(asyncpg) use this
RUN=${RUN:-27}
OUT_JSON=$PERF/run_${RUN}_head_shipped_web_plus_worker.json
OUT_MD=${OUT_JSON%.json}.md
M52ENV=$SP/m52perfenv.sh                # env file (secrets inside, never print)
DB=m52_perf; PG_HOST=127.0.0.1; PG_PORT=25432

cd "$REPO/backend"
[ -z "$(git status --porcelain -- app)" ] || { echo "backend/app dirty: commit/stash first"; exit 1; }
docker exec m49-gate-pg psql -U postgres -d $DB -Atc "select 1" >/dev/null     # perf DB present?
docker ps --format "{{.Names}}" | grep -qx m52walk-redis || docker run -d --name m52walk-redis -p 127.0.0.1:46380:6379 redis:7-alpine >/dev/null   # disposable Redis (the walk gate removes it at teardown)

# 0. stop leftovers from a previous run (web = whatever listens on 8252; worker = python -m app.worker, matched via psutil, NOT powershell -like)
$SYS_PY - <<'PY'
import psutil
for p in psutil.process_iter(["cmdline"]):
    c = p.info["cmdline"] or []
    if c[-2:] == ["-m", "app.worker"]:
        p.kill(); print("killed old worker", p.pid)
PY

# 1. migrate the disposable DB to backend head as the OWNER (postgres), then (re)create the restricted app role + fresh env file.
#    DB was at 20270101_0144, head is 20270102_0145 at time of writing. Env file from runs 18-22 no longer exists -> rebuild it.
PW=$($VENV_PY -c "import secrets;print(secrets.token_hex(16))")
MIGRATION_DATABASE_URL=postgresql+asyncpg://postgres@$PG_HOST:$PG_PORT/$DB DATABASE_URL=postgresql+asyncpg://postgres@$PG_HOST:$PG_PORT/$DB \
  $VENV_PY -m alembic upgrade head
MIGRATION_DATABASE_URL=postgresql+asyncpg://postgres@$PG_HOST:$PG_PORT/$DB APP_DB_USER=m52perf_app APP_DB_PASSWORD=$PW \
  $VENV_PY scripts/ensure_app_role.py          # ALTERs password + re-GRANTs on tables added by new migrations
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

# 2. web tier: 2 uvicorn workers on 127.0.0.1:8252 (script kills the old listener, sources $M52_ENV, waits for /health)
M52_ENV=$M52ENV bash perf/restart_workers.sh 2

# 3. background worker (separate process)
( set -a; source $M52ENV; set +a; nohup $VENV_PY -m app.worker > $SP/m52worker.log 2>&1 & )
WORKER_START=$(date +%s)

# 4. admin token (cookie erp_access_token); mint_token refuses non m52_* DBs. Needs the env (app role).
( set -a; source $M52ENV; set +a; PYTHONPATH=. $VENV_PY perf/mint_token.py m52admin > $SP/m52tok )

# 5. let the worker settle 5 min (runs 20-22 did this; run 19 started ~1 min after and had a p99 miss)
sleep 300

# 5b. watcher: statements of m52_perf running > 1.5 s, with wait events and blocking pids, every 0.5 s while the driver runs (read-only)
bash "$PERF/pg_slow_watch.sh" "$PERF/run_${RUN}_pg_slow_statements.txt" 600 &
WATCH=$!
# 5c. stall probes (read-only SELECT 1 / PING every 100 ms): host TCP path and in-container unix socket, for the length of the driver
$VENV_PY perf/net_stall_probe.py --dsn postgresql://postgres@$PG_HOST:$PG_PORT/$DB --redis redis://127.0.0.1:46380/13 --seconds 600 \
  --out "$PERF/run_${RUN}_net_probe_tcp.jsonl" > "$PERF/run_${RUN}_net_probe_tcp_summary.txt" 2>&1 &
PROBE=$!
bash perf/net_stall_inside.sh m49-gate-pg $DB 600 > "$PERF/run_${RUN}_net_probe_inside.txt" 2>&1 &
INSIDE=$!

# 6. load: 4 phases nominal(25) / peak(100) / stress(250) / recovery(25), 45 s each, 8 s warm-up (default), heavy included
M52_TOKEN=$(cat $SP/m52tok) $SYS_PY perf/load_driver.py --base http://127.0.0.1:8252 --user m52admin \
  --phases nominal,peak,stress,recovery --duration 45 --include-heavy --out "$OUT_JSON"
#   (stress phase is followed by a backlog-drain probe, up to 300 s; total driver time ~ 4*(45+8) s + drain)

kill $WATCH 2>/dev/null || true
wait $PROBE $INSIDE 2>/dev/null || true   # both stop on their own after 600 s

# 7. report (markdown tables with budget verdicts)
$SYS_PY perf/report.py "$OUT_JSON" > "$OUT_MD"

# 8. integrity: counts/sums equal the seed manifest; driver writes = sum(writes_ok + writes_ok_warmup) over phases. Checked as DB OWNER (postgres):
#    the app role sees no rows without a tenant context.
WRITES=$($SYS_PY -c "import json,sys;d=json.load(open(sys.argv[1]));print(sum(p['writes_ok']+p.get('writes_ok_warmup',0) for p in d['phases']))" "$OUT_JSON")
$SYS_PY perf/integrity_check.py --dsn postgresql://postgres@$PG_HOST:$PG_PORT/$DB \
  --manifest "$PERF/seed_manifest.json" --writes "$WRITES" --out "$PERF/integrity_after_run_${RUN}.json"

# 9. read verdicts
grep -E "^\| (nominal|peak|stress|recovery) " "$OUT_MD" || true
$SYS_PY - "$OUT_JSON" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); print("code_sha",d.get("code_sha"),"tree_dirty",d.get("tree_dirty"),"ram_used_pct_at_start",d["host"].get("ram_used_pct_at_start"),"drain_s",d.get("backlog_drain_seconds_after_stress"))
for p in d["phases"]:
    v=[c for c,x in p["classes"].items() if x["verdict"] is not None]; ok=[c for c in v if p["classes"][c]["verdict"]["pass"]]
    print(p["phase"],p["users"],"users: errors",p["errors"],"of",p["requests"],"; classes in budget",len(ok),"of",len(v),"; fail:",[c for c in v if c not in ok])
PY

# 10. cleanup (disk hygiene): stop web (8252) + worker; delete token/env file; drop DB only if the owner is finished with it.
#   powershell -c "Get-NetTCPConnection -LocalPort 8252 -State Listen | % { taskkill /F /T /PID \$_.OwningProcess }"
#   python psutil kill of '-m app.worker' (as step 0);  rm -f $SP/m52tok $M52ENV $SP/m52worker.log
#   docker exec m49-gate-pg psql -U postgres -c "drop database m52_perf"   # NOT done by runs 18-22: DB was kept for repeats
