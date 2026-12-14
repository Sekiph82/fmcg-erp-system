# Full walk runs 6 and 7 (3 workers), 2026-12-14

* Run 6 (build with the P-3 split language files): actions 1242 PASS; a11y 1253 PASS / 25 FAIL.
  Causes: Kiswahili/Turkish dashboard re-keyed when the language file arrived, losing what the harness had just typed or
  selected (fixed in `DashboardShell`, see `../field_timing/README.md`); exchange-rate tables cut off on a phone (fixed);
  VO-IN / VO-WL had no cross-worker lock; a failed setup sign-in was kept (401 chain); walk DB had 607 synthetic payroll runs
  (reports page lists 500); public chat hourly limit (sessions aged).
* Run 7 (build with all of the above + P-5): actions 1233 PASS / 9 FAIL, a11y 1277 PASS / 1 FAIL.
  * VO-SU (7 cells): the suppliers page asked for the API default of 50 rows and has no paging, so once the walk DB held 102
    suppliers a new one was not listed. Real defect: the page now asks for up to 500 (as the other supplier pickers ask 200+).
  * VO-PRV (1 cell, then 4 in the re-run): one shared posting-rule set per company; parallel cells approved it under each
    other. Cross-worker lock `posting-rules`.
  * MK-2, CRM-2b (1 cell each): passed on re-run (load timing).
* Re-runs on the fixed build: `tri18_*` (VO-SU, MK-2, CRM-2b, VO-PRV actions; VO-SU a11y), `tri19_actions` (VO-PRV with lock).
  Gate after merge: **actions 1242 PASS, a11y 1278 PASS, 0 FAIL**.
