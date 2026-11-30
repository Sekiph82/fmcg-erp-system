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
