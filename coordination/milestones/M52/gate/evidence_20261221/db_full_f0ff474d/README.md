# Full DB suite + no-DB suite at f0ff474d (2026-12-21)

Frozen code: f0ff474d (application code as of e8ae19bf; f0ff474d adds gate evidence only). `tree_dirty=False` at the start of both DB runs.

| Run | Result | Files |
|---|---|---|
| DB suite, every file, one disposable DB per file from `m74_tmpl` on `m49-gate-pg` (127.0.0.1:25432), disposable Redis | 416 files: **411 PASS**, 4 SERVICE_REQUIRED, 1 SKIP (the 5 files that need a local service sink) | `full/` |
| The same 5 files with the local sinks up: Mosquitto 2 (41883), Mailpit (41025), ClamAV clamd (43310), load optimizer image `r23-load-optimizer:gate` (48090, `ECO_DB=1`) | **5 / 5 PASS** | `services/` |
| No-DB suite (`backend/tests`, no DB set) | **2830 passed, 0 failed, exit 0**; 1355 skipped are the DB/service-gated tests, all run in the DB suite above | `nodb_suite.log` |

Together: all 416 DB files PASS. The one test still skipped inside a PASS file in `full/` (`test_m51_s01_t010_storage.py` "4 passed, 1 skipped", its S3 case needs `M51_S3_TEST_ENDPOINT`) ran afterwards in `s3_storage/` (at 804db0c9, same application code) against a local moto S3 server with IAM auth on (127.0.0.1:9011, a new IAM user; a bad key is refused): **5 passed, 0 skipped**. moto was reinstalled from PyPI with owner approval (2026-12-21) after Windows Temp cleanup pruned its venv. Nothing is left SKIP or SERVICE_REQUIRED. Runner: `coordination/milestones/M48/gate/run_all_db_tests.py`
in a clean `env -i` environment; synthetic POVU data only; never the dev DB/Redis or `fmcg-erp-system-*` containers. The service
containers and the disposable Redis were removed afterwards (`docker rm -f -v`).
