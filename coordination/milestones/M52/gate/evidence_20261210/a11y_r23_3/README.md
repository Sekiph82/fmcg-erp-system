# R23-3 a11y cells for every scripted flow (2026-12-10)

Result: `gate/a11y/A11Y_SUMMARY.json` cell_status PASS 1260, FAIL 0 (plus 10 DELEGATED ads/audience/social rows whose
a11y runs live in social-ads-matrix results). Actions gate unchanged at PASS 1092, FAIL 0, BLOCKED 6 (LM-3 real device).

Run 1 (`run1_new_flows_workers2.log`): 142 flow/persona variants that had no a11y cells, 2 workers. 146 cells failed:
- Real axe serious/critical violations, fixed in the product:
  - receipt OCR: unlabelled document-type select and picture input (aria-label)
  - materials list: unlabelled type filter select
  - maintenance predictive: unlabelled horizon select
  - CRM quotas: attainment bar had aria-label without a role (now role=progressbar with values)
  - payroll reports, payroll run detail, BOM detail, posting rules: scroll boxes not reachable by keyboard
  - document template designer (pdfme): unnamed icon buttons, nested-interactive drag rows, canvas scroller
  - app-wide: A11yEnhancer rule 4 makes any overflowing scroll box with nothing focusable a tab stop
- Setup collisions from running two workers on flows that share one record (VO-IN inbox, VO-EC envelope, COM-1/WA-1
  connections, AI-5b gate): re-run with one worker.
- VO-TS: the trade-spend fixture got a sync `postgresql://` URL; it now switches to asyncpg (and refuses non-walk DBs).
- MK-1s/MK-2: the walk had lost its Mailpit (env recovered after the scratch wipe lacked M52_SMTP). Mailpit restarted,
  backend restarted with M52_SMTP; `run3_mk_after_mailpit.log`.
- MK actions after the restart: `clickRow` did not wait for the list refetch after Save draft; it now retries 10 s
  (`actions_mk_after_row_wait.log`, 12/12 PASS).
Run 2 (`run2_after_fixes.log`): every failed variant re-run on the rebuilt frontend, one worker: 204/204 PASS.
