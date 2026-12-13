# Lists that stopped at a fixed size (M52 walk, 2026-12-13)

The full walk run (actions 1232 PASS / 10 FAIL, a11y 1267 PASS / 11 FAIL, 3 workers) failed the same cells again and again once the
walk database had grown. Three causes were found; two are product bugs, one is test data.

## 1. Materials search (product bug, fixed)
The materials page loaded 500 materials and searched them in the browser. With more than 500 active materials (the walk DB has
1372), a material whose code sorts later could not be found, so it could be neither opened nor deleted (VO-MA failed in 4/6
action cells and 6/6 a11y cells). `GET /api/v1/materials/?search=` now matches code or name over all materials on the server;
the page sends its search box there (debounced).

- `db_material_search_without_fix.txt`: new test test_m52_material_search_db FAIL without the server change
- `db_material_search_and_touched_with_fix.txt`: the new test and 5 material DB files, 6/6 PASS

## 2. Customer research (product bug, fixed)
Research took 50 matching source rows with no order. Once a shop appeared in more than 50 rows (one per imported list), the list
just imported could be skipped and its facts never shown (AI-2 failed in 6/6 cells). Rows are now read newest import first.

- `db_research_newest_without_fix.txt` + `_reason.txt`: new test test_m52_research_newest_source_db FAIL without the fix
  (the 50 cited rows are the older lists, the newest list missing)
- `db_research_newest_with_fix.txt`: PASS; `db_data_hub_touched.txt`: data hub DB files 2/2 PASS

## 3. Payroll runs (test data, cleaned)
Every walk run creates payroll runs for a random far-future month; 615 had piled up. A new run sometimes hit a month an old run
used (409, refused correctly), and the reports page lists the newest 500 runs, so a run for an early year was not offered
(VO-PX, HR-1). The 614 synthetic walk payroll runs (period_year >= 2100) were deleted from the disposable walk DB m52_walk.

## Harness
- `rowOpen` now looks again for up to 10 s (the list refetches after the search debounce).

## Re-runs after the fixes (build .next-m52walk17, backend restarted)
- `walk_rerun_actions_1.log` / `walk_rerun_a11y_1.log`: VO-MA, VO-PX, HR-1, CRM-5, WA-1, AI-1p, AI-2 in all 6 cells:
  actions 86 PASS / 6 FAIL (all AI-2, cause 2 above, found here), a11y 30 PASS
- `walk_rerun_actions_2.log` / `walk_rerun_a11y_2.log`: after the research fix, AI-2, DE-1, AI-1p: actions 98 PASS, a11y 48 PASS
- `nodb_suite_full.txt`: no-DB suite 2528 passed, 0 failed (skips are DB-gated tests), run after fix 1; after fix 2 (one ORDER BY
  in customer_data_service) its no-DB files test_m45_s01_t001_t003_customer_data + test_m50_s01_t003_enrichment passed and the
  same two files passed on a disposable DB (`db_data_hub_touched.txt`)
- frontend: tsc 0 errors, eslint clean, next build OK
