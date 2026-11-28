#!/usr/bin/env bash
# M52 consolidated gate: services, template at head, migration round trips, no-DB suite, full DB-gated suite, frontend.
set -u
# Gate work dir (not in the repo): a venv built with `pip install -r backend/requirements.txt pytest pytest-asyncio pytest-timeout`
# at $GATE_WORK_DIR/gatevenv, plus run logs. Default: ~/.m52_gate
export MSYS_NO_PATHCONV=1
SP=${GATE_WORK_DIR:-$HOME/.m52_gate}
VENV="$SP/gatevenv/Scripts"
export PATH="$SP/gatevenv/Scripts:$PATH"
ROOT=/c/Users/sekip/Desktop/fmcg-erp-system
EV=$ROOT/coordination/milestones/M52/gate
mkdir -p "$EV"
cd "$ROOT"
SHA=$(git rev-parse --short HEAD)
echo "candidate $SHA $(date -Iseconds)"

# 1. services
docker rm -f -v m52-mailpit m52-mqtt m52-clamav m52-redis >/dev/null 2>&1
docker run -d --name m52-mailpit -p 51025:1025 -p 58025:8025 axllent/mailpit:latest >/dev/null
docker run -d --name m52-mqtt -p 41883:1883 eclipse-mosquitto:2 mosquitto -c /mosquitto-no-auth.conf >/dev/null
docker run -d --name m52-clamav -p 43310:3310 clamav/clamav:stable >/dev/null
docker run -d --name m52-redis -p 46379:6379 redis:7-alpine >/dev/null
export SMTP_TEST_SERVER=127.0.0.1:51025 MAILPIT_TEST_API=http://127.0.0.1:58025 MQTT_TEST_BROKER_URL=mqtt://127.0.0.1:41883 \
       CLAMAV_TEST_HOST=127.0.0.1:43310 REDIS_URL=redis://127.0.0.1:46379/0 M52_REDIS_URL=redis://127.0.0.1:46379/0 GATE_PG=m49-gate-pg

# 2. template at head (empty -> head) + migration evidence
{
  echo "# M52 gate migrations, candidate $SHA, $(date -Iseconds)"
  echo "## empty -> head (template m52_tmpl)"
  bash coordination/milestones/M48/gate/make_template.sh m52_tmpl
  echo "tables: $(docker exec m49-gate-pg psql -U postgres -d m52_tmpl -tAc "select count(*) from information_schema.tables where table_schema='public'")"
  echo "rls tables: $(docker exec m49-gate-pg psql -U postgres -d m52_tmpl -tAc "select count(*) from pg_class where relrowsecurity and relforcerowsecurity")"
  echo "## populated round trip: m51_tmpl (0081, seeded) -> head -> 0087 -> head"
  docker exec m49-gate-pg psql -U postgres -qc "DROP DATABASE IF EXISTS m52_mig WITH (FORCE)" -c "CREATE DATABASE m52_mig TEMPLATE m51_tmpl"
  CNT="select (select count(*) from customers)||'/'||(select count(*) from products)||'/'||(select count(*) from users)"
  echo "before (customers/products/users): $(docker exec m49-gate-pg psql -U postgres -d m52_mig -tAc "$CNT")"
  cd backend
  for step in "upgrade head" "downgrade 20261202_0087" "upgrade head" "downgrade 20261202_0087" "upgrade head"; do
    DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:25432/m52_mig" python -m alembic $step 2>&1 | tail -1
    echo "$step -> $(docker exec m49-gate-pg psql -U postgres -d m52_mig -tAc 'select version_num from alembic_version') counts $(docker exec m49-gate-pg psql -U postgres -d m52_mig -tAc "$CNT")"
  done
  echo "null company_id rows in customers: $(docker exec m49-gate-pg psql -U postgres -d m52_mig -tAc 'select count(*) from customers where company_id is null')"
  cd "$ROOT"
  docker exec m49-gate-pg psql -U postgres -qc "DROP DATABASE m52_mig WITH (FORCE)"
} > "$EV/01_migrations.txt" 2>&1

# 3. no-DB suite
( cd backend && echo "# candidate $SHA" && python -m pytest -q -p no:cacheprovider --timeout=300 tests 2>&1 | tail -15 ) > "$EV/02_backend_suite_nodb.txt" 2>&1

# 4. full DB-gated suite
( echo "# candidate $SHA"; python coordination/milestones/M48/gate/run_all_db_tests.py --template m52_tmpl --timeout 1800 2>&1 ) > "$EV/02_db_tests_full.txt" 2>&1
echo "gate script done $(date -Iseconds)"
