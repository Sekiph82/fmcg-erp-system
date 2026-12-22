# Sync snapshot bound to the service account that took it (re-score 28 finding, 2026-12-23)

Re-score 28 (`../../28_rescore_c8830fdb.json`, NEW low): `complete_snapshot` and `snapshot_page` accepted any unexpired snapshot UUID.
Tenancy (`sync_snapshots` is a tenant table since 20261215_0106) already kept a snapshot inside its company, so the gap was between
service accounts of one company: PackLab could confirm FormuLab's snapshot complete and be handed its `as_of_sequence`.

Change: migration `20270202_0400` adds `sync_snapshots.service_account_id` (FK service_accounts, ON DELETE CASCADE, indexed);
`POST /sync/snapshots` records the account; pages and `POST .../complete` answer 404 `not_found` (as for an unknown id) to any
other account. Rows from before the migration (NULL) stay open to the company's accounts until they expire (60 min).
Template `m58e_tmpl` = `m58d_tmpl` + upgrade to 20270202_0400 (upgrade, downgrade -1, upgrade again: clean).

| Run | Code | Result |
|---|---|---|
| `before_fix/` | old service and endpoint put back, new model/migration/test | **FAIL** at line 37 (the other account read the page) |
| `feed_files/` | the fix | **8/8 PASS**: new `test_m60_snapshot_owner_db`, `test_m60_g2_feed_db`, `test_m60_n010_strict_ack_db`, `test_m60_g7b_release_spec_db`, `test_m57_change_feed`, `test_m57_sync_health`, `test_m60_g2_commands_db`, `test_m60_g3_sync_engine_db` |
| `tenancy_files/` | the fix | **7/7 PASS**: `test_m52_s01_t017_tenancy_db` (46), `test_m52_fk_indexes_after_tenancy`, `test_m60_integration_migrations_db`, `test_m57_commands`, `test_m57_crosswalks`, `test_m60_g2_proposals_db`, `test_m60_g7_chain_feed_db` |
| no-DB suite | the fix | 2835 passed, 0 failed (1362 skipped are DB-gated) |

The runs show a dirty tree because they ran before the commit; the commit that adds this folder holds exactly that code.
Frontend untouched.
