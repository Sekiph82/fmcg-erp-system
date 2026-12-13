# Inbox load serialised for seconds (M52 walk, 2026-12-13)

Full walk run 3 (build .next-m52walk17, 3 workers: `walk_full_run3_*.log`) had actions 1203 PASS / 39 FAIL and a11y
1254 PASS / 24 FAIL; 25 action and 21 a11y cells were VO-IN, whose inbox row never appeared within 12 s.

## Cause (product, fixed)
Every inbox load re-syncs the conversation index under one advisory lock, and the sync wrote one upsert statement per
conversation. With 662 conversations a load took 4.7 s, and seven people opening the inbox together waited up to 34 s
(`inbox_timing_output.txt`). `_upsert` now writes 500 rows per statement, and a row whose fields did not change is not
rewritten (ON CONFLICT ... WHERE IS DISTINCT FROM). After the fix: 0.8 s per load, 3.8 s for seven at once.

Still open: the sync remains a full rescan per load (serialised by its lock); an updated_at watermark is the next step if
volume grows. Recorded as a follow-up in TASKS.md.

- `db_inbox_batch_without_fix.txt` + `_reason.txt`: new test test_m52_inbox_sync_batch_db FAIL without the fix
  (300 upsert statements for 300 conversations)
- `db_inbox_batch_with_fix.txt`: PASS (at most 4 statements; a second sync rewrites nothing)
- `db_inbox_touched.txt`: inbox, live chat, portal tickets, messaging and text-back DB files 5/5 PASS
- `nodb_suite_full.txt`: 2528 passed, 0 failed (skips are DB-gated)

## Harness fixes found in the same run
- `check`: a "Select all" box is drawn before its list loads and does nothing until then; retried for up to 10 s (CRM-5).
- `clickable` page-level fallback: exact label first and never inside the sidebar (`nav`/`aside`); while the PO page's
  "Onayla" (Approve) was still loading, the sidebar's "Onaylarım" (My approvals) was clicked (PR-1 tr).
- PR-1 waits for the PO page URL after opening the row.

## Re-runs (6 cells each)
- `walk_rerun_actions.log` / `walk_rerun_a11y.log`: VO-IN, CRM-5, PR-1, CRM-2b, AI-4, AI-2w, VO-BX, COM-3, MK-2, FI-2c,
  VO-WL, AI-1p (a11y: VO-IN, AI-4b, VO-WL) after the inbox fix: actions 252 PASS / 7 FAIL (CRM-5, CRM-5t, PR-1: this run
  started before the harness fixes above), a11y 120 PASS
- `walk_rerun_crm5_pr1.log`: CRM-5, CRM-5t, PR-1 with the check fix: 257 PASS / 2 FAIL (PR-1 tr: the sidebar click)
- `walk_rerun_pr1_com3_mk2.log`: PR-1, COM-3, MK-2 with the sidebar fix: 259 PASS
