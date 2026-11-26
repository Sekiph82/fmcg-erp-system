#!/bin/bash
# restart the disposable-DB backend with N uvicorn workers: perf/restart_workers.sh N   (env from $M52_ENV, default /tmp/m52env.sh)
powershell -c "Get-NetTCPConnection -LocalPort 8252 -State Listen -ErrorAction SilentlyContinue | % { taskkill /F /T /PID \$_.OwningProcess | Out-Null }"
sleep 3
source "${M52_ENV:-/tmp/m52env.sh}"
(python -m uvicorn app.main:app --port 8252 --host 127.0.0.1 --workers "${1:-1}" --log-level warning > "${TEMP:-/tmp}/m52_uv.log" 2>&1 &)
for i in $(seq 1 60); do sleep 3; curl -s -o /dev/null localhost:8252/health && break; done
curl -s localhost:8252/health; echo
