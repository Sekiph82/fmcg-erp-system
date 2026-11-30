# M57.S01 T005–T013 and S02 test evidence (2026-11-30)

Environment: worktree of origin/main at d488f32 plus the changes listed in the commits; disposable `postgres:16-alpine` (container `eco-pg`, 127.0.0.1:35432, template migrated to `20261204_0095`), one fresh database per test file; Python 3.12.10; Node 24.19. No provider was called (simulators, monkeypatched transports).

Run 1 (`T005_T013_db_tests_run1.txt`), 18 files: all green except
- `test_m57_mpesa_callback_checks::test_sales_and_van_paths`: found a pre-existing defect: the van (moto) M-Pesa service wrote timezone-aware datetimes into naive columns, so STK push and callback failed in PostgreSQL. Fixed in `moto_sales_service.py` (also the fraud review time).
- `test_m57_allocation_journal`: found a pre-existing defect: preview and post of an allocation run answered 500 (response read the lines lazily after commit). Fixed by returning the eagerly loaded run.
- `test_m52_s01_t013_integrated_regression::test_lead_to_cash...`: its M-Pesa callback fixture sent `Amount 1` for a larger push; with the new amount check that callback is correctly not settled. The fixture now sends the pushed amount (`int(Decimal(due))`).

Rerun after the fixes (`T006_T007_db_tests_rerun.txt` and console): integrated regression 4 passed, `test_m57_mpesa_callback_checks` 4 passed, `test_m57_allocation_journal` 1 passed (now also checks preview).

Not runnable here: `test_m48_s01_t010_card_payments.py` asserts it runs on the M49 gate database port 25432, which belongs to the M52 executor (off limits). The committed baseline fails the same 9 tests for the same reason, so this is the environment guard, not a regression. Its M-Pesa fixture was updated to send the pushed amount (2500); that file must be rerun at the next gate on port 25432.

Green in run 1: audit seal (2), artwork RBAC (2), m45 payment links (1), m47 integrated flow (5), m52 follow-ups (11), m52 M-Pesa SO (7), m52 M-Pesa reversal (3), m39 payroll GL (10), m38 ESS (1), m39 screen endpoints (2), m40 review fixes (1), m52 authz (8), m03 master stewardship (23), m02 refresh tokens (15), m45 impersonation (2).

Worker (T013): `app.worker.start_jobs()` against a disposable DB for 40 s: 10 loops alive, `mqtt-bridge` returned (no broker configured), cbk-rates refused by `PROVIDER_EGRESS=off` (fail closed), 5 DB sessions, all tasks stopped cleanly. `docker compose -f docker-compose.prod.yml config` validates with the new `worker` service.

Contract (S02): `test_m57_contract_v1.py` 22 passed; `python contracts/release.py --check` = `9ad4385e56a0bfb5c493df0d4faa6b1be1aa299f1abe89e66662ebd54942dad6`.

Final state checks: backend no-DB suite 2336 passed, 966 skipped, 0 failed (252 s). Frontend: tsc 0 errors, eslint (changed dirs) 0, i18n unit 5/5, next build exit 0 (build dir deleted).
