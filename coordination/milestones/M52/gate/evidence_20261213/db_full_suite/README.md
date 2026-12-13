# R23-19 full DB suite at the frozen SHA (2026-12-13)

Runner: `coordination/milestones/M48/gate/run_all_db_tests.py --template m62_tmpl`, disposable DB per file on m49-gate-pg:25432.
Clean env (`env -i`, only REDIS_URL taken from the backend env; never the dev DB/Redis).

| Service | Value |
|---|---|
| MQTT_TEST_BROKER_URL | eclipse-mosquitto container r23-mqtt, 127.0.0.1:41883 |
| SMTP_TEST_SERVER | mailpit container, 127.0.0.1:41025 |
| LOAD_OPTIMIZER_TEST_URL | services/load-optimizer image, 127.0.0.1:48090 |
| M51_S3_* | moto_server SigV4-enforcing, 127.0.0.1:9011 |
| CLAMAV_TEST_HOST | clamav/clamav:stable, 127.0.0.1:43310 (part 2 only: on 2026-12-12 ClamAV beside the full suite crashed Docker Desktop) |

## Part 1 — 366 of 367 files (all but ClamAV) at `32f751bd`

`logs/part1_366_files.log`, `db_results/db_results_20261213_072355.*`: **365 PASS, 1 FAIL**.

FAIL: `test_m45_s01_t007_service_agent.py::test_grounded_answers_isolation_and_refusals` — the refusal text echoes the asked
invoice number `INV-SO-99A064-2`; its random hex part (`uuid4().hex[:6]`) happened to contain `99`, the other customer's invoice
amount the test checks is not leaked. Test defect (about 1 run in 50 hits it), not an app defect: the reply correctly refused.
Fix `53b212ff` (test only): check `99` outside the echoed number.

## Part 2 — fixed file + ClamAV at `53b212ff`

`logs/part2_fixed_test_and_clamav.log`, `db_results/db_results_20261213_072512.*`: **2 / 2 PASS**
(`test_m38_clamav_scan_db` 2 passed, `test_m45_s01_t007_service_agent` 2 passed).

Application code is identical at `32f751bd` and `53b212ff` (only `backend/tests/test_m45_s01_t007_service_agent.py` differs).

## Result

**367 / 367 files PASS, 0 FAIL / SKIP.**
