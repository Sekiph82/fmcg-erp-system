# Persona matrix triage and re-run at f7a6743 (2026-11-30)

Scope: bring the FAIL cells of the last full run (282 FAIL, 3231 BLOCKED, 546 ACTION_VISIBLE_ONLY, 60153 PASS, 30 without result, 264 orphan keys) down by fixing driver and test-data causes, re-running only the affected cells. No product code (backend/app, frontend/src) was edited. Stack: frontend :3252, backend :8262, disposable DB `m52_walk` (container m49-gate-pg, port 25432). Stack was not restarted; backend /health ok and frontend 200 at the end.

**Important:** about 55k of the PASS cells were produced at earlier commits and were NOT re-run at f7a6743. This triage re-ran only the cells listed below (7 targeted runs). The audit numbers therefore mix commits.

## Totals (`node e2e/persona-matrix.mjs --audit`, no --prune)

| | before (audit_after.log of the last run) | after (audit_final.log) |
|---|---|---|
| PASS | 60153 | 60330 |
| FAIL | 282 | 126 |
| BLOCKED | 3231 | 3204 |
| ACTION_VISIBLE_ONLY | 546 | 552 |
| without result | 30 | 30 (not touched) |
| orphan result keys | 264 | 264 (not pruned) |

## Commands, in order (from frontend/, stack env sourced, E2E_BASE_URL=http://localhost:3252, E2E_API_URL=http://localhost:8262)

1. Probe (scratch script, not kept): log in as portal and supplier owner and record every 4xx per phase (login, home, click Sign out, login page, goto home after sign-out).
2. `python scripts/seed_personas.py` from backend/ (DATABASE_URL = 127.0.0.1:25432/m52_walk, confirmed; no browser run active) -> seed_personas.log. Repeated before run 4 -> seed_personas_2.log (resets PENDING collections, trips, tokens).
3. Run 1: `--persona P30..P36,P18..P28 --screen act: --locale en,sw,tr --viewport desktop,mobile --workers 2 --retry --merge-matrix` -> retry_1_partner_actions.log (08:07-08:17). P35/P36 were not executed by this run (see run 2).
4. Run 2: `--persona P35,P36,P02,P04,P05,P06 --screen act:` -> retry_2_field_and_supplier_viewer.log.
5. Run 3a: `--persona P02,P06 --screen act:` -> retry_3a_field_invoice.log. Run 3b: for each of 6 locale x viewport combos `python backend/scripts/m52_reset_driver_trip.py`, then `--persona P04,P05 --screen ext:field:act:` -> retry_3b_driver_trip.log.
6. Run 4 (after the second reseed): `--persona P02,P06 --screen act:` -> retry_4a_field_collect_stk.log; `--persona P49 --screen /v/` -> retry_4b_public_video.log (ran 0 rows: Git Bash rewrote "/v/" into a Windows path; redone with MSYS_NO_PATHCONV=1 in run 5).
7. Run 5: `--persona P02 --screen act:mpesa_stk`, `--persona P49 --screen /v/` (MSYS_NO_PATHCONV=1) -> retry_5a_field_stk.log, retry_5b_public_video.log.
8. Run 6: `--persona S.owner --workers 1 --retry` -> retry_6a_owner_workers1.log (about 17 min, 6 jobs); `--persona S.admin --screen change_password --workers 1 --retry` -> retry_6b_admin_change_password.log.
9. Run 7: `--persona S.read_only_auditor,S.shop_floor_operator --retry --workers 2` -> retry_7_allow_seen_auditor_operator.log (test for group 7).
10. `node e2e/persona-matrix.mjs --audit > audit_final.log`.

(Wall-clock stamps are in t1..t8_start.txt / t*_end.txt.)

## Per group

