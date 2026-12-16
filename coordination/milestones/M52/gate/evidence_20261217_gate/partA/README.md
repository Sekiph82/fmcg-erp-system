# M52 closure gate, part A (backend, DB, frontend, CONNECT) at SHA 64fade6f, 2026-12-16/17

SHA `64fade6f0e685db797373e608d776d76d30316d0`. Every log's first and last lines show `tree_dirty=[]`
(`git status --short backend/app frontend/src backend/alembic` empty) and the same SHA; HEAD did not move.
`frontend/next-env.d.ts` and `frontend/tsconfig.json` were already locally modified before the run and were left as found.
Nothing was committed. Synthetic POVU data only; never the dev DB, dev Redis, or `fmcg-erp-system-*` / `povu-*` containers.

## Result in one table

| Part | Result |
|---|---|
| 1a. Migration from empty (`m69_tmpl`) | exit 0, head `20270125_0300`, 1098 tables, 1045 FORCE-RLS, 1053 company_id tables with 0 NULL rows |
| 1b. Populated round trip (copy of `m68_tmpl`) | 2 x (downgrade -4, upgrade head): counts unchanged, no NULL company_id |
| 2. Full DB suite on `m69_tmpl` | 412 files. Run 1: 385 PASS, 23 FAIL, 3 ERROR, 1 SERVICE_REQUIRED (ClamAV, run alone later). Final: **387 PASS, 22 FAIL, 3 ERROR** |
| 2b. Same 25 files on `m68_tmpl` (diagnostic) | **25/25 PASS** |
| 3. No-DB suite | 2769 passed, 1287 skipped (DB/service-gated files, no DB set), 0 failed, exit 0 |
| 4. Contract `release.py --check` | exit 0 |
| 5. Frontend | i18n-split up to date; tsc exit 0; eslint --quiet 0 errors; unit 37/37; codemod would_wrap 0; `next build --turbopack` exit 0 |
| 6. CONNECT | tsc exit 0; vite build exit 0 |

**The DB suite is not at zero FAIL on `m69_tmpl`.** The 25 remaining failures all pass on the incrementally upgraded template
`m68_tmpl` (same head, same code), so they come from a difference between a database built by `alembic upgrade head` from empty and the
lineage template, not from flaky tests or services. See "Cause" below: at least one is a real migration defect.

## 1. Migrations

- `logs/01_migration_from_empty.log`: new empty DB `m69_tmpl`, `alembic upgrade head` from `backend/`, exit 0.
- `logs/02_populated_roundtrip.log`: copy `m69_pop` of `m68_tmpl` (head 0300; 2 customers, 1 product, 1 company). Twice: `downgrade -4`
  (0300 -> 0260 -> 0281 -> 0280 -> 0215) then `upgrade head`. Customers/products/companies unchanged (2/1/1), customer
  `company_id` NULL count 0 at every step. The "cols" figure in the log (16197 at head, 16145 at 0215) is the information_schema
  column count, not a unit-of-measure count. `m69_pop` was dropped afterwards.

## 2. DB suite

Runner `coordination/milestones/M48/gate/run_all_db_tests.py --template m69_tmpl`, one disposable DB per file on `m49-gate-pg`
(127.0.0.1:25432), output dir set with `GATE_OUT_DIR` to `db_results/` here (nothing written to M48/gate/db_results). Clean `env -i`
environment (PATH, Windows system vars, REDIS_URL of `m52walk-redis`, service vars). Services, all synthetic and local: Mosquitto 2
(41883, started with `MSYS_NO_PATHCONV=1`), Mailpit `m52walk-mailpit` (41025), load optimizer image `r23-load-optimizer:gate` (48090),
moto_server with IAM auth on (9011, new IAM user), ClamAV (43310) alone at the end.

- `logs/10_full_run1.log`, `db_results/db_results_20261216_223843.*`: all 412 files.
- `logs/11_rerun_nonpass_m69.log`, `db_results/db_results_20261216_224643.*`: the 26 non-PASS files without ClamAV, once more on
  `m69_tmpl`: 1 PASS (`test_m49_s01_t011_audience_lifecycle`), 25 fail again with the same errors.
- `logs/13_clamav_alone.log`, `db_results/db_results_20261216_230556.*`: ClamAV container alone, `test_m38_clamav_scan_db` PASS.
  (Run 1 had it as SERVICE_REQUIRED, no ClamAV yet.)
- `logs/12_diag_nonpass_on_m68_lineage_template.log`, `db_results/db_results_20261216_230415.*`: diagnostic only, the 25 files on
  `m68_tmpl`: 25/25 PASS.
- `merged_412.json`: every file, run-1 status, final status on `m69_tmpl`, and the diagnostic status where run.

