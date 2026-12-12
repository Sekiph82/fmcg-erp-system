# R23-19 Full DB suite at one frozen SHA

SHA `5a9fc2d980834563a994c1b1006df2142b0d8ffa` (HEAD was this commit for the whole run; `git reflog` shows no HEAD move after 2026-12-11 21:19:50 +0300). Code tree (`backend/`, `frontend/src/`) clean; the only untracked path under backend is `backend/data/` (local runtime data, not imported by tests).

Result: **365 / 365 files PASS, 0 FAIL, 0 ERROR, 0 SKIP, 0 SERVICE_REQUIRED** (`merged_365.json`). No log line contains `skipped`.

## How it ran

Runner: `coordination/milestones/M48/gate/run_all_db_tests.py --template m62_tmpl`, one disposable database per file on the test container `m49-gate-pg` (port 25432, template at alembic head 20270102_0145). Never the dev DB/Redis or `fmcg-erp-system-*` containers.

Clean environment: `env -i` with PATH, Windows system variables, REDIS_URL (test Redis `m52walk-redis`) and the service variables below only. An earlier attempt that sourced the whole backend env file leaked settings into the tests (add-in origin 403, storage IndexError) and is not counted.

Real local services, all synthetic:

| Variable | Service |
|---|---|
| MQTT_TEST_BROKER_URL | eclipse-mosquitto:2 container, 127.0.0.1:41883 |
| CLAMAV_TEST_HOST | clamav/clamav:stable container, 127.0.0.1:43310 |
| SMTP_TEST_SERVER | Mailpit container, 127.0.0.1:41025 |
| LOAD_OPTIMIZER_TEST_URL | services/load-optimizer image built locally, 127.0.0.1:48090 |
| M51_S3_TEST_* | moto_server with IAM auth on (SigV4 enforced), 127.0.0.1:9011, own IAM user |

## Three parts, same SHA

1. `logs/part1_full_run_docker_crash.log`, `db_results/db_results_20261212_033412.*`: all 365 files. Around file 143-148 Docker Desktop crashed (memory; ClamAV was running beside the suite), so ClamAV and supplier portal failed and the remaining 218 files could not create their database (`failed to connect to the docker API`). 145 files had passed before the crash. The report's SHA field is empty: the runner reads `git rev-parse HEAD` at the end, while Docker/WSL was crashing; HEAD was 5a9fc2d9 (reflog above).
2. `logs/part2_remaining_219.log`, `db_results/db_results_20261212_115226.*`: after Docker came back, every file that did not pass in part 1 except ClamAV: 219 / 219 PASS, SHA recorded 5a9fc2d9.
3. `logs/part3_clamav_alone.log`, `db_results/db_results_20261212_115346.*`: ClamAV container started alone (to keep memory down), `test_m38_clamav_scan_db` 2 passed, SHA 5a9fc2d9.

`merged_365.json` takes the 145 PASS of part 1 and the results of parts 2 and 3 per file: 365 files, all PASS.

## Fixes found on the way (committed before the freeze)

- `test_m48_s01_t024_field_persona.py`: the van sale now loads the van first; the R24-OS van stock guard correctly refuses a sale from an empty van (5a9fc2d9).
- Load optimizer image built with build parallelism 2 (the full-parallel build ran Docker out of memory); the repo Dockerfile is unchanged.