| # | Group | Cause | Action | Result |
|---|---|---|---|---|
| 1 | 66 portal + 42 supplier `act:sign_out`, 401 on `/portal-self/me` and `/supplier-self/me` | Intended. The probe showed no 4xx before or during Sign out; the only `401 GET /{portal,supplier}-self/me` comes when the signed-out browser opens /portal or /supplier (the home page probes the partner session, then redirects to login). | Narrow whitelist in `personas/allow4xx.json`, sign_out rows only. | 108 FAIL -> PASS (P18-P28 and P30-P36, 6 cells each). |
| 2 | 18 `supplier:act:propose_eta` | Driver: `getByLabel('New delivery date')` also matched a div with aria-label "Propose new delivery date". | `exact: true` (persona-matrix.mjs line 365). | PASS. The single `acknowledge_po` 500 (P30) did not reproduce: PASS on re-run. Cause not proven (likely a PO already acknowledged by an earlier cell). |
| 3a | 48 `portal:act:pay_mpesa` | Test data. The UI shows "Pay with M-Pesa" only when the order has `payment_method === "mpesa"` (frontend/src/app/portal/page.tsx:250). Seed orders `M52-SO-M52-portal_*` are CASH, DRAFT, no lines; their invoices are DRAFT with total 0 (read from the DB). | None possible within my edit rights. | Still FAIL (48). See "Seed gaps". |
| 3b | `field:act:start_trip` (14) and `pod` (14) | Data/design: one seeded stop per driver, so only one of the 6 locale x viewport cells can start the trip. | Ran `m52_reset_driver_trip.py` before each of the 6 combos (the fixture m52-actions.mjs already uses). | PASS (P04, P05: 6 cells each for start_trip and pod). |
| 3c | `field:act:record_collection` (P06, 6) | Driver: the select is labelled "Invoice" (aria-label), the driver looked for "Choose the invoice" (the placeholder option), so the "no open invoice" message was misleading; the invoice M52-INV-0001 (ISSUED, 3360) existed. Also the form pre-fills the whole balance, so cell 1 used it up (422 "more than the open balance"). | Select by combobox named Invoice; amount 1. | PASS 6/6 after the reseed. |
| 3d | `field:act:mpesa_stk` (P02, 6) | Driver (same label bug); driver (the phone field exists only when the method is M-Pesa; the button key is "Send M-Pesa request to phone"; the server sends STK only to the number on file, +254700000001); then test data: `422 this_order_is_not_set_up_for_m_pesa_payment` (M52-SO-0001 is CASH). | Driver fixes as listed. | Still FAIL (6): data. |
| 3e | `pub:/v/[token]` (P49, 6) | Was 410 (old token expired or withdrawn). After the reseed the link resolves; the next failure is `GET /api/v1/public/video/<token>/file` -> 404 (Chromium reports `ERR_BLOCKED_BY_ORB`). The seed's media row has `storage_path = "m52/povu-intro.mp4"`, which `file_path` in backend/app/services/cms_media_service.py:91-94 rejects (it needs 32 hex chars). | None possible (seed). | Still FAIL (6): the seed must store a real media file like its `signed_media` fixture. Not whitelisted: the 404 is the real answer to a real request. |
| 4 | 12 `nav:shop-floor#terminal::production.view` | Matrix error, not a product defect (below). | Report. | Re-run confirms FAIL 12/12 (same cause). |
| 5 | 54 FAIL of P11 (`global:menu` 6 + 48 route DENY) | Matrix/seed inconsistency (below). | Report. | Unchanged. |
| 6 | 95 BLOCKED `2FA code refused` (S.owner) | Parallel workers sharing one TOTP seed. | `--workers 1`. | Cleared: no BLOCKED cell with a 2FA reason remains. Owner now PASS 21, ACTION_VISIBLE_ONLY 6, BLOCKED 416 (other reasons, label not found). |
| 7 | 1368 BLOCKED "no ALLOW run has shown this label yet" | Structural, not ordering. S.read_only_auditor re-run after all ALLOW personas had run: 132 before, 132 after. `_actions_seen.json` holds 51 labels; the 36 distinct DENY rows involved wait for labels that no ALLOW persona ever sees, because the ALLOW cells are themselves BLOCKED ("label ... not found on the screen after opening the first row, a panel and each tab (the seed lacks the record)": 1553 cells). | None. | Not fixable by ordering. Needs seed records for those screens. |
| 8 | `S.admin\|global:change_password\|desktop.sw` FAIL (`GET /api/v1/recipes/%5Bid%5D` 422 plus console error) | One-off. 6/6 re-runs PASS. A request for the literal path `/recipes/[id]` is odd (an unresolved route param); listed as a low-confidence candidate. | None. | PASS. |

