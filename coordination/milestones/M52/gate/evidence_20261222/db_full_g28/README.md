# Full DB suite + no-DB suite for gate 28 (2026-12-21..22)

One disposable DB per file from `m58d_tmpl` (alembic head 20270201_0390) on `m49-gate-pg` (127.0.0.1:25432), disposable Redis
(46380), and every local service sink up from the start: Mosquitto 2 (41883), Mailpit (41025), ClamAV clamd (43310), load optimizer
`r23-load-optimizer:gate` (48090, `ECO_DB=1`), moto S3 with IAM auth (127.0.0.1:9011, throwaway IAM user, keys never written to the
repo). Synthetic POVU data only; never the dev DB/Redis or `fmcg-erp-system-*` containers. Sinks removed afterwards.

| Run | Code | Result | Files |
|---|---|---|---|
| Full DB suite, every file | dfd2ceb6, tree clean | 417 files: **415 PASS, 2 FAIL** | `full/` |
| Covering files after the fix | 60639749, tree clean | **7 / 7 PASS** | `after_fix/` |
| No-DB suite (`backend/tests`) | 60639749 + the same diff | **2835 passed, 0 failed**; 1360 skipped are the DB/service-gated tests | `nodb_suite_tail.log` |
| Frontend `tsc --noEmit`, `eslint .` | dfd2ceb6 (no frontend change since) | tsc 0 errors; eslint 0 errors, 71 warnings | `frontend_*.log` |

The two failures:

- `test_m17_s02_t005_mqtt_db.py`: the broker never started. Git Bash rewrote the container's `-c /mosquitto-no-auth.conf` argument to
  a Windows path and Mosquitto exited. Restarted with `MSYS_NO_PATHCONV=1`; the file passes (`after_fix/`). Test setup, no code change.
- `test_m59_van_day_end_db.py` (**product bug**): sale times are stored as naive UTC, but the van day end, the van transaction list
  and the rider performance filtered on `date(txn_datetime) = route date`. The file ran at about 01:15 Nairobi time, when a sale
  falls on the UTC day before, so the reconciliation found no sales (cash due 0 instead of 380). Fixed in 60639749: `route_day()`
  selects the Nairobi calendar day as a naive UTC window; the test uses the Nairobi date; `test_m59_route_day.py` pins the window.
  The covering files (van/moto sales, M-Pesa, authz, CONNECT van map, order stock integrity) were run again at 60639749, still
  inside the 00:00-03:00 Nairobi window where the old code failed: 7 / 7 PASS.

Rolling windows (`>= cutoff` in van analytics and fraud checks) still compare UTC dates; they can be up to 3 hours off at the edge of
the window and were left as they are.
