#!/usr/bin/env bash
# Rebuild the disposable M52 gate environment: work-dir venv from requirements, postgres container, head template m52_tmpl.
set -eu
export MSYS_NO_PATHCONV=1
SP=${GATE_WORK_DIR:-$HOME/.m52_gate}
ROOT=$(cd "$(dirname "$0")/../../../../.." && (pwd -W 2>/dev/null || pwd))
mkdir -p "$SP"
if [ ! -x "$SP/gatevenv/Scripts/python" ]; then
  python -m venv "$SP/gatevenv"
  "$SP/gatevenv/Scripts/python" -m pip install -q --upgrade pip
  "$SP/gatevenv/Scripts/python" -m pip install -q -r "$ROOT/backend/requirements.txt" pytest pytest-asyncio pytest-timeout
fi
export PATH="$SP/gatevenv/Scripts:$PATH"
docker rm -f -v m49-gate-pg >/dev/null 2>&1 || true
docker run -d --name m49-gate-pg -e POSTGRES_HOST_AUTH_METHOD=trust -p 127.0.0.1:25432:5432 postgres:16-alpine >/dev/null
until docker exec m49-gate-pg pg_isready -U postgres >/dev/null 2>&1; do sleep 2; done
sleep 2
bash "$ROOT/coordination/milestones/M48/gate/make_template.sh" m52_tmpl
bash "$ROOT/coordination/milestones/M48/gate/make_template.sh" m51_tmpl 20261201_0081   # populated round-trip source (M51 head + seed)
echo "env ready"
