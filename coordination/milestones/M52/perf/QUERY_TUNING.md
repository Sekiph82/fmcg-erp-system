# M52.S01.T005 - DB index and query optimization (measured)

Data set: T001 synthetic scale in disposable DB `m52_perf` (PostgreSQL 16.14 in container `m49-gate-pg`, `shared_buffers=128MB`,
default `work_mem`): 100,000 contacts, 25,002 customers, 250,000 orders (+500,000 lines), 250,000 invoices, 500,000 stock
movements, 500,000 web events, 50,000 CRM records, 500,000 CRM activities, 10,000 agent jobs
(`seed_manifest.json`). Plans: `explain_before.json` (migration 0083 downgraded) and `explain_after.json` (0083 applied);
reproduce with `backend/perf/explain_runner.py`. Each query = best of 3 warm runs of `EXPLAIN (ANALYZE, BUFFERS)`.

## 1. Indexes added - migration `20261202_0083_m52_indexes.py` (`CREATE INDEX IF NOT EXISTS`; downgrade drops only these)

Build time for all indexes on the full data set: about 8 s total; size about 62 MB (includes the 0082 indexes).

| Query / endpoint | before (ms) | after (ms) | Index | Plan change |
|---|---|---|---|---|
| CRM records newest first `GET /crm/records` | 12.12 | 0.12 | `ix_m52_crm_records_created` | Seq Scan 50k + top-N sort -> index scan |
| CRM open leads `GET /crm/leads?status=OPEN` | 11.77 | 0.11 | `ix_m52_crm_records_type_status_created` (also `..._status_created`) | Seq Scan -> index scan |
| CRM activities global list `GET /crm/activities` | 28.49 | 0.09 | `ix_m52_crm_activities_due` | Parallel Seq Scan 500k + sort -> index scan |
| CRM activities of one record (timeline/360) | 20.23 | 0.26 | `ix_m52_crm_activities_record_due` | Seq Scan 500k (no index on `crm_record_id`) -> index |
| Overdue planned activities (CRM dashboard) | 26.97 | 0.06 | `ix_m52_crm_activities_result_due` | Seq Scan -> index |
| Contacts list `GET /crm-contacts` | 16.95 | 0.06 | `ix_m52_crm_contacts_name` | Seq Scan 100k + sort -> index scan |
| Contacts search `?q=` (3-column ILIKE) | 133.55 | 46.04 | `ix_m52_trgm_contacts_{name,email,phone}` (pg_trgm GIN) | Seq Scan -> BitmapOr; the term `Contact 4` matches 11% of rows, so the result set dominates; selective terms are sub-millisecond |
| Global search customers / order no / invoice no | 6.87 / 121.06 / 118.64 | 1.32 / 0.51 / 0.57 | `ix_m52_trgm_customers_name`, `..._so_order_no`, `..._invoices_invoice_no` | Seq Scan -> trigram bitmap scan |
| Sales orders newest first | 0.74 | 0.06 | `ix_m52_so_date_created` | index matches both ORDER BY keys |
| Invoices by due date `GET /sales/invoices/` | 22.11 | 0.07 | `ix_m52_invoices_due_date` | Seq Scan 250k + sort -> index |
| Invoices of one customer | 15.66 | 0.22 | `ix_m52_invoices_customer` | Seq Scan -> index (FK had no index) |
| Receivables first page (500 rows, new pagination) | 31.01 | 0.84 | `ix_m52_invoices_status_due` | sort of 125k open invoices -> ordered index scan |
| Stock lookup by product | 0.24 | 0.08 | `ix_m52_stocks_product` | Seq Scan -> index (table only 3.2k rows here; matters with lots/locations) |
| `invoices.so_id` | not measured | not measured | `ix_m52_invoices_so` | FK without an index: guards the join in reconcile and SO deletes; kept as a standard FK index |

