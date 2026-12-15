# Full DB suite at one SHA, 2026-12-14/15

SHA `8aa9775fb29b44a4ed1f0f2e741fcfedfc5d1a6e` for every part. Each log's first lines and every report's `code_state_start` /
`code_state_end` show `tree_dirty false` (backend/app and frontend/src clean). No HEAD move during the run.

Result: **376 / 376 files PASS, 0 FAIL, 0 ERROR, 0 SKIP** (`merged_376.json`; no report has a skip reason).

## How it ran

Runner `coordination/milestones/M48/gate/run_all_db_tests.py --template m63_tmpl` (template at alembic head 20270105_0148), one
disposable database per file on the test container `m49-gate-pg` (port 25432). Clean environment (`env -i`, as in
`../../evidence_20261212/db_full_suite/README.md`). Never the dev DB/Redis or `fmcg-erp-system-*` containers. Local services, all
synthetic: Mosquitto 2 (127.0.0.1:41883), Mailpit (41025), the load optimizer image built from `services/load-optimizer` with build
parallelism 2 (48090), moto_server with IAM auth on (SigV4 enforced, 9011), test Redis `m52walk-redis`; ClamAV (43310) alone.

## Four parts, same SHA

1. `logs/part1_full_run_docker_stopped.log`: the 375 files without ClamAV. 358 PASS. File 27 (MQTT) FAILED: the Mosquitto container
   had not started (Git Bash turned its config path into a Windows path; `docker run --rm` removed the failed container). Docker
   Desktop then stopped during file 360-361 (M-Pesa ledger FAIL, packaging QC ERROR: "failed to connect to the docker API"); the
   remaining files did not run and the runner wrote no report.
2. `logs/part2_remaining_17.log`, `db_results/db_results_20261215_085621.*`: after Docker was started again, the 17 files that had not
   passed: 16 PASS, MQTT FAIL again (`connected: False`; broker still not running, same cause).
3. `logs/part3_mqtt_broker_fixed.log`, `db_results/db_results_20261215_085713.*`: broker started with `MSYS_NO_PATHCONV=1`
   ("mosquitto version 2.1.4 running"), MQTT file 1 / 1 PASS.
4. `logs/part4_clamav_alone.log`, `db_results/db_results_20261215_085825.*`: ClamAV started alone (memory), `test_m38_clamav_scan_db`
   PASS.

`merged_376.json` takes the 358 PASS of part 1 and the results of parts 2-4 per file. The MQTT and Docker failures were
environment only; no code or test was changed between parts.
