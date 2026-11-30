# Persona matrix coverage audit (2026-11-30, f7a6743 plus triage)

Source: `node frontend/e2e/persona-matrix.mjs --audit` (no --prune), log `../gate/rerun_personas_f7a6743/audit_final.log`. Detail and evidence: `../gate/rerun_personas_f7a6743/README.md`.

| | cells |
|---|---|
| applicable | 64242 |
| with a result | 64212 |
| without a result | 30 |
| orphan result keys | 264 (not pruned) |
| PASS | 60330 |
| ACTION_VISIBLE_ONLY | 552 |
| BLOCKED | 3204 |
| FAIL | 126 |

Caveat: about 55k PASS cells were produced at earlier commits; only the cells named in the README were re-run at f7a6743.

## Covered
Routes, tabs, dynamic pages, DENY redirects, global rows, partner portals, field/ESS shell actions (check-in, order, collect, trip start, proof of delivery, collection record), public and token personas, supplier actions (acknowledge, propose date, upload) and sign-out for all 11 portal and 7 supplier personas.

## FAIL (126) and why
* 54 P11 sso_user: the matrix says non-privileged, the seed gives crm_manager (matrix/seed inconsistency).
* 48 portal pay_mpesa: seeded portal orders are CASH/DRAFT without lines (seed).
* 12 shop-floor terminal: the matrix lets an `_own_scope` grant satisfy an exact-permission guard; the 403 is correct (matrix).
* 6 field mpesa_stk: the invoice's order is not an M-Pesa order (seed).
* 6 /v/[token]: video file missing in storage (seed).

## BLOCKED (3204) and why
Label not on screen because the seed lacks the record (about 1553); DENY rows waiting for an ALLOW sighting of such a label (1368; not cleared by ordering: S.read_only_auditor 132 -> 132); portal change-password control absent (66); runtime permission expressions (47); impersonation target user not found (18); other small groups.

## Pending
30 cells without a result; 264 orphan keys; reseed and re-run of the 66 seed-caused FAIL cells after the three seed fixes; owner/admin cells that are BLOCKED on missing records.


## Update after the fixes (same day, second pass)

Final audit (`audit_final_3.log`): applicable 65034 (the SSO persona now gets its role rows); with result 65004; without result 30; orphan keys 264 (not pruned); PASS 61176, ACTION_VISIBLE_ONLY 598, BLOCKED 3230, FAIL 0.

What changed after the 126-FAIL state above:
* Matrix generator (`backend/scripts/persona_matrix.py`): a persona with a login role and no own rights takes the role rights (as the seed does) - SSO persona, 54 cells. The shop-floor terminal action needs the exact right (`_own_scope` does not open it; the backend 403 is correct) - 12 cells became DENY rows.
* Seed (`backend/scripts/seed_personas.py`): portal orders are M-Pesa orders with one line and are the newest order; requests from earlier walks are cancelled; the pay-link order is an M-Pesa order; the video message points at a stored placeholder file.
* Product defect found and fixed: a portal user with the FINANCE role may pay (backend rule) but the "Pay with M-Pesa" button was shown only to ordering roles. `/portal-self/me` now returns `can_pay`; the button uses it. Portal order list sorts by date, then newest first.
* Driver: the seeded order is opened by its number. One order per login means only the first cell per login gets a 2xx; later cells are refused by the two-minute repeat guard (409) or the per-user request limit (429). These are recorded as ACTION_VISIBLE_ONLY (button shown and clicked), not PASS; whitelist entry in `allow4xx.json` for that row only.

Runs: `retry_8..11*.log`, `seed_personas_3..5.log`, `audit_final_2.log`, `audit_final_3.log`, `db_tests_portal.txt` (4 files PASS), `nodb_suite.txt` (2304 passed). tsc and eslint clean; test frontend rebuilt and backend restarted before `retry_11`.

Still open: 3230 BLOCKED (mostly labels that never show because the seed lacks the record, and DENY rows waiting for such a label; 66 portal change-password cells: the portal has no signed-in change-password control); 30 cells without a result; 264 orphan keys; about 55k PASS cells come from earlier commits and were not re-run at this commit.
