# Rider performance fraud count by the Nairobi day (re-score 28 finding, 2026-12-22)

Re-score 28 noted that `compute_rider_performance` (`backend/app/services/moto_sales_service.py`) counted fraud alerts by the UTC
date of `created_at`, while its sales already use the Nairobi route day since 60639749. An alert raised between 00:00 and 03:00
Nairobi was counted on the previous day. The window is now the Nairobi day, UTC-aware because `created_at` is timestamptz.

New test `backend/tests/test_m59_rider_fraud_day_db.py`: four alerts around the 21st/22nd/23rd; the 22nd must count 2, the 21st 1.

| Run | Code | Result |
|---|---|---|
| `before_fix/` | the old service (HEAD c8830fdb file put back for this run; the new test untracked) | **FAIL** (the test catches the old behaviour) |
| `fixed/` | the fix, on disposable DBs from `m58d_tmpl` | **3/3 PASS**: the new test, `test_m59_van_day_end_db`, `test_m54_connect_van_map_db` |
| no-DB suite | the fix | 2835 passed, 0 failed (1361 skipped are the DB-gated files) |

Both runs show the tree as dirty because they ran before the commit; the commit that adds this folder holds exactly that code.
