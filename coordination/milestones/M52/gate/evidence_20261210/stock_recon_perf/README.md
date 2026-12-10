# R23-16: GET /data-sync/reconcile/stock optimised

Base commit: 0e08511e (+ working-tree changes committed with this evidence). Code: `reconcile_stock` in backend/app/services/m50_sync.py.

## Cause
The old code loaded every `Stock` row as an ORM object and compared it to two Python dicts (receipts, issues) in the event loop.
At 150,000 stock rows / 600,000 movements that is ~9 s per call and it blocks all other requests (reconcile_stock_before.py.txt).

## Change (no schema change)
One SQL statement: receipts (+qty) and issues (-qty) are UNION ALLed and summed once per (warehouse, product, material, lot),
left-joined to stocks on nil-UUID-coalesced keys (NULL matches NULL, as the old tuple dict did, and the join stays a hash join),
the comparison and both totals (window functions) happen in SQL, only the first 200 differing rows are fetched. Response shape is
unchanged (stock_rows, differences[200 max: stock_id, on_hand, ledger, difference], difference_count, balanced).
Only intended difference: the capped list is now the 200 lowest stock ids (deterministic) instead of 200 in heap order.
Known string edge: a key whose ledger sum is exactly 0.000 now prints "0.000" where the old `or Decimal(0)` printed "0"; value identical.
Index/migration: none added. The query must read every movement row once (full aggregate); no index lets it skip that and
EXPLAIN shows the cost is scan+sort+aggregate. No Alembic migration, so no upgrade run was needed.

## Numbers (disposable DB r23_16_perf from m62_tmpl on m49-gate-pg, seed.sql: 150,000 stocks, 600,000 movements, 22,700 differences; dropped afterwards)
Python-side timing (bench_reconcile_stock.py, 1 cold + 5 warm runs each, busy shared host):
- before: cold 14.2 s, warm median 8.9 s (7.5-9.9 s) -> bench_before_after.txt
- intermediate try, two ledger joins: warm median 4.7 s (bench_intermediate_two_ledger_join.txt, explain_after.txt, 5.3 s sort/merge plan with disk sorts)
- after (final): cold 1.2 s, warm median 1.2 s (1.1-1.5 s); EXPLAIN ANALYZE execution 1.97 s -> explain_after_v2.txt (hash join, one aggregate)
- Output equality on that data: same stock_rows 150000, difference_count 22700, balanced flag; all 200 listed rows identical to the old uncapped rows.
  (bench_before_after.txt)

## Tests
- New DB tests in backend/tests/test_m50_s01_t009_common_data_sync.py: `test_r23_16_reconcile_stock_numbers_equal_the_legacy_python_comparison`
  (embeds the old algorithm; NULL lot/lot/material keys, receipts only, issues only, transfers, duplicate stock rows, ledger keys
  without stock, balanced end state) and `..._caps_the_list_at_200_but_counts_all` (230 differences).
- db_tests_after.txt + db_run/: gate runner (disposable DBs from m62_tmpl) for the touched-module files t009, m45 data_sync, t010, t013, job_claims, authz_db.
- no_db_touched_modules.txt: no-DB pytest of every test file referencing m50_sync/data_sync/load_driver.

Reproduce: `python bench_reconcile_stock.py <db> 5` from backend/ after loading seed.sql into a DB created from m62_tmpl.
