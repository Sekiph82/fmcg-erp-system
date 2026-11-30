# Hardened soft steps and no-op readbacks (M52 actions)

Edits: frontend/e2e/m52-actions.mjs only (no product code). New steps: `keep` (store the last write's id, use as {k:name}), `expectLast`, `clickIn` (click inside a CSS container); `api` got `absent`/`count`+`countOf`; `readback` accepts `merge_id` as "$id".

| Flow | Was | Now |
|---|---|---|
| CRM-2b | + New / fillAll / Save soft | hard; script was missing the click on the new type button (type must be opened); readback of the record id + list GET contains id |
| CRM-3 | merges readback contains "" | merges list must contain THIS merge_id; contacts search for the pair must show exactly 1 of the 2 (loser is deleted by dedupe_service.merge) |
| SA-1 | select/Enroll/Mark replied soft | hard; script was missing the click on the sequence name (enrol form only shows after selecting); enrolment id in GET enrollments, then status STOPPED |
| SA-2 | Validate/Publish soft | hard; there is NO Validate button (page validates by itself via debounced POST /validate), so step replaced by "The workflow is valid" + "Save as new version" (a version must exist first) + response problems=[]; GET workflow contains status PUBLISHED |
| SV-1 | readback contains "" | GET ticket must show "status":"RESOLVED" and the resolution note |
| CMS-1 | Publish soft | hard; flaw was the selector: "Publish" matched a page-list button (text "published") -> clickIn the editor action bar; GET page must show status PUBLISHED |
| PR-1 | + Add Line soft; Approve readback "" | + Add Line removed: the PO form starts with one line (procurement/orders/page.tsx:53 emptyLine(1)); GET /procurement/po/{id} must show APPROVED |

Runs: run_1/2/3 desktop-en iteration, run_4 all cells of the 7 flows (9 flow-script FAILs, fixed: English-only expectText in sw/tr, CMS Publish selector), run_5/6 re-runs of CRM-2b/SA-1/CMS-1 (all 18+6 cells PASS), run_full_actions.log = full run.
Full run counted by `grep -c '"status":"PASS"'` etc. on the log's cell lines (252 cells): PASS 245, FAIL 1, BLOCKED 6.
BLOCKED = LM-3 x6 (needs a real device, pre-existing). FAIL = HR-2 mobile.en: 409 you_already_have_a_leave_request_for_these_dates; not a touched flow, caused by the {yr} year being random (2100 + u mod 800) and colliding with a leave from an earlier run on the persistent DB; flow-script flake, not a product bug.
All 7 hardened flows PASS in all 6 cells (en/sw/tr x desktop/mobile) in the full run.
Product observations (not failures): CMS page list prints raw English status words ("page · published") in sw/tr (website/page.tsx list item `p.status.toLowerCase()`), which is what made the selector ambiguous.

## Follow-up by the coordinator (same day)

Runs 7-17 and the a11y logs in this folder. What they changed:

* New flow MF-3 (persona shop_floor_operator): the line operator starts and ends a terminal session on the own line; state read back from the session record. 6/6 PASS (run 9). The first attempt (run 7) failed in the flow itself: it read `/shop-floor/sessions/active`, which needs the company-wide right.
* Portal change-password cells (persona matrix, `act:change_password`): the driver said the portal had no such control; it has (button and form since T019). The cell now changes the password through the form and changes it back. Run 8: 22 PASS (English), 44 FAIL (sw, tr). Cause was a product defect: `tx()` literals were never switched on in the customer and supplier portals, so the Change password button and form stayed English. Fixed in `frontend/src/app/portal/page.tsx` and `frontend/src/app/supplier/page.tsx`. Run 10: 44 PASS. Run 11: all cells of the 18 portal and supplier personas forced: 1774 PASS, 32 ACTION_VISIBLE_ONLY, 18 BLOCKED, 0 FAIL. A password change signs the login's other sessions out: run these personas with `--workers 1`.
* CMS page list printed raw English status words in sw/tr: now translated (`marketing/website/page.tsx`).
* HR-1: product defect found - the payroll run list returned the newest 50 runs only and the page has no paging, so older runs were not on screen. Limit raised to 500 (`backend/app/api/v1/endpoints/payroll_ke.py`). The flow now varies month and year (it collided with runs of earlier test runs). 6/6 (run 14).
* HR-2: leave dates now vary by month as well (collision with earlier runs). 6/6 (run 7).
* SA-1: the flow was timing dependent, the product is right: an enrolment without marketing consent is stopped within seconds, and a one-step sequence is COMPLETED right after its first e-mail. The flow now creates its own lead, records the consent on the Outbox page and builds a two-step sequence, so the enrolment is still ACTIVE when the reply is logged. 6/6 (run 15).
* SA-2: the Create step could pick up the page's own `POST .../validate` response; the expected request is now anchored. 6/6 (run 17).
* Driver: a `--flow`/`--category` subset run now replaces only its own cells in `gate/actions/runs/` (before, it shrank the aggregate).

Final state, merged from `gate/actions/runs/`: 258 cells (43 scripted flows x 6), 252 PASS, 6 BLOCKED (LM-3, needs a real device), 0 FAIL. The last full run (run 16) had 251 PASS and 1 FAIL (SA-2 desktop.tr, fixed and re-run in run 17).
Accessibility after all changes: 78 PASS, 0 FAIL per locale (a11y_en.log, a11y_sw.log, a11y_tr.log). No-DB backend suite: 2304 passed. tsc and eslint clean.
Persona audit after the portal re-run (`persona_audit_after.log`): applicable 65034, PASS 61250, ACTION_VISIBLE_ONLY 590, BLOCKED 3164, FAIL 0, without result 30.

Social/ads matrix: rows for features this product has not built (5 ad formats; lookalike and conversion upload for LinkedIn and TikTok) are now reported as NOT_BUILT_DISABLED instead of PASS. English cells: 1048 PASS, 18 NOT_BUILT_DISABLED.

Not done: `ACTIONS_SUMMARY.json` still carries a stale `delegated_results` block; the DB-gated suite was not re-run (backend change is one default value); the 590 ACTION_VISIBLE_ONLY and 3164 BLOCKED persona cells are unchanged in kind.
