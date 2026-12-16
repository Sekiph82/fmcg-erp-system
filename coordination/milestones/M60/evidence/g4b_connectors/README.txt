M60 G4b connectors evidence (2026-12-16).
- db_gated_run.log: DB-gated run (template m66_tmpl) of m60_g4*, m60_edge, m60_integration*, data sync, accountant, m17_s02: 14 PASS + 1 SERVICE_REQUIRED (MQTT).
- db_gated_mqtt_run.log: the MQTT file re-run against the local Mosquitto gate broker: PASS.
- service_and_simulator_tests.log: SFTP_TEST_DOCKER=1 real atmoz/sftp container tests + OPC-UA/Modbus/serial simulator tests + related: 53 passed.
- nodb_full_suite_tail.txt: full no-DB suite: 2713 passed, 1244 skipped (DB/service-gated).
Note: the worktree branch predates alembic 20270116_0210..0215 (already in template m66_tmpl); those six files from main were copied in untracked for the two alembic-based DB tests and removed afterwards.
