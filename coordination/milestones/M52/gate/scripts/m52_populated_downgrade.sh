#!/usr/bin/env bash
# M52 review finding SE-4: populated round trip head -> 20261201_0081 (previous head) -> head, twice, with row counts.
# Same environment as m52_gate.sh: disposable PG container on 25432; m51_tmpl is the seeded database at 0081, upgraded to head first.
# Output: coordination/milestones/M52/gate/01b_populated_downgrade.txt
set -u
export MSYS_NO_PATHCONV=1
SP=${GATE_WORK_DIR:-$HOME/.m52_gate}
export PATH="$SP/gatevenv/Scripts:$PATH"
ROOT=/c/Users/sekip/Desktop/fmcg-erp-system
EV=$ROOT/coordination/milestones/M52/gate
PG=${GATE_PG:-m49-gate-pg}
PREV=20261201_0081
cd "$ROOT"
{
  echo "# M52 populated round trip head -> $PREV -> head, candidate $(git rev-parse --short HEAD), $(date -Iseconds)"
  docker exec $PG psql -U postgres -qc "DROP DATABASE IF EXISTS m52_rt WITH (FORCE)" -c "CREATE DATABASE m52_rt TEMPLATE m51_tmpl"
  CNT="select (select count(*) from customers)||'/'||(select count(*) from products)||'/'||(select count(*) from users)"
  ARCH="select count(*) from pg_tables where schemaname='public' and tablename like '%_archived_%'"
  V="select version_num from alembic_version"
  q() { docker exec $PG psql -U postgres -d m52_rt -tAc "$1"; }
  echo "before: version $(q "$V") counts $(q "$CNT") archives $(q "$ARCH")"
  cd backend
  DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:25432/m52_rt" python -m alembic upgrade head 2>&1 | tail -1
  echo "start at head: version $(q "$V") counts $(q "$CNT") archives $(q "$ARCH")"
  for i in 1 2; do
    for step in "downgrade $PREV" "upgrade head"; do
      DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:25432/m52_rt" python -m alembic $step 2>&1 | tail -1
      echo "round $i: head -> $PREV -> head, step '$step': version $(q "$V") counts $(q "$CNT") archives $(q "$ARCH")"
    done
  done
  echo "null company_id rows in customers: $(q 'select count(*) from customers where company_id is null')"
  echo "mpesa_reversals live: $(q "select to_regclass('public.mpesa_reversals') is not null")"
  cd "$ROOT"
  docker exec $PG psql -U postgres -qc "DROP DATABASE m52_rt WITH (FORCE)"
} > "$EV/01b_populated_downgrade.txt" 2>&1
echo "done: $EV/01b_populated_downgrade.txt"