Not helped by an index (measured, left alone): the stock-ledger aggregate for `GET /data-sync/reconcile/stock` (219 -> 186 ms; a covering index
`(destination_warehouse_id, product_id, material_id, lot_id) INCLUDE (quantity)` gave 104 ms single-threaded but doubles write cost on the
hottest table, so it was NOT added; a running-balance table is the real fix beyond roughly 5M movements); `GET /analytics/sales` average order value (112 -> 106 ms,
correlated sub-select over `so_lines` per order; a stored order total column would fix it and is a schema decision); web events (73-83 ms,
now only one of several queries, see 2c). Warehouse `inventory/stock`, `inventory/movements` paths were already served by
`ix_stock_movements_accounting_scan` / `ix_stock_mov_product_id` at 500k movements, so **no movement index was added**
(three candidate indexes were built, showed no plan change and were dropped before the final migration).
`finance: open receivables` unbounded query: 93.75 -> 116.76 ms with the new index (the planner follows the index for 125k rows); the endpoint is now
paginated so this query shape no longer runs (see 2a).

## 2. Code-level fixes (N+1 and unbounded queries)

Measured on the same data through the running API, single request, warm (`baseline_sweep.txt` before, `after_sweep.txt` after):

| Path | Defect | Fix | Before | After |
|---|---|---|---|---|
| a. `GET /finance/reports/receivables` | unbounded: every open invoice (125k rows, 20.8 MB JSON) + eager `so` load | `skip`/`limit` (default 500, max 5000), drop unused `selectinload(Invoice.so)` | 22.6 s, 20.8 MB | 0.12 s, 61 KB |
| b. `GET /inventory/valuation` | N+1: one cost-layer query per stock row (3,200 stocks) | two grouped queries (per product, per material) and a dict lookup | 10.0 s | 0.38 s |
| c. `GET /data-sync/reconcile/invoices` | N+1: 2 queries per invoice (250k invoices) and unbounded Python loop; did not finish in 60 s (twice) | one count + one set-based query that returns only invoices with a problem (journal totals aggregated server-side) | >60 s (timeout) | 2.1 s |
| d. `GET /web-analytics/summary` | loads up to 200,000 raw events into Python, counts there; silently capped at 200k | SQL aggregates (distinct counts, group by, `DISTINCT ON` first touch) | 1.5 s | 0.5 s |
| e. `GET /crm/dashboard` and `/crm/forecast` | fetch every open record to multiply/bucket in Python | `sum(rev*prob/100)` and `GROUP BY to_char(date,'YYYY-MM')` in SQL | 385 ms | 240 ms (forecast is trivially small on seed data because close dates are null) |
| f. **DB connection pool deadlock** (`core/deps.py` `get_current_user`) | every request holds an auth-session connection for the whole request and then needs a second one in `get_db`; pool = 5 + 10 overflow, so ~15 concurrent requests exhaust it and every request waits for `pool_timeout` (30 s) -> 100% timeouts. Run 0 below: 25 users, 0 successful requests | `await db.commit()` right after auth completes, which returns the connection to the pool (loaded attributes survive, `expire_on_commit=False`; the session writes nothing here) | 25 users: 100% errors (`ReadTimeout`) with default pool | 25 users: 0 errors with default pool; 100 users: 5 errors; 250 users: degraded, recovers |

Existing list endpoints (`/sales/orders|invoices|customers`, `/crm/*`, `/inventory/*`) already take `limit`/`skip` and already use `selectinload`
for related rows; no N+1 found there. Unbounded and still open (documented, not changed): `inventory/valuation` returns one row per stock line
(3,200 rows, 1.3 MB) because it is a total-bearing report; `data-sync/reconcile/stock` loads all `stocks` rows (3.2k here);
`web-analytics/funnel` still walks up to 200k events in Python (`_events`, existing ponytail note).

## 3. Per-request CPU (superseded by the timed breakdown in RESULTS.md, follow-up section)

The first guess (permission loading) was wrong: measured, route matching over 3,179 routes was the dominant cost (70-90% of a trivial request). It is now memoised
(`app/core/route_cache.py`), together with a single-pass JSON encoder and GZip level 5; mix CPU per request fell from 53.0 to 32.1 ms. Details, before/after and verdicts: RESULTS.md.

## 4. Load results before/after

See `RESULTS.md` in this folder (runs 0-4, tables per phase) and `docs/PERFORMANCE_BUDGETS.md`.
