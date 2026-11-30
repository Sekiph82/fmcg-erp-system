# Persona matrix: ACTION_VISIBLE_ONLY cells (2026-11-30)

Goal: answer the review finding (G27 item 4) that most ACTION_VISIBLE_ONLY cells were unverified actions.

Classification (read-only, source reading, no runs): `visible_only_plan.json`. 558 cells (M-Pesa repeat refusals excluded) in 40 groups:
177 navigation controls, 39 covered by existing flows, 234 needing 12 new flows, 72 that should stay unclicked, 36 driver defects.

Driver changes (`frontend/e2e/persona-matrix.mjs`):
* A click that navigates is now verified: the target page must render for the persona (not access-denied, not empty, not login) -> PASS, else FAIL.
* The destructive/external skip rule is decided on the English source label, so all locales treat a control alike (the Turkish word "kaydet" made plain "+ Log ..." buttons skip in tr only).
* A click that sends a write directly is reported as such ("the click sends POST ..."), not as "nothing happened".
* `--retry-visible` re-runs ACTION_VISIBLE_ONLY cells.
* Re-navigation compares the full screen path including the tab: a row run on its own no longer inherits another tab of the same page (this left 110 cells BLOCKED after run 1).

Runs (27 personas with visible-only cells, en/sw/tr x desktop/mobile, one worker):
| run | log | result |
|---|---|---|
| before | audit_before.log | PASS 61252, ACTION_VISIBLE_ONLY 587, BLOCKED 3165 |
| 1 (`--retry-visible`) | run_1_retry_visible.log, audit_after.log | PASS 61497, ACTION_VISIBLE_ONLY 232, BLOCKED 3275 (110 new BLOCKED from the tab defect) |
| 2 (`--retry --retry-visible`, tab fix) | run_2_retry_blocked_and_visible.log, audit_after_2.log | PASS 61713, ACTION_VISIBLE_ONLY 338, BLOCKED 2953, FAIL 0 |

Net against "before": PASS +461, BLOCKED -212, ACTION_VISIBLE_ONLY -249. Visible-only rose between run 1 and run 2 because cells that were BLOCKED
now reach their control; most of those controls are containers that carry a test id and do nothing when clicked.

Remaining 338 ACTION_VISIBLE_ONLY:
* 206 "click opened nothing and went nowhere": mostly test ids on containers (quality gates 60, crm inbox 24, production warehouse links 24), BOM export 42, payroll export 24. Exports need a download check; containers need the matrix hint moved to the real control.
* 58 destructive or approve controls never clicked (stock movement, product, supplier, recipe, NPD): need flows that act on their own records.
* 42 direct writes: exchange-rate fetch (live external service) and posting-rule proposal (no undo): kept unclicked on purpose.
* 32 portal M-Pesa repeat refusals (by design).

Concerns from source reading, not verified at runtime: BOM line delete has no confirmation; NPD gate approval takes the approver as free text;
payroll CSV export does not quote fields; the "Fetch CBK rates now" button calls a live external service without confirmation.

## Step 2 (2026-11-30): flows on own records, content gates, product fixes

Driver (`persona-matrix.mjs`):
* A control's cell is linked to the scripted flow that performs it (`ROW_FLOW`): PASS only when the flow `${id}@${persona}` passed for the SAME persona,
  locale and viewport (results in `gate/actions/*.json`). Otherwise the cell stays ACTION_VISIBLE_ONLY and names the flow's status.
* A test id on a section, form or text (not a control) is a content gate: shown to the persona = PASS ("nothing of its own to click").
* A label is matched by whole text inside `main` before falling back to a substring anywhere (sw "Usimamizi" starts 50 other labels).

Flows (`m52-actions.mjs`, 12 flows, 38 persona/flow pairs x en/sw/tr x desktop/mobile = 228 cells): VO-PD product delete, VO-MV stock movement
delete (and the refusal path for the warehouse operator), VO-SU supplier delete, VO-MA material delete, VO-RD recipe delete, VO-RA recipe approve,
VO-NPD stage-gate approve, VO-BL BOM line delete (browser confirm), VO-BX conversion-profile CSV download, VO-PX payroll CSV download, VO-IN inbox
reassign, VO-WL warehouse links change and restore. Each acts on its own record, made by the owner's session when the persona may act on it but not
create it (`setup`). New steps: apiKeep, apiFind, rowOpen, pickTid, download. Result: 228/228 PASS (logs vo_full_1, vo_full_wl_1, vo_full_in_3,
vo_owner_tr_rerun; smoke runs vo_smoke_1..5 show the failures that led to the fixes below).

Product defects found by these flows and fixed:
* NPD project create answered 500 on every call (gates were inserted before the project had an id). Test: backend/tests/test_m52_npd_gate_approver.py
  (fails without the fix).
* NPD gate approval stored a name typed in the page; the approver is now the signed-in user. Same test file + test_gap021 contract test.
* DELETE /inventory/movements/{id} never checked stock_movement.delete; it asked inventory.receive/dispatch only, so a COO holding the delete right
  was always refused and a receive_all holder without it could delete. Now: stock_movement.delete + warehouse scope (or the old warehouse right).
  Test: backend/tests/test_m52_movement_delete_scope.py. The hard delete itself (no reversal entry) is M57.S01.T009.
* BOM line delete had no confirmation. Payroll and ESG CSV exports did not quote fields (frontend/src/lib/csv.ts, quoting + formula guard,
  tests/unit/csv.test.mjs). Products/stock pages showed prices in "Rp" (rupiah): KES. sw "Governance" was the same word as "Administration".
* Seed has no payroll profile, so every payroll report was empty and its export did nothing: the VO-PX setup gives one employee a profile.

Matrix (runs 3-5, audit_after_3.log): PASS 61713 -> 62005, ACTION_VISIBLE_ONLY 338 -> 74, BLOCKED 2953 -> 2925, FAIL 0.
The 74 left: 32 portal M-Pesa repeat refusals (by design), 24 "Fetch CBK rates now" (live external service, no confirmation: kept unclicked)
and 18 posting-rule proposals (irreversible): not clicked on purpose.

Findings handed to M57 (not fixed here): free-text approver in brand-assets/[id], invoice-match/duplicates, price-lists/[id] and approval queue;
crud/master.py `_list` has no ORDER BY (list pages show an arbitrary first 50); the warehouse operator sees a movement Delete that its scope
(can_delete=false) always refuses; BOM line DELETE has no BOM status check.

Tests: backend no-DB suite 2310 passed / 0 failed before the merge of M57 ; after the fast-forward to b77a43f: 2344 passed / 0 failed (nodb_suite_after_merge.log), frontend tsc exit 0; DB tests inventory/npd/stock/
movement/warehouse/scope 6/6 files PASS (db/); frontend next build exit 0, i18n 5/5, csv 3/3, eslint 0 errors.
