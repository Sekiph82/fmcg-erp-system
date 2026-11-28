# Performance budgets (M52.S01.T001)

Status: **budgets fixed before the first measurement** (committed with the harness in `backend/perf/`; measured results are
in `coordination/milestones/M52/perf/`). A budget is changed only by an owner/engineering-rubric decision recorded here with
a date, never edited to fit a result.

## Scope and honesty rules

- Budgets apply to the **local reference rig**: one `uvicorn` worker (single Python process), PostgreSQL 16 in a local
  container, 16 logical cores / 16 GB RAM Windows 11 host that also runs the load driver. They are **not** production
  throughput claims. Production sizing is an extrapolation recorded separately in the run report (worker count x per-worker
  figure), never stated as measured.
- Synthetic data only (POVU home/personal-care/cleaning SKUs, `example.com` / `povu-demo.test` addresses).
- Closed-loop users: each virtual user issues one request, waits for the response, then thinks 0.3-1.0 s.
- Latency is measured client-side (httpx, localhost) from request start to full body received; p50/p95/p99 are computed per
  endpoint class over the steady-state window (warm-up excluded). Errors = transport failures + HTTP 5xx + 429/timeouts + any
  non-expected 4xx; counted against the error budget.

## Owner decision 2026-11-29: development-machine threshold, server measurement mandatory before go-live

- **For the shared development machine** (app, Postgres and the load driver on one 16-thread host), the owner approves this acceptance threshold for M52: **25 concurrent users, p95 ≤ 1.5 s for every endpoint class except reports (≤ 2.5 s), and 0 errors.**
- **The production budgets below stay the target.** They **must be measured on the real production-class server**, with the load driver on a separate host, **before go-live** (TASKS.md M47.S02.T011). Go-live is blocked until that evidence exists or the owner accepts a documented exception.

## Budgets per endpoint class (production target)

Seed volume for the budgets (T001 target): 100k contacts, 25k customers, 250k orders (+500k lines) and 250k invoices,
500k stock movements + 500k web events (1m events), 50k CRM records / 500k CRM activities, 10k jobs.

| Class | Examples | p50 | p95 | p99 | Error budget |
|---|---|---|---|---|---|
| Auth | `POST /auth/login` (bcrypt) | 500 ms | 1.2 s | 2 s | 0.1 % |
| Paged list / lookup | sales orders, invoices, customers, inventory stock/movements (limit <= 100) | 150 ms | 500 ms | 1 s | 0.1 % |
| CRM list / pipeline | `/crm/records`, `/crm/leads`, `/crm/activities`, `/crm-contacts` | 200 ms | 600 ms | 1.2 s | 0.1 % |
| Search | `/search/?q=`, `/crm-contacts?q=` | 300 ms | 800 ms | 1.5 s | 0.1 % |
| Warehouse / stock | `/inventory/stock/summary`, `/inventory/valuation`, `/inventory/aging`, WMS reports | 400 ms | 1.2 s | 2.5 s | 0.5 % |
| Dashboard / aggregate | `/dashboard/summary`, `/analytics/*`, `/crm/dashboard`, `/crm/forecast` | 500 ms | 1.5 s | 3 s | 0.5 % |
| Report | `/sales/reports/*`, `/finance/reports/*`, `/crm/reports/*`, `/web-analytics/summary` | 800 ms | 2.5 s | 5 s | 0.5 % |
| Sync overview | `/data-sync`, `/data-sync/reconcile/*` | 400 ms | 1.5 s | 3 s | 0.5 % |
| Write (single row) | `POST /crm-contacts` | 250 ms | 800 ms | 1.5 s | 0.1 % |

Concurrency tiers (latency budgets above hold at the **nominal** tier; the other tiers scale them):

| Tier | Virtual users | Latency budget | Error budget |
|---|---|---|---|
| Nominal | 25 | x1 | per class |
| Peak | 100 | x2.5 | per class |
| Stress | 250 | none (find the knee); report only | <= 5 % errors, **no process crash, no data corruption** |
| Recovery | back to 25 after stress | back within x1.5 of nominal p95 within 60 s | per class |

## Other budgets

- No unbounded list: every list endpoint exercised by the harness takes `limit`/`skip` or has a hard `LIMIT`; a list that
  returns more than 1000 rows per request is a defect (T005 tracks them).
- Data integrity after every run: row counts and sums equal the seed manifest plus the exact count of successful writes
  reported by the driver; no orphaned foreign keys; no duplicate natural keys (`perf/integrity_check.py`).
- Backend process memory: no unbounded growth between the nominal and recovery phases (RSS delta <= 25 %).
- DB: no query in the harness mix with a plan that sequentially scans a table > 100k rows on the hot path after T005
  (before-state recorded in `QUERY_TUNING.md`).

## Measured against these budgets (2026-11-27)

Full results, run-by-run tables and verdicts: `coordination/milestones/M52/perf/RESULTS.md`; query plans and fixes: `coordination/milestones/M52/perf/QUERY_TUNING.md`.
Summary on the reference rig: error budget at nominal met after the pool fix, **latency budgets not met under load on one worker** (p95 1.9-3.7 s at 25 users; the single
process is CPU-bound at about 12-13 requests/s), stress error budget not met (15% timeouts at 250 users), recovery and data integrity met. The budgets above were not changed to fit these results.

## How to reproduce

```
docker exec m49-gate-pg psql -U postgres -c "create database m52_perf template m51_tmpl"
python backend/perf/seed_synthetic.py --dsn postgresql://postgres@127.0.0.1:25432/m52_perf --scale 1.0 --manifest seed_manifest.json
cd backend && alembic upgrade head          # DATABASE_URL pointing at m52_perf (adds the T005 indexes)
# start the backend on 127.0.0.1:8252 against that DB: PROVIDER_EGRESS=local, SEED_INITIAL_ADMIN=true, INITIAL_ADMIN_USERNAME=m52admin, INITIAL_ADMIN_PASSWORD=<test value>
M52_TOKEN=$(PYTHONPATH=. python perf/mint_token.py m52admin)    # refuses any DB whose name is not m52_*; superusers must enrol TOTP on real login
python perf/load_driver.py --user m52admin --phases nominal,peak,stress,recovery --duration 45 --out run.json [--include-heavy] [--users nominal=10,...]
python perf/integrity_check.py --dsn ... --manifest seed_manifest.json --writes <successful writes from the run files>
python perf/explain_runner.py --dsn ... --out explain.json     # EXPLAIN (ANALYZE, BUFFERS) of the hot-path queries
python perf/report.py run.json > report.md
docker exec m49-gate-pg psql -U postgres -c "drop database m52_perf"
```