## Product / matrix defect candidates (evidence only, nothing fixed)

* **Shop-floor terminal (group 4): matrix error.** Row `nav:shop-floor#terminal::production.view` expects ALLOW ("holds production.view") for S.read_only_auditor and S.shop_floor_operator. Their roles hold only `production.view_own_scope` (backend/app/db/seed.py ROLE_DEFINITIONS: read_only_auditor -> `production.view_own_scope`; shop_floor_operator -> `shop_floor.view_own_scope`, `production_execution.update_own_line`, `production.view_own_scope`). The page guard is exact: frontend/src/app/dashboard/shop-floor/terminal/page.tsx:23 `hasExactPermission("production.view")` (comment on line 22), and the API agrees: backend/app/api/v1/endpoints/machine_operator.py:48-51 (GET needs production.view or production.view_all), so the 403 is correct. The generator (backend/scripts/persona_matrix.py) lets an `_own_scope` grant satisfy a guard whose `via` is `fn:hasExactPermission`; `probeRow` (persona-matrix.mjs:510) then reports "answered 403 although the persona holds production.view". Fix on the generator side: evaluate such guards with `has_exact` (as already done for EXACT_PAGES, persona_matrix.py:845); the row then becomes DENY and passes.
* **P11 `sso_user` (group 5): matrix/seed inconsistency.** backend/scripts/persona_matrix.py:557-561 declares `login: {kind: staff_role, role: crm_manager}` with `staff: {perms: []}` and the note "Non-privileged CRM user"; the matrix therefore expects the menu `Dashboard, Help Center` and DENY for products, sales, crm, marketing, pos, communication, helpdesk and reports/sales. The seed (backend/scripts/seed_personas.py:686-689) gives a persona without custom perms its login role, so m52_sso_user holds the whole `crm_manager` role (DB: role crm_manager), and the app correctly shows those modules. The product matches the role; the matrix expectation and the seed disagree. Either drop `role: crm_manager` for that persona (role-less user, expectation holds) or give the matrix crm_manager's permissions. Evidence: `M52.S02.T045.P11|global:menu|desktop.en` "missing  extra /dashboard/products,/dashboard/sales,/dashboard/crm,/dashboard/marketing,/dashboard/pos,/dashboard/communication,/dashboard/helpdesk".
* No confirmed product defect found. Low confidence: the one-off `/api/v1/recipes/%5Bid%5D` 422 (group 8).

## Seed gaps (backend/scripts/seed_personas.py; outside my edit rights, not changed)

1. `partner_orders` (about lines 613-620): portal orders need `payment_method = MPESA`, at least one SOLine (the backend answers 422 "Nothing is due" otherwise), and the M52 order must be the first listed. Fixes `portal:act:pay_mpesa` (48 cells).
2. `pay_link` (about line 577): order `M52-SO-0001` needs `payment_method = MPESA` so `/field/invoices/{id}/stk` is accepted. Fixes `field:act:mpesa_stk` (6 cells).
3. `video_message` (about lines 624-631): store a real media file, as `signed_media` does, so `/public/video/<token>/file` answers 200. Fixes `pub:/v/[token]` (6 cells).
4. `ensure` never updates an existing row, so re-running the seed cannot repair rows created earlier with wrong defaults (the partner invoices are still DRAFT with total 0).

## Edits

