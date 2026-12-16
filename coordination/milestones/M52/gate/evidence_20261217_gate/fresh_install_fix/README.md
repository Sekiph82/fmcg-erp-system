# Fresh-install defects found by gate part A, and their fix

Part A (`../partA/`, SHA 64fade6f) ran the full DB suite on `m69_tmpl`, built from empty. 25 of 412 files failed there and passed on
`m68_tmpl`, the step-by-step upgraded template at the same head. Causes:

| Group | Files | Cause | Fix |
|---|---|---|---|
| 1 | 8 | The baseline is `create_all` of the current models, so on an empty install 0088 made `uq_downtime_records_source` / `uq_sales_targets_source` `(company_id, source, source_id)`. The 0110/0111 triggers upsert `ON CONFLICT (source, source_id)`, so every downtime and daily-target write failed on a fresh install. | Migration `20270126_0310` rewrites both trigger functions to `ON CONFLICT ON CONSTRAINT <name>`. The name is the same in both shapes. |
| 2 | 10 | Downgrade on a fresh install failed in two places. (a) 0145 dropped `so_lines.production_order_id` while 0090's `tr_company_refs_upd` named it. (b) The 0088 downgrade restored `m52_tenancy_log` rows of tables that later downgrades had already dropped (for example `field_screen_timings`). | (a) The 0145 downgrade uses `drop_column_under_company_triggers`, as 0105 already does. (b) `tenancy.downgrade_preflight` forgets log rows of tables that no longer exist. |
| 3/4 | 7 | `m69_tmpl` was built without the synthetic POVU rows that `M48/gate/make_template.sh` adds (2 customers, 1 product, 2 CRM stages). This was a template-build slip, not an app defect. | Template rebuilt with the standard seed (`m70_tmpl`). |

## Schema parity check

`../../schema_parity.py` compares the two templates. Before the fix (`parity_before.txt`), the empty install lacked:
- 50 CHECK constraints;
- 130 server defaults;
- 5 NOT NULL settings, and it had 1 NOT NULL too many;
- 5 smallint column types;
- 4 indexes.

Migration 0310 adds these. Every step is a no-op where they already exist. After the fix (`parity_after.txt`), only the accepted difference is left: on 20 tables, the empty install has unique keys per company where the step-by-step install has them global. Both shapes enforce the key inside a company, and the code names constraints, not column lists.

## Runs

- **`db_25_on_fresh_and_lineage.log`:** the 25 files on `m70_tmpl` (from empty plus seed, head 0310) and `m70l_tmpl` (`m68_tmpl` upgraded to 0310).
  - Lineage: 25/25.
  - Fresh: 19/19 for the files that ran after the fix. Six downgrade files ran before the `downgrade_preflight` change.
- **`db_6_downgrade_rerun_on_fresh.log`:** those 6 files on `m70_tmpl` after the change: 6/6.
- **`nodb_suite_tail.log`:** 2769 passed, 0 failed.
- **Manual round trip on a copy of `m70_tmpl`:** downgraded to 20261029_0038, then upgraded to head. Both exited 0.
