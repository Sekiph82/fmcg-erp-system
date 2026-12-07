# Full DB-gated suite, 2026-12-07

Run of all 358 DB-gated files through `coordination/milestones/M48/gate/run_all_db_tests.py --template m58_tmpl`, started at HEAD
07e2b0b5 (`HEAD.txt`). The runner imports the working tree, so changes made while it ran were picked up by later files.

Result: 352 PASS, 1 FAIL, 4 SERVICE_REQUIRED, 1 SKIP (`runner_stdout.txt`, `db_results_20261207_132943.*`).

- FAIL `test_m52_rf_se4_populated_downgrade.py`: this test reads the alembic head from the files on disk. While the suite ran, the
  uncommitted live-van-position migration `20261231_0141` was already in `backend/alembic/versions`, so the head on disk (0141)
  was ahead of the template database (0140). Re-run on a template upgraded to the real head (0142, with both new migrations):
  PASS, 1 passed in 153 s (`../live_delivery/db/db_results_20261207_132258.md`). Not a product defect.
- SERVICE_REQUIRED (not run, need a local service): MQTT broker (`test_m17_s02_t005_mqtt_db.py`), SMTP sink
  (`test_m36_outbound_consent_db.py`, `test_m36_s02_t005_campaigns_db.py`), ClamAV (`test_m38_clamav_scan_db.py`).
- SKIP `test_m57_load_optimizer.py`: skips itself (optional solver).