* `frontend/e2e/persona-matrix.mjs`: (a) line 365 `getByLabel("New delivery date", { exact: true })`; (b) collect_at_stop / record_collection / mpesa_stk (about lines 699-712): the invoice select is addressed as the combobox named "Invoice" (was the placeholder text); amount is always set to "1" (the whole-balance default made cell 1 consume the invoice); mpesa_stk selects payment method M-Pesa, amount 1, phone +254700000001, and the button "Send M-Pesa request to phone". No check was weakened; every flow still submits and reads the backend state back.
* `coordination/milestones/M52/personas/allow4xx.json` (new): `{"ext:(portal|supplier):act:sign_out$": ["^401 GET /api/v1/(portal|supplier)-self/me$"]}`. Only the sign_out rows and only that path/status, justified by the probe in group 1.
* Data changed only through sanctioned scripts: `seed_personas.py` (twice) and `m52_reset_driver_trip.py` (6 times). No hand-written writes to the DB (read-only psql only).

## Remaining FAIL (126)

P11 54 (matrix/seed), portal pay_mpesa 48 (seed), shop-floor terminal 12 (matrix), field mpesa_stk 6 (seed), public /v/ video 6 (seed).

## Remaining BLOCKED (3204 on applicable cells)

About 1553 "label not found ... the seed lacks the record" (test data); 1368 "no ALLOW run has shown this label" (a consequence of the previous); 66 portal change_password ("the portal has no signed-in change-password control", a gap or an N/A decision); 47 runtime permission expression; 18 `special:act:start_impersonation` "target user not found through /users"; other small groups. These counts come from the results files, which include orphan keys, so they do not add up to the audit total.

## Not run

Every other persona and cell (the ~55k earlier PASS), the remaining BLOCKED personas after the group-7 test (S.ceo etc.), the 30 cells without result, orphan-key pruning, and any re-run after the seed fixes above (they are not applied).


## Update after the fixes (same day, second pass)

Final audit (`audit_final_3.log`): applicable 65034 (the SSO persona now gets its role rows); with result 65004; without result 30; orphan keys 264 (not pruned); PASS 61176, ACTION_VISIBLE_ONLY 598, BLOCKED 3230, FAIL 0.

What changed after the 126-FAIL state above:
* Matrix generator (`backend/scripts/persona_matrix.py`): a persona with a login role and no own rights takes the role rights (as the seed does) - SSO persona, 54 cells. The shop-floor terminal action needs the exact right (`_own_scope` does not open it; the backend 403 is correct) - 12 cells became DENY rows.
* Seed (`backend/scripts/seed_personas.py`): portal orders are M-Pesa orders with one line and are the newest order; requests from earlier walks are cancelled; the pay-link order is an M-Pesa order; the video message points at a stored placeholder file.
* Product defect found and fixed: a portal user with the FINANCE role may pay (backend rule) but the "Pay with M-Pesa" button was shown only to ordering roles. `/portal-self/me` now returns `can_pay`; the button uses it. Portal order list sorts by date, then newest first.
* Driver: the seeded order is opened by its number. One order per login means only the first cell per login gets a 2xx; later cells are refused by the two-minute repeat guard (409) or the per-user request limit (429). These are recorded as ACTION_VISIBLE_ONLY (button shown and clicked), not PASS; whitelist entry in `allow4xx.json` for that row only.

Runs: `retry_8..11*.log`, `seed_personas_3..5.log`, `audit_final_2.log`, `audit_final_3.log`, `db_tests_portal.txt` (4 files PASS), `nodb_suite.txt` (2304 passed). tsc and eslint clean; test frontend rebuilt and backend restarted before `retry_11`.

Still open: 3230 BLOCKED (mostly labels that never show because the seed lacks the record, and DENY rows waiting for such a label; 66 portal change-password cells: the portal has no signed-in change-password control); 30 cells without a result; 264 orphan keys; about 55k PASS cells come from earlier commits and were not re-run at this commit.
