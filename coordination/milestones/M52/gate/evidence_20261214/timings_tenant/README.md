# Field screen timings: tenant table (fix to P-5), 2026-12-14

P-5 (6d61fde6, migration 20270103_0146) created `field_screen_timings` without `company_id`, so it had no row-level security:
a supervisor of one company would have read the phone timings of every company. Found by the tenancy DB test before the next task.

* Before the fix (head 0146): `before_fix_tenancy_db.md` — test_m52_s01_t017_tenancy_db 1 failed / 45 passed,
  `test_every_table_is_classified_and_every_tenant_table_has_a_forced_policy`: `assert ['field_screen_timings'] == []`.
* Fix: migration 20270104_0147 makes it a tenant table with `app.db.tenancy.apply_tenant_table` (company_id NOT NULL, default
  `app_default_company_id()`, index, FORCE ROW LEVEL SECURITY, `tenant_isolation` policy), like every other field table.
  Round trip upgrade / downgrade -1 / upgrade on the m63 template: OK; policy present, FORCE on.
* After: `db_results_20261214_132518.*` — tenancy 46/46, field_screen_timings 1/1, field_offline 2/2 PASS.
  No-DB suite `nodb_suite.log`: 2528 passed.