### Non-PASS files (all 25, final)

Classification: none is environment (all services up; the same files pass on `m68_tmpl`); none is a test-code defect on its own.
The cause is the schema/data of a database built from empty. Grouped (group 2 has 8+ files after the move above):

1. **Upsert target lacks the unique index the trigger names** (ON CONFLICT "no unique or exclusion constraint matching"): 8 files
   `m08_s03_t001_transition_guards_db`, `m20_v03_acceptance`, `m23_s03_t003_execution_idempotency`,
   `m23_s04_t003_shop_floor_integration_db`, `m38_s02_field_app_db`, `m40_s01_t002_technician_jobs_db`, `m54_ops_alerts_db`,
   `m57_canonical_links`. Verified cause: on the empty-built DB `uq_downtime_records_source` is
   `UNIQUE (company_id, source, source_id)` (rewritten by `apply_tenant_table` in migration 20261219_0110, which creates the table via
   `Base.metadata.tables[...]create` and then tenant-scopes it), but the triggers `downtime_canonical_sync` (0110) and
   `sales_target_sync` (0111) do `ON CONFLICT (source, source_id)`. On `m68_tmpl` the index is `(source, source_id)`. Result: any
   write to downtime_logs / downtime_events / sf_downtime_logs / breakdown_records / daily_targets fails on a database installed from
   empty. **App (migration) defect**, affects a fresh install.
2. **Downgrade blocked on the empty-built schema** (`cannot drop column production_order_id of table so_lines because other objects
   depend on it`, from migration 20270102_0145 downgrade, hit while the tests downgrade to old revisions): `m25_s02_t003_landed_cost_actuals`,
   `m25_s02_t004_currency_rates`, `m31_s02_t002_event_schema_governance_db` (prep downgrade ERROR), `m31_s01_t001_api_client_registry`,
   `m31_s01_t002_credential_lifecycle` (expected "records would be lost" message not produced), `m52_rf_se4_populated_downgrade`,
   `m52_s01_t017_tenancy_db` (expected "Cannot downgrade 20261202_0088"), `m57_layered_stores`, `m57_supplier_price_revisions`, `m34_s01_t001_sourcing_event` (these three show the `cannot drop column production_order_id` text in their failure tail; for the three prep-downgrade ERROR files the report note is truncated and the same cause is assumed). Likely **app (migration) defect**
   in downgrade path on an empty-built DB (the dependent object was not identified; not investigated further).
3. **Missing reference rows / NoResultFound / IndexError / None** in test fixtures (no seed data that the lineage template carries):
   `m43_s01_t007_quotas_db`, `m43_s01_t010_playbooks_db`, `m43_s01_t015_contacts_db`,
   `m45_s01_t014_cpq`, `m56_document_templates_db`, `m57_canonical_downtime`.
   Not root-caused to a single row; either seed data the lineage template carries and migrations do not create (then a template/test
   assumption) or the same trigger problem as group 1. Needs the owner/coordinator to decide.
4. `m60_g1b_db`: `assert any(dw.rglob('*.csv'))` false (no export CSV written); passes on `m68_tmpl`. Probably data-dependent
   (same family as group 3).

Flaky and passed on rerun: `test_m49_s01_t011_audience_lifecycle` (`assert '0712' not in '<json>'` matched a digit run in a random token
on run 1; run 2 PASS). Test-side flake, not an app defect.

Schema difference measured: `pg_dump -s` of `m68_tmpl` vs `m69_tmpl` differs in 2262 diff lines (server defaults, NOT NULL, column order,
8 unique/index names); e.g. `m68_tmpl` has `uq_downtime_records_source (source, source_id)` and `uq_sales_targets_source`, `m69_tmpl`
has the tenant-scoped forms. Not saved as a file (111k lines each).

## 3-6. Other checks

`logs/03_nodb_suite.log`, `logs/04_contract.log`, `logs/05a..05f_*.log` (i18n split, tsc, eslint, unit, codemod report, next build),
`logs/06_connect.log`. `.next-m52gateA` and `connect/app/dist` were deleted after their builds.

## Environment and cleanup

Containers started by this part (`m52gate-mosq`, `m52gate-lo`, `m52gate-clam`) removed with `docker rm -f -v`; moto_server stopped by
PID; `m69_pop` dropped. Left running: `m49-gate-pg`, `m52walk-redis`, `m52walk-mailpit`. Left in place for part B: DB `m69_tmpl`
(note: built from empty, see the defects above; `m68_tmpl` is the lineage template at the same head). `fmcg_m38_s05_...` DB on
`m49-gate-pg` pre-existed this run and was not touched.
