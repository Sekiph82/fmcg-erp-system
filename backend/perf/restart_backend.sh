#!/bin/bash
# restart the disposable-DB backend on 127.0.0.1:8252 (run from backend/); env from $M52_ENV (see docs/PERFORMANCE_BUDGETS.md)
powershell -c "Get-NetTCPConnection -LocalPort 8252 -State Listen -ErrorAction SilentlyContinue | % { Stop-Process -Id \$_.OwningProcess -Force }"
sleep 2
source "${M52_ENV:-/tmp/m52env.sh}"
(python -m uvicorn app.main:app --port 8252 --host 127.0.0.1 --log-level warning > "${TEMP:-/tmp}/m52_uv.log" 2>&1 &)
for i in $(seq 1 40); do sleep 3; curl -s -o /dev/null localhost:8252/health && break; done
curl -s localhost:8252/health; echo
