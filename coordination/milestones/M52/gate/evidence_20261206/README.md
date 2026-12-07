# M52 test evidence, 2026-12-06

Raw outputs of the checks behind the 2026-12-06 TASKS.md entries (perf runs 17-18 and persona run 30 root-cause fixes).
Re-run on HEAD c282d3dc and saved here so reviewers score from files, not from the ledger text.

| file | what | result |
|---|---|---|
| db_perf_batching/db_results_*.md | DB tests touching customer_intel_service and crm_contact_service (perf batching, commit 0b867f2e) | 13 of 13 files PASS |
| db_run30_fixes/db_results_*.md | DB tests touching 2FA verify, supplier PO acknowledge, persona seed (commit 09b1e2e6) | 10 PASS, 1 SERVICE_REQUIRED (ClamAV scan test needs the ClamAV service) |
| nodb_suite.txt | backend no-DB suite | 2484 passed, 1091 skipped |
| frontend_checks.txt | tsc, eslint on the changed files, driver syntax | all exit 0 |

Persona runs (logs in `../rerun_blocked/`):

| log | what | result |
|---|---|---|
| run_30_full_forced.log | forced full run at 0b867f2e, 69,396 cells | PASS 66,672, FAIL 523, BLOCKED 2,070, ACTION_VISIBLE_ONLY 131 (root causes in TASKS.md) |
| run_31_smoke.log | 11 affected personas at 09b1e2e6, en/sw/tr x desktop/mobile | PASS 9,204, FAIL 6 (3 host network blips, 3 POD signature pad off-screen: driver fixed in c282d3dc), BLOCKED 26 (owner, seed lacks the record) |
| run_32_pod_check.log | drivers P04/P05 at c282d3dc | PASS 1,386, FAIL 0 |
| run_32_full_forced.log | forced full run at c282d3dc, 69,396 cells | PASS 69,084, FAIL 30, BLOCKED 119, ACTION_VISIBLE_ONLY 163 |
| run_32_retry.log | retry of every non-PASS cell | 149 retried: PASS 31, BLOCKED 114, FAIL 4 (2 owner network blips, 2 quality_manager sw sign-out: driver matcher hit "kutoka") |
| run_33_logout_check.log | quality_manager + portal P18 sign-out after the anchored matcher fix | PASS 12, FAIL 0 |
| run_33_logout_all.log | every logout / portal sign-out cell, all personas | PASS 473, FAIL 1 (portal 401 race) |
| run_33_retry_left.log | retry of the remaining owner and P25 cells | FAIL 0 |
| audit_run_33.log | coverage audit after pruning 240 orphan keys of retired rows | applicable 69,396, without result 0, orphan 0; PASS 69,126, ACTION_VISIBLE_ONLY 163, BLOCKED 107, FAIL 0 |

Per-cell results: `../../personas/results/*.json`; matrix: `../../personas/matrix.json`, `MATRIX.md`.

DB tests: `run_all_db_tests.py --template m58_tmpl` (a disposable database per file on the gate PostgreSQL), never the dev database.
