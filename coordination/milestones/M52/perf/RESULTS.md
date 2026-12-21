# M52.S01.T001 - Synthetic load and performance benchmark: measured results

All numbers below were measured on 2026-11-27 on the local rig; nothing is extrapolated or estimated. Budgets (set before measuring):
`docs/PERFORMANCE_BUDGETS.md`. Harness: `backend/perf/` (`seed_synthetic.py`, `load_driver.py`, `integrity_check.py`, `explain_runner.py`, `sweep.py`,
`mint_token.py`, `report.py`). Query-level work and the code fixes: `QUERY_TUNING.md`.

## Rig (actual limits)

- Windows 11 host, 16 logical CPUs, 16.9 GB RAM (host RAM was already 78-90% used by other processes during the runs; Docker limit 7.6 GB).
- Backend: one `uvicorn` process (FastAPI 0.139.2, Starlette 1.3.1, Python 3.12), `PROVIDER_EGRESS=local`, DB pool 5+10 unless stated.
- PostgreSQL 16.14 in container `m49-gate-pg` (`shared_buffers=128MB`, default `work_mem`, `max_connections=100`; container config was not changed), disposable DB `m52_perf`.
- Load driver (httpx asyncio) ran on the same host, so CPU is shared with the backend and PostgreSQL. 25/100/250 virtual users, closed loop, 0.3-1.0 s think time,
  8 s warm-up excluded, 45 s measured per phase (40 s in run 1). Auth by cookie with a token minted for the disposable DB admin (`mint_token.py`), because superusers must
  enrol TOTP on a real login; login latency was therefore not part of the mix.
- Phases are short (45 s). They show saturation behaviour and relative changes, not long-run soak behaviour.

## Data actually generated (full T001 target scale reached, no scale-down)

100,000 contacts; 25,002 customers; 250,000 sales orders (+500,000 order lines); 250,000 invoices; 500,000 stock movements + 500,000 web events (= 1,000,000 events);
50,000 CRM records + 500,000 CRM activities; 10,000 agent jobs; 401 POVU SKUs x 8 warehouses (3,200 stock rows). Set-based `INSERT ... SELECT generate_series`
in 276 s (`seed_manifest.json`); database size 1,009 MB. Synthetic POVU home-care/personal-care/cleaning names only (dish liquid, laundry detergent, bar soap, hand wash,
body lotion, bleach, floor cleaner, fabric softener); `example.com` / `povu-demo.test` addresses.

## Runs

| Run | What | Result in one line |
|---|---|---|
| 0 `run_0_as_shipped_default_pool` | code as shipped, default pool (5+10) | **100% errors even at 25 users**: pool deadlock (see finding 1); every request waited the 30 s client timeout |
| 1 `run_1_before_tuning_pool80` | same code, pool raised to 40+40 by env to get past the deadlock; no index/query changes | 25 users: 10.9 req/s, 0 errors, p95 2.2-4.2 s; 100 users: 10.7 req/s, p95 15-19 s |
| 2 `run_2_after_tuning_default_pool` | after T005 (indexes, N+1 fixes, pool fix), default pool, **heavy endpoints included** (valuation, receivables, reconcile/invoices) | no deadlock; 25 users 8.5 req/s, 0 errors; stress 224 errors / 724; recovery 0 errors |
| 3 `run_3_after_tuning_noheavy` | same, heavy endpoints excluded (apples-to-apples with run 1) | 25 users 12.7 req/s (+17% vs run 1), 0 errors; 100 users 14.8 req/s, 1 error; stress 130 errors / 865; recovery 0 errors |
| 4 `run_4_after_tuning_4workers` | as run 3 but `uvicorn --workers 4` (resource columns sample only one worker process) | 25 users 20.7 req/s (+63% vs run 3), 1 error; 100 users 12.7 req/s with 59 client timeouts; stress 30.1 req/s, 18 errors; recovery 25 timeouts draining the stress backlog |

## Findings

1. **Connection-pool deadlock (fixed, `core/deps.py`)**: each request opened an auth session that stayed open for the whole request and then a second `get_db` session. With
   a 15-connection pool, about 15 concurrent requests all held one connection while waiting for a second, so the application stalled until `pool_timeout` (30 s). Run 0 shows 0 successful
   requests with 25 users. Fix: end the auth transaction as soon as authentication is done (`await db.commit()`), measured in runs 2-4 (no stall).
2. **Single-process CPU ceiling**: one worker saturates one core at about 11-13 requests/s for this mix (backend CPU 100% in every phase) while PostgreSQL used 1-3 cores. A profile of one authenticated
   list request shows about 69 ms wall in-process, of which a large share is FastAPI route matching over 3,179 routes plus loading the user with 483 permissions; the SQL is a few ms. This, not the database, is
   what bounds the numbers above. Four workers gave 1.6x at 25 users on this shared host; at 100 users they timed out more (queues plus DB connections shared with the driver and PostgreSQL on the same box).
3. **Unbounded/N+1 endpoints (fixed)**: `/finance/reports/receivables` (22.6 s, 20.8 MB), `/inventory/valuation` (10.0 s), `/data-sync/reconcile/invoices` (> 60 s, did not finish), `/web-analytics/summary` (1.5 s). See `QUERY_TUNING.md`.
4. **Memory**: backend RSS 750-940 MB per worker at this data size, flat across phases (no unbounded growth between nominal and recovery: run 3 nominal max vs recovery max within 5%).

## Budget verdicts (honest)

- **Latency budgets are NOT met under load on one worker.** At the nominal tier (25 users) measured p95 is 1.9-3.7 s per class against 0.5-2.5 s budgets (tables below show class by class, mostly FAIL).
  Unloaded single-request latencies (`after_sweep.txt`, warm) do meet the budget for list, CRM, search, warehouse, dashboard summary, sales/CRM reports and data-sync overview, and miss it for
  `/analytics/sales` (1.0 s vs 0.5 s p50), `/data-sync/reconcile/stock` (0.5 s vs 0.4 s) and `/data-sync/reconcile/invoices` (2.1 s vs 0.4 s).
- **Error budget at nominal: met** after the pool fix (0 errors in runs 2 and 3). **Stress error budget (<= 5%) is NOT met**: 15% (run 3) and 31% (run 2) of requests time out at 250 users on one worker.
- **Recovery: met** on a single worker: after stress, 25 users returned to the same p95 as before (run 3: 2.34 s vs 2.06 s, within x1.5) with 0 errors in the 45 s window. With 4 workers the first 45 s of recovery still drained a backlog (25 timeouts).
- **No process crash, no data corruption**: `integrity_check.py` after all five runs: 28/28 checks passed (seed counts and sums unchanged; no orphan keys, no duplicate order/invoice/contact keys,
  no negative stock; the 339 successful writes the driver saw are all present, 345 tagged rows exist because 6 requests timed out client-side but were still committed). `integrity_after_all_runs.json`.
- Nothing here is a production throughput claim; the measured sustainable load of this laptop-class rig is roughly 12-13 requests/s per worker for this mix and 20 requests/s with four workers.
  Production sizing would be (workers x per-worker figure) on dedicated hardware, to be measured the same way before any SLA is quoted.

## Per-phase tables (generated by `perf/report.py`)

### run_0_as_shipped_default_pool.json  (2026-11-27 00:52:41, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 50 | 1.2 | 50 | 27.6% | 752.7 | 30.4% | 81.1% |
| peak | 100 | 200 | 5.0 | 200 | 65.1% | 795.8 | 33.3% | 85.0% |
| stress | 250 | 500 | 12.5 | 500 | 85.4% | 860.8 | 35.1% | 83.5% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 11 | 11 (100.00%) | None | None | None | 150/500/1000 | - |
| crm | 11 | 11 (100.00%) | None | None | None | 200/600/1200 | - |
| search | 7 | 7 (100.00%) | None | None | None | 300/800/1500 | - |
| warehouse | 8 | 8 (100.00%) | None | None | None | 400/1200/2500 | - |
| dashboard | 7 | 7 (100.00%) | None | None | None | 500/1500/3000 | - |
| report | 2 | 2 (100.00%) | None | None | None | 800/2500/5000 | - |
| sync | 2 | 2 (100.00%) | None | None | None | 400/1500/3000 | - |
| write | 2 | 2 (100.00%) | None | None | None | 250/800/1500 | - |

error breakdown: `{"list|GET /sales/orders/|ReadTimeout": 6, "warehouse|GET /inventory/stock|ReadTimeout": 6, "search|GET /crm-contacts|ReadTimeout": 4, "crm|GET /crm/records|ReadTimeout": 4, "list|GET /sales/invoices/|ReadTimeout": 3, "crm|GET /crm/activities|ReadTimeout": 3}`

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 46 | 46 (100.00%) | None | None | None | 375/1250/2500 | - |
| crm | 37 | 37 (100.00%) | None | None | None | 500/1500/3000 | - |
| search | 19 | 19 (100.00%) | None | None | None | 750/2000/3750 | - |
| warehouse | 39 | 39 (100.00%) | None | None | None | 1000/3000/6250 | - |
| dashboard | 30 | 30 (100.00%) | None | None | None | 1250/3750/7500 | - |
| report | 11 | 11 (100.00%) | None | None | None | 2000/6250/12500 | - |
| sync | 11 | 11 (100.00%) | None | None | None | 1000/3750/7500 | - |
| write | 7 | 7 (100.00%) | None | None | None | 625/2000/3750 | - |

error breakdown: `{"warehouse|GET /inventory/stock|ReadTimeout": 23, "list|GET /sales/orders/|ReadTimeout": 20, "list|GET /sales/invoices/|ReadTimeout": 17, "crm|GET /crm/records|ReadTimeout": 13, "search|GET /crm-contacts|ReadTimeout": 12, "dashboard|GET /dashboard/summary|ReadTimeout": 10}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 112 | 112 (100.00%) | None | None | None | - | - |
| crm | 124 | 124 (100.00%) | None | None | None | - | - |
| search | 60 | 60 (100.00%) | None | None | None | - | - |
| warehouse | 69 | 69 (100.00%) | None | None | None | - | - |
| dashboard | 66 | 66 (100.00%) | None | None | None | - | - |
| report | 44 | 44 (100.00%) | None | None | None | - | - |
| sync | 16 | 16 (100.00%) | None | None | None | - | - |
| write | 9 | 9 (100.00%) | None | None | None | - | - |

error breakdown: `{"list|GET /sales/orders/|ReadTimeout": 49, "crm|GET /crm/records|ReadTimeout": 48, "search|GET /search/|ReadTimeout": 37, "list|GET /sales/customers/|ReadTimeout": 32, "list|GET /sales/invoices/|ReadTimeout": 31, "dashboard|GET /dashboard/summary|ReadTimeout": 31}`

### run_1_before_tuning_pool80.json  (2026-11-27 00:57:29, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 435 | 10.9 | 0 | 100.0% | 863.6 | 41.1% | 78.6% |
| peak | 100 | 428 | 10.7 | 0 | 100.0% | 942.9 | 51.5% | 89.5% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 94 | 0 (0.00%) | 1651.8 | 3422.7 | 3975.2 | 150/500/1000 | FAIL p50,p95,p99 |
| crm | 89 | 0 (0.00%) | 1364.5 | 2237.6 | 3250.3 | 200/600/1200 | FAIL p50,p95,p99 |
| search | 42 | 0 (0.00%) | 1727.3 | 2575.6 | 3492.0 | 300/800/1500 | FAIL p50,p95,p99 |
| warehouse | 72 | 0 (0.00%) | 1454.3 | 2415.9 | 3441.3 | 400/1200/2500 | FAIL p50,p95,p99 |
| dashboard | 67 | 0 (0.00%) | 2636.3 | 4240.0 | 4983.0 | 500/1500/3000 | FAIL p50,p95,p99 |
| report | 32 | 0 (0.00%) | 2336.9 | 4108.4 | 4572.9 | 800/2500/5000 | FAIL p50,p95 |
| sync | 20 | 0 (0.00%) | 1985.8 | 3025.3 | 3371.2 | 400/1500/3000 | FAIL p50,p95,p99 |
| write | 19 | 0 (0.00%) | 1839.2 | 2264.5 | 2322.3 | 250/800/1500 | FAIL p50,p95,p99 |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 90 | 0 (0.00%) | 9726.0 | 16389.8 | 19320.3 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 96 | 0 (0.00%) | 9341.4 | 16176.9 | 17768.6 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 58 | 0 (0.00%) | 9734.0 | 15613.9 | 17905.1 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 71 | 0 (0.00%) | 9330.1 | 18991.9 | 20474.6 | 1000/3000/6250 | FAIL p50,p95,p99 |
| dashboard | 53 | 0 (0.00%) | 11151.0 | 16208.0 | 21053.4 | 1250/3750/7500 | FAIL p50,p95,p99 |
| report | 29 | 0 (0.00%) | 11421.5 | 18172.2 | 18962.7 | 2000/6250/12500 | FAIL p50,p95,p99 |
| sync | 14 | 0 (0.00%) | 10781.6 | 15899.8 | 23076.3 | 1000/3750/7500 | FAIL p50,p95,p99 |
| write | 17 | 0 (0.00%) | 10488.7 | 16644.9 | 22463.2 | 625/2000/3750 | FAIL p50,p95,p99 |

### run_2_after_tuning_default_pool.json  (2026-11-27 01:06:43, host 16 logical CPUs / 16.9 GB, heavy endpoints included)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 382 | 8.5 | 0 | 99.7% | 963.2 | 44.9% | 89.2% |
| peak | 100 | 613 | 13.6 | 5 | 100.0% | 967.2 | 42.3% | 88.9% |
| stress | 250 | 724 | 16.1 | 224 | 100.0% | 1069.2 | 43.9% | 91.8% |
| recovery | 25 | 504 | 11.2 | 0 | 100.0% | 970.1 | 40.7% | 91.0% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 93 | 0 (0.00%) | 1818.4 | 3958.3 | 4771.5 | 150/500/1000 | FAIL p50,p95,p99 |
| crm | 88 | 0 (0.00%) | 2080.7 | 4791.8 | 5210.2 | 200/600/1200 | FAIL p50,p95,p99 |
| search | 37 | 0 (0.00%) | 2273.0 | 4681.0 | 6454.4 | 300/800/1500 | FAIL p50,p95,p99 |
| warehouse | 58 | 0 (0.00%) | 2002.3 | 4432.1 | 4793.3 | 400/1200/2500 | FAIL p50,p95,p99 |
| dashboard | 48 | 0 (0.00%) | 3043.1 | 6354.6 | 7662.4 | 500/1500/3000 | FAIL p50,p95,p99 |
| report | 32 | 0 (0.00%) | 2130.5 | 4690.1 | 5813.2 | 800/2500/5000 | FAIL p50,p95,p99 |
| sync | 18 | 0 (0.00%) | 5021.2 | 11031.9 | 11133.0 | 400/1500/3000 | FAIL p50,p95,p99 |
| write | 8 | 0 (0.00%) | 2460.2 | 4121.4 | 4121.4 | 250/800/1500 | FAIL p50,p95,p99 |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 132 | 0 (0.00%) | 8273.6 | 18415.5 | 26910.3 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 132 | 2 (1.52%) | 6240.5 | 15239.6 | 22625.8 | 500/1500/3000 | FAIL p50,p95,p99,errors |
| search | 56 | 0 (0.00%) | 7895.4 | 15079.8 | 19136.6 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 113 | 3 (2.66%) | 6711.9 | 18318.0 | 22331.4 | 1000/3000/6250 | FAIL p50,p95,p99,errors |
| dashboard | 87 | 0 (0.00%) | 9224.5 | 20418.3 | 23947.4 | 1250/3750/7500 | FAIL p50,p95,p99 |
| report | 47 | 0 (0.00%) | 8817.8 | 19937.5 | 26572.8 | 2000/6250/12500 | FAIL p50,p95,p99 |
| sync | 25 | 0 (0.00%) | 7680.7 | 18100.4 | 19413.4 | 1000/3750/7500 | FAIL p50,p95,p99 |
| write | 21 | 0 (0.00%) | 5626.3 | 13777.4 | 21265.5 | 625/2000/3750 | FAIL p50,p95,p99 |

error breakdown: `{"warehouse|GET /inventory/movements|ReadTimeout": 3, "crm|GET /crm/leads|ReadTimeout": 1, "crm|GET /crm-contacts|ReadTimeout": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 160 | 57 (35.62%) | 19184.9 | 27564.1 | 29337.8 | - | - |
| crm | 163 | 45 (27.61%) | 15517.6 | 28023.2 | 29460.4 | - | - |
| search | 78 | 20 (25.64%) | 16666.2 | 25915.6 | 28302.9 | - | - |
| warehouse | 121 | 37 (30.58%) | 13699.3 | 27934.7 | 29203.4 | - | - |
| dashboard | 94 | 31 (32.98%) | 14419.4 | 28420.2 | 29282.5 | - | - |
| report | 55 | 19 (34.54%) | 14473.5 | 22394.5 | 28022.4 | - | - |
| sync | 26 | 6 (23.08%) | 21269.6 | 27703.2 | 29099.7 | - | - |
| write | 27 | 9 (33.33%) | 16209.5 | 25756.4 | 26294.7 | - | - |

error breakdown: `{"list|GET /sales/orders/|ReadTimeout": 29, "crm|GET /crm/records|ReadTimeout": 15, "list|GET /sales/invoices/|ReadTimeout": 15, "search|GET /search/|ReadTimeout": 13, "list|GET /sales/customers/|ReadTimeout": 13, "dashboard|GET /dashboard/summary|ReadTimeout": 12}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 108 | 0 (0.00%) | 1337.6 | 3322.5 | 3622.3 | 225/750/1500 | FAIL p50,p95,p99 |
| crm | 112 | 0 (0.00%) | 1363.2 | 3054.9 | 3172.1 | 300/900/1800 | FAIL p50,p95,p99 |
| search | 57 | 0 (0.00%) | 1349.2 | 2856.2 | 3341.2 | 450/1200/2250 | FAIL p50,p95,p99 |
| warehouse | 101 | 0 (0.00%) | 1258.0 | 3068.7 | 3292.8 | 600/1800/3750 | FAIL p50,p95 |
| dashboard | 53 | 0 (0.00%) | 2610.2 | 4501.2 | 5016.9 | 750/2250/4500 | FAIL p50,p95,p99 |
| report | 48 | 0 (0.00%) | 1605.9 | 2883.0 | 3910.6 | 1200/3750/7500 | FAIL p50 |
| sync | 15 | 0 (0.00%) | 1762.8 | 6958.7 | 7587.7 | 600/2250/4500 | FAIL p50,p95,p99 |
| write | 10 | 0 (0.00%) | 1479.8 | 2183.4 | 2183.4 | 375/1200/2250 | FAIL p50,p95 |

### run_3_after_tuning_noheavy.json  (2026-11-27 01:13:31, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 570 | 12.7 | 0 | 100.0% | 761.3 | 55.0% | 86.7% |
| peak | 100 | 665 | 14.8 | 1 | 100.0% | 802.6 | 62.9% | 86.6% |
| stress | 250 | 865 | 19.2 | 130 | 100.0% | 878.8 | 51.7% | 87.8% |
| recovery | 25 | 542 | 12.0 | 0 | 100.0% | 795.7 | 51.6% | 90.3% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 124 | 0 (0.00%) | 1204.0 | 2059.2 | 2438.4 | 150/500/1000 | FAIL p50,p95,p99 |
| crm | 117 | 0 (0.00%) | 1020.3 | 2070.8 | 2324.0 | 200/600/1200 | FAIL p50,p95,p99 |
| search | 60 | 0 (0.00%) | 1202.8 | 2122.1 | 2277.2 | 300/800/1500 | FAIL p50,p95,p99 |
| warehouse | 86 | 0 (0.00%) | 1057.9 | 1928.8 | 2252.0 | 400/1200/2500 | FAIL p50,p95 |
| dashboard | 90 | 0 (0.00%) | 2307.3 | 3734.2 | 3799.4 | 500/1500/3000 | FAIL p50,p95,p99 |
| report | 40 | 0 (0.00%) | 1198.6 | 2749.1 | 2775.8 | 800/2500/5000 | FAIL p50,p95 |
| sync | 30 | 0 (0.00%) | 1115.1 | 2943.8 | 3023.5 | 400/1500/3000 | FAIL p50,p95,p99 |
| write | 23 | 0 (0.00%) | 933.8 | 2172.9 | 2196.1 | 250/800/1500 | FAIL p50,p95,p99 |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 158 | 0 (0.00%) | 5792.7 | 14824.7 | 20919.7 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 173 | 0 (0.00%) | 5408.5 | 13904.4 | 19153.5 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 66 | 0 (0.00%) | 5594.6 | 16214.7 | 18473.5 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 95 | 0 (0.00%) | 7017.5 | 14704.4 | 19857.7 | 1000/3000/6250 | FAIL p50,p95,p99 |
| dashboard | 92 | 1 (1.09%) | 7970.6 | 18920.2 | 22216.6 | 1250/3750/7500 | FAIL p50,p95,p99,errors |
| report | 47 | 0 (0.00%) | 4544.7 | 16783.9 | 28626.2 | 2000/6250/12500 | FAIL p50,p95,p99 |
| sync | 16 | 0 (0.00%) | 5936.4 | 15373.5 | 15557.0 | 1000/3750/7500 | FAIL p50,p95,p99 |
| write | 18 | 0 (0.00%) | 8295.5 | 14857.7 | 26857.1 | 625/2000/3750 | FAIL p50,p95,p99 |

error breakdown: `{"dashboard|GET /dashboard/summary|ReadTimeout": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 186 | 29 (15.59%) | 13078.2 | 26485.9 | 29337.1 | - | - |
| crm | 235 | 36 (15.32%) | 13294.9 | 25485.1 | 28330.7 | - | - |
| search | 85 | 11 (12.94%) | 13673.9 | 26453.3 | 29805.8 | - | - |
| warehouse | 141 | 18 (12.77%) | 13800.1 | 26200.3 | 27749.1 | - | - |
| dashboard | 115 | 20 (17.39%) | 11007.6 | 26772.2 | 30200.2 | - | - |
| report | 44 | 7 (15.91%) | 13861.1 | 28323.9 | 30027.4 | - | - |
| sync | 26 | 6 (23.08%) | 13952.6 | 26970.5 | 27832.6 | - | - |
| write | 33 | 3 (9.09%) | 11866.1 | 30251.4 | 30261.7 | - | - |

error breakdown: `{"list|GET /sales/orders/|ReadTimeout": 13, "crm|GET /crm-contacts|ReadTimeout": 10, "list|GET /sales/invoices/|ReadTimeout": 10, "crm|GET /crm/records|ReadTimeout": 9, "crm|GET /crm/leads|ReadTimeout": 9, "crm|GET /crm/activities|ReadTimeout": 8}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 121 | 0 (0.00%) | 1214.0 | 2337.2 | 2737.4 | 225/750/1500 | FAIL p50,p95,p99 |
| crm | 130 | 0 (0.00%) | 1046.4 | 2053.2 | 2348.0 | 300/900/1800 | FAIL p50,p95,p99 |
| search | 45 | 0 (0.00%) | 1166.9 | 2236.1 | 2359.4 | 450/1200/2250 | FAIL p50,p95,p99 |
| warehouse | 84 | 0 (0.00%) | 1038.5 | 2227.2 | 2327.3 | 600/1800/3750 | FAIL p50,p95 |
| dashboard | 75 | 0 (0.00%) | 2419.3 | 3882.9 | 4358.6 | 750/2250/4500 | FAIL p50,p95 |
| report | 45 | 0 (0.00%) | 1552.8 | 2686.1 | 3299.7 | 1200/3750/7500 | FAIL p50 |
| sync | 16 | 0 (0.00%) | 1562.6 | 2797.8 | 2885.5 | 600/2250/4500 | FAIL p50,p95 |
| write | 26 | 0 (0.00%) | 1175.7 | 2381.9 | 2385.8 | 375/1200/2250 | FAIL p50,p95,p99 |

### run_4_after_tuning_4workers.json  (2026-11-27 01:19:05, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 931 | 20.7 | 1 | 0.9% | 32.5 | 97.3% | 98.6% |
| peak | 100 | 573 | 12.7 | 59 | 0.7% | 32.4 | 94.2% | 94.9% |
| stress | 250 | 1353 | 30.1 | 18 | 0.4% | 32.4 | 95.4% | 97.9% |
| recovery | 25 | 689 | 15.3 | 25 | 0.7% | 32.5 | 65.0% | 99.2% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 191 | 0 (0.00%) | 374.7 | 1005.5 | 1775.1 | 150/500/1000 | FAIL p50,p95,p99 |
| crm | 217 | 1 (0.46%) | 312.8 | 1008.2 | 1796.7 | 200/600/1200 | FAIL p50,p95,p99,errors |
| search | 101 | 0 (0.00%) | 297.1 | 1310.6 | 2243.4 | 300/800/1500 | FAIL p95,p99 |
| warehouse | 153 | 0 (0.00%) | 266.7 | 1145.2 | 1338.1 | 400/1200/2500 | PASS |
| dashboard | 134 | 0 (0.00%) | 860.6 | 3432.2 | 3986.1 | 500/1500/3000 | FAIL p50,p95,p99 |
| report | 77 | 0 (0.00%) | 432.8 | 1473.6 | 2118.1 | 800/2500/5000 | PASS |
| sync | 29 | 0 (0.00%) | 524.0 | 3083.4 | 3780.5 | 400/1500/3000 | FAIL p50,p95,p99 |
| write | 29 | 0 (0.00%) | 307.1 | 1065.4 | 1882.0 | 250/800/1500 | FAIL p50,p95,p99 |

error breakdown: `{"crm|GET /crm/activities|ReadError": 1}`

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 142 | 21 (14.79%) | 3661.1 | 23968.4 | 28810.1 | 375/1250/2500 | FAIL p50,p95,p99,errors |
| crm | 141 | 13 (9.22%) | 3396.0 | 22090.9 | 24097.7 | 500/1500/3000 | FAIL p50,p95,p99,errors |
| search | 45 | 6 (13.33%) | 5925.8 | 23717.1 | 26168.0 | 750/2000/3750 | FAIL p50,p95,p99,errors |
| warehouse | 88 | 6 (6.82%) | 3560.0 | 21752.6 | 26513.2 | 1000/3000/6250 | FAIL p50,p95,p99,errors |
| dashboard | 81 | 4 (4.94%) | 3618.0 | 24026.8 | 26758.5 | 1250/3750/7500 | FAIL p50,p95,p99,errors |
| report | 36 | 5 (13.89%) | 4944.6 | 21048.9 | 26601.3 | 2000/6250/12500 | FAIL p50,p95,p99,errors |
| sync | 23 | 2 (8.70%) | 6007.2 | 22344.3 | 26190.1 | 1000/3750/7500 | FAIL p50,p95,p99,errors |
| write | 17 | 2 (11.77%) | 3269.0 | 19352.6 | 22180.4 | 625/2000/3750 | FAIL p50,p95,p99,errors |

error breakdown: `{"list|GET /sales/orders/|ReadTimeout": 14, "list|GET /sales/invoices/|ReadTimeout": 6, "search|GET /search/|ReadTimeout": 5, "crm|GET /crm/records|ReadTimeout": 5, "crm|GET /crm-contacts|ReadTimeout": 4, "warehouse|GET /inventory/aging|ReadTimeout": 4}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 292 | 3 (1.03%) | 7477.8 | 20045.9 | 25885.9 | - | - |
| crm | 332 | 3 (0.90%) | 7539.6 | 18076.6 | 24030.8 | - | - |
| search | 130 | 1 (0.77%) | 7520.3 | 19930.3 | 27035.1 | - | - |
| warehouse | 196 | 6 (3.06%) | 7603.4 | 20918.6 | 25768.8 | - | - |
| dashboard | 215 | 3 (1.40%) | 8607.4 | 20039.0 | 24599.6 | - | - |
| report | 105 | 1 (0.95%) | 7775.5 | 24167.0 | 28347.4 | - | - |
| sync | 40 | 0 (0.00%) | 8052.9 | 14175.6 | 22111.0 | - | - |
| write | 43 | 1 (2.33%) | 8726.1 | 19765.9 | 23574.3 | - | - |

error breakdown: `{"warehouse|GET /inventory/movements|ReadTimeout": 3, "warehouse|GET /inventory/stock|ReadTimeout": 2, "list|GET /sales/customers/|ReadTimeout": 2, "dashboard|GET /analytics/sales|ReadTimeout": 1, "crm|GET /crm/activities|ReadTimeout": 1, "search|GET /search/|ReadTimeout": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 170 | 8 (4.71%) | 708.2 | 1799.6 | 2062.5 | 225/750/1500 | FAIL p50,p95,p99,errors |
| crm | 169 | 6 (3.55%) | 539.3 | 1757.2 | 2107.1 | 300/900/1800 | FAIL p50,p95,p99,errors |
| search | 67 | 1 (1.49%) | 578.0 | 1897.2 | 2109.1 | 450/1200/2250 | FAIL p50,p95,errors |
| warehouse | 100 | 1 (1.00%) | 573.7 | 1771.0 | 2173.8 | 600/1800/3750 | FAIL errors |
| dashboard | 85 | 4 (4.71%) | 1468.2 | 3661.0 | 4517.4 | 750/2250/4500 | FAIL p50,p95,p99,errors |
| report | 49 | 3 (6.12%) | 753.0 | 1955.5 | 2412.3 | 1200/3750/7500 | FAIL errors |
| sync | 22 | 0 (0.00%) | 764.5 | 2274.3 | 2451.5 | 600/2250/4500 | FAIL p50,p95 |
| write | 27 | 2 (7.41%) | 419.5 | 1368.6 | 1571.2 | 375/1200/2250 | FAIL p50,p95,errors |

error breakdown: `{"list|GET /sales/orders/|ReadTimeout": 4, "dashboard|GET /dashboard/summary|ReadTimeout": 4, "list|GET /sales/customers/|ReadTimeout": 3, "crm|GET /crm/records|ReadTimeout": 3, "crm|GET /crm/leads|ReadTimeout": 2, "write|POST /crm-contacts|ReadTimeout": 2}`


---

# Follow-up: timed breakdown, fixes to the dominant costs, re-run (same day, fresh seed of the same data set)

## 1. Timed breakdown of one authenticated request (`perf/profile_request.py`, in-process ASGI, real DB, median of 30)

`GET /api/v1/inventory/stock?limit=50`, before any of the follow-up fixes:

| Piece | ms | Note |
|---|---|---|
| whole stack for `/health` (middleware only: SecurityHeaders, InputSanitizer, GZip, CSRF, upload limit, timeout/metrics wrapper) | 10.1 | route matching is inside this number (see below) |
| same path, no cookie (401: middleware + route match + auth reject) | 15.4 | |
| authenticated, full request | **58.5** | |
| JWT decode | 0.09 | negligible |
| session touch (SELECT lock + UPDATE + COMMIT) | 9.0 wall | 3 DB round trips; must stay (session revocation) |
| 2FA policy query | 2.4 | |
| user + roles + 483 permissions load (selectinload chain) | about 2 (pyinstrument, per request) | permission loading is about 5% of the request, not the dominant cost |
| handler query (ORM) | about 13 wall | |
| response serialization (`json_numbers`: jsonable_encoder + `_finite` + dumps) | about 5.8 | 50 rows; the customers list spends most of its 118 ms CPU here and in per-row builders |
| **route matching** (`_IncludedRouter._match` over 3,179 routes, walked twice per request, also for `/health`) | **the dominant cost: 70-90% of a trivial request, 30-45 ms of the 58 ms** | pyinstrument: 2.9 of 3.8 s for 100 `/health` calls |

Mix-weighted CPU per request in-process (`cpu_per_endpoint_before.txt`): **53.0 ms, a single-core ceiling of 18.9 req/s** before the fixes.

## 2. Fixes applied (dominant costs first)

| Fix | Where | Measured effect |
|---|---|---|
| Memoise FastAPI included-router matching (bounded LRU of full / wrong-method / no-match results; falls back if FastAPI internals differ or `ROUTE_MATCH_CACHE=0`) | `app/core/route_cache.py`, installed in `main.py` | `/health` 10.1 -> 1.1 ms; 401 15.4 -> 1.3 ms; authenticated list 58.5 -> 43.0 ms; mix CPU/request 53.0 -> 34.4 ms |
| Single-pass JSON serialization (one `json.dumps` with a type hook mirroring jsonable_encoder; original path as fallback for NaN / non-str keys) | `app/core/json_numbers.py` | mix CPU/request 34.4 -> about 33; output bytes identical (test) |
| GZip level 9 -> 5 | `main.py` | 3.3 -> 1.1 ms per 85 KB body for +0.8% size (invisible in the in-process numbers, which send no `Accept-Encoding`; the load driver does) |
| Permission cache | **not implemented** | measured permission/user loading is about 2-5 ms of 40-58 ms; a per-process cache cannot see a role edit made on another worker (bounded only by TTL), so it adds a stale-permission risk for about 5% gain. Therefore no cache and no cache test. |

Mix-weighted CPU per request after all fixes: **32.1 ms, ceiling 31 req/s per core** (`cpu_per_endpoint_after_all.txt`).
Remaining middleware overhead is about 1 ms per request, so the rate-limit and correlation middleware were left untouched.

## 3. Re-run (45 s per phase; production default is `WEB_CONCURRENCY=2` workers per `Dockerfile.prod`)

| Run | Workers | 25 users req/s (errors) | 100 users req/s (errors) | 250 users req/s (errors) | after stress |
|---|---|---|---|---|---|
| 3 (before follow-up) | 1 | 12.7 (0) | 14.8 (1) | 19.2 (130) | recovery 12.0 req/s, 0 errors |
| 5 | 1 | 17.2 (0) | 19.1 (0) | 22.4 (109) | backlog drained in 3.8 s; recovery 12.5 req/s, 0 errors |
| 7 | 2 | 22.3 (0) | 24.4 (0) | 28.3 (69) | drained in 3.5 s; recovery 21.8 req/s, 0 errors |
| 6b (repeat, warm) | 4 | 22.9 (0) | 23.6 (0) | not run | not run |
| 6 (first full 4-worker pass) | 4 | 9.0 (25 timeouts) | 9.9 (113) | 22.6 (131) | drained in 3.7 s; recovery 20.6 req/s, 0 errors |

Run 6 is kept as measured but is not representative: its nominal phase ran while the shared host (other agents' backends, test databases and a frontend container) was busy; the same 4-worker setup measured 22.9 req/s with 0 errors when repeated warm (6b),
and an earlier pass gave 24.5 req/s. Expect +-30% noise on this host.

Nominal-tier latency, ms (p50 / p95):

| Class | budget p50/p95 | 1 worker before (run 3) | 1 worker after (run 5) | 2 workers (run 7) | 4 workers (run 6b) |
|---|---|---|---|---|---|
| list | 150/500 | 1204/2059 | 633/1653 | 277/1237 | 250/1358 |
| crm | 200/600 | 1020/2071 | 494/1296 | 217/1196 | 193/1206 |
| search | 300/800 | 1203/2122 | 615/1667 | 275/1171 | 282/1201 |
| warehouse | 400/1200 | 1058/1929 | 528/1429 | 217/1238 | 182/1140 (PASS) |
| dashboard | 500/1500 | 2307/3734 | 1475/2954 | 691/3315 | 550/2796 |
| report | 800/2500 | 1199/2749 | 1032/2027 (p95 PASS) | 370/1424 (PASS) | 356/1379 (PASS) |
| sync | 400/1500 | 1115/2944 | 514/1920 | 443/1872 | 815/1842 |
| write | 250/800 | 934/2173 | 607/1577 | 217/1127 | 247/1263 |

## 4. Budget verdict after the follow-up (honest)

- Throughput rose from 12.7 to 17.2 req/s on one worker (+35%) and to 22.3 req/s on the production default of two workers; p50 at 2 and 4 workers is near budget for list/CRM/search/write (190-280 ms vs 150-300 ms) and passes for warehouse and report.
- **p95 budgets are still NOT met** at 25 users: p95 1.1-1.4 s vs 0.5-0.8 s for list/CRM/search/write, and 2.8-3.3 s vs 1.5 s for dashboard. Two and four workers give the same throughput (22-23 req/s), so the limit there is not the application workers.
  What was measured: p95 is about 5x p50 in every class, which is a queueing tail (one worker's event loop runs the CPU part of each request serially, so a 100-150 ms request such as `/sales/customers`, `/data-sync`, `/analytics/sales` or `/web-analytics/summary` delays all other in-flight requests on that worker).
  Not isolated: how much of the plateau is the single-process load driver (it also gunzips and parses every response) and the host being shared with PostgreSQL and other agents' work. A two-driver check was attempted but discarded because the host was at 100% CPU from other work.
- Unloaded single-request latency meets the budgets for every class except `/analytics/sales` (0.9 s vs 0.5 s p50) and the two `data-sync/reconcile/*` calls (`after_sweep.txt`).
- Remaining app-level hot spots (not changed): `/sales/customers` 109 ms CPU for 50 rows (per-row `_build_customer_read` and commercial-access hint), `/data-sync` overview 100 ms CPU, `/analytics/sales` about 12 sequential queries (0.9 s), `/web-analytics/summary` 0.4 s.
- Stress error budget (<= 5%) is still NOT met on 1 worker (109 timeouts) and 2 workers (69); no crash; the backlog drained in 3.5-3.8 s and recovery was within budget on 1 and 2 workers (0 errors).
- Integrity after these runs: 28/28 checks passed (`integrity_after_followup_runs.json`).

## 5. Tests for the changed modules (`run_all_db_tests.py --template m51_tmpl`, GATE_PG=m49-gate-pg; `db_tests_followup.md`)

10/10 files PASS: m02_refresh_token_rotation (15), m07_s03_t001_order_to_cash_db (2), m13_landed_cost_posting (12), m20_auth_transaction_boundary (1), m25_s03_t001_inventory_valuation (16),
m43_s01_t011_pipelines_db (1), m44_s01_t009_web_analytics_db (2), m47_s01_t005_review_fixes (12), m50_s01_t009_common_data_sync (9), m50_s01_t013_review_fixes (18).
New tests (4 pass, no DB): `test_m52_json_numbers_fastpath.py` (bytes identical to the original encoder, NaN to null, non-str keys fall back) and `test_m52_route_cache.py`
(cached routing equals uncached for 200/404/405/401 and path-param routes; the memo is bounded).
Coverage gap: no existing DB test calls `outstanding_receivables`, `reconcile_invoices`, `get_forecast` or the CRM dashboard sum directly; they were compared with the old logic on the 2.7M-row seed (forecast and weighted pipeline identical; reconcile 250,000 of 250,000 as before).

## 6. Frontend

`frontend/src/lib/finance.ts` `financeApi.receivables()` now reads every page (limit 5000, capped at 20 pages) because both finance screens total the whole list client-side; the default 500 cap would otherwise have silently truncated the totals.
No frontend test or type-check was run for this change.

## 7. Per-phase tables of the follow-up runs (generated by `perf/report.py`)

### run_5_cache_1worker.json  (2026-11-27 02:22:05, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 776 | 17.2 | 0 | 99.6% | 762.1 | 57.2% | 74.7% |
| peak | 100 | 859 | 19.1 | 0 | 100.4% | 808.1 | 49.6% | 77.2% |
| stress | 250 | 1008 | 22.4 | 109 | 99.6% | 883.2 | 71.3% | 81.8% |
| recovery | 25 | 563 | 12.5 | 0 | 97.4% | 801.9 | 83.6% | 92.6% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 176 | 0 (0.00%) | 633.2 | 1652.7 | 2127.4 | 150/500/1000 | FAIL p50,p95,p99 |
| crm | 190 | 0 (0.00%) | 493.8 | 1295.7 | 1498.2 | 200/600/1200 | FAIL p50,p95,p99 |
| search | 74 | 0 (0.00%) | 614.5 | 1667.1 | 1851.5 | 300/800/1500 | FAIL p50,p95,p99 |
| warehouse | 120 | 0 (0.00%) | 528.2 | 1429.2 | 1720.4 | 400/1200/2500 | FAIL p50,p95 |
| dashboard | 120 | 0 (0.00%) | 1475.4 | 2953.9 | 3572.2 | 500/1500/3000 | FAIL p50,p95,p99 |
| report | 48 | 0 (0.00%) | 1032.2 | 2027.4 | 2417.7 | 800/2500/5000 | FAIL p50 |
| sync | 26 | 0 (0.00%) | 514.4 | 1920.3 | 1936.7 | 400/1500/3000 | FAIL p50,p95 |
| write | 22 | 0 (0.00%) | 607.3 | 1576.5 | 1647.1 | 250/800/1500 | FAIL p50,p95,p99 |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 197 | 0 (0.00%) | 4056.1 | 11291.2 | 18207.7 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 214 | 0 (0.00%) | 3878.1 | 12696.0 | 22457.7 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 81 | 0 (0.00%) | 3991.6 | 12946.3 | 19375.8 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 103 | 0 (0.00%) | 4000.9 | 13440.2 | 18259.9 | 1000/3000/6250 | FAIL p50,p95,p99 |
| dashboard | 137 | 0 (0.00%) | 4734.7 | 15508.7 | 21660.7 | 1250/3750/7500 | FAIL p50,p95,p99 |
| report | 80 | 0 (0.00%) | 4150.7 | 12743.8 | 17807.8 | 2000/6250/12500 | FAIL p50,p95,p99 |
| sync | 23 | 0 (0.00%) | 5576.7 | 11812.6 | 14994.6 | 1000/3750/7500 | FAIL p50,p95,p99 |
| write | 24 | 0 (0.00%) | 6637.4 | 17605.8 | 21613.6 | 625/2000/3750 | FAIL p50,p95,p99 |

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 227 | 21 (9.25%) | 11247.5 | 26598.8 | 28948.5 | - | - |
| crm | 239 | 33 (13.81%) | 11105.9 | 25994.9 | 28858.8 | - | - |
| search | 96 | 11 (11.46%) | 9252.7 | 25259.4 | 28172.6 | - | - |
| warehouse | 162 | 10 (6.17%) | 11376.6 | 25632.6 | 27742.8 | - | - |
| dashboard | 147 | 16 (10.88%) | 12856.4 | 27273.9 | 29044.1 | - | - |
| report | 83 | 8 (9.64%) | 11193.7 | 26272.1 | 28277.3 | - | - |
| sync | 19 | 5 (26.32%) | 9406.4 | 15501.6 | 21758.9 | - | - |
| write | 35 | 5 (14.29%) | 8647.8 | 27335.9 | 27810.6 | - | - |

error breakdown: `{"crm|GET /crm/activities|ReadTimeout": 11, "list|GET /sales/customers/|ReadTimeout": 9, "list|GET /sales/orders/|ReadTimeout": 9, "crm|GET /crm/leads|ReadTimeout": 8, "dashboard|GET /dashboard/summary|ReadTimeout": 8, "crm|GET /crm/records|ReadTimeout": 7}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 130 | 0 (0.00%) | 1212.2 | 2320.6 | 2972.3 | 225/750/1500 | FAIL p50,p95,p99 |
| crm | 151 | 0 (0.00%) | 1120.9 | 2362.4 | 2540.2 | 300/900/1800 | FAIL p50,p95,p99 |
| search | 61 | 0 (0.00%) | 1176.8 | 2286.5 | 2476.4 | 450/1200/2250 | FAIL p50,p95,p99 |
| warehouse | 77 | 0 (0.00%) | 1021.0 | 2155.9 | 2640.4 | 600/1800/3750 | FAIL p50,p95 |
| dashboard | 67 | 0 (0.00%) | 2772.4 | 4082.3 | 4496.9 | 750/2250/4500 | FAIL p50,p95 |
| report | 41 | 0 (0.00%) | 1587.9 | 2679.5 | 3049.5 | 1200/3750/7500 | FAIL p50 |
| sync | 19 | 0 (0.00%) | 1298.6 | 2315.1 | 2459.5 | 600/2250/4500 | FAIL p50,p95 |
| write | 17 | 0 (0.00%) | 1297.3 | 1922.2 | 2041.0 | 375/1200/2250 | FAIL p50,p95 |

### run_7_cache_2workers.json  (2026-11-27 02:16:29, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1005 | 22.3 | 0 | 0.3% | 32.1 | 76.8% | 71.7% |
| peak | 100 | 1097 | 24.4 | 0 | 0.4% | 32.0 | 93.7% | 88.2% |
| stress | 250 | 1273 | 28.3 | 69 | 0.7% | 32.0 | 87.9% | 94.1% |
| recovery | 25 | 983 | 21.8 | 0 | 0.4% | 32.2 | 83.2% | 82.6% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 238 | 0 (0.00%) | 276.8 | 1237.2 | 1657.0 | 150/500/1000 | FAIL p50,p95,p99 |
| crm | 242 | 0 (0.00%) | 216.6 | 1195.6 | 1464.8 | 200/600/1200 | FAIL p50,p95,p99 |
| search | 92 | 0 (0.00%) | 274.7 | 1171.3 | 1423.9 | 300/800/1500 | FAIL p95 |
| warehouse | 159 | 0 (0.00%) | 216.5 | 1237.7 | 1418.6 | 400/1200/2500 | FAIL p95 |
| dashboard | 140 | 0 (0.00%) | 690.7 | 3315.3 | 3829.9 | 500/1500/3000 | FAIL p50,p95,p99 |
| report | 73 | 0 (0.00%) | 369.6 | 1424.1 | 1685.7 | 800/2500/5000 | PASS |
| sync | 30 | 0 (0.00%) | 443.0 | 1872.3 | 2614.7 | 400/1500/3000 | FAIL p50,p95 |
| write | 31 | 0 (0.00%) | 217.3 | 1126.9 | 1523.4 | 250/800/1500 | FAIL p95,p99 |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 255 | 0 (0.00%) | 3076.5 | 7975.8 | 10375.7 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 243 | 0 (0.00%) | 2925.8 | 6661.6 | 9031.2 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 111 | 0 (0.00%) | 3092.3 | 6876.1 | 12916.2 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 162 | 0 (0.00%) | 3282.2 | 7510.7 | 10243.0 | 1000/3000/6250 | FAIL p50,p95,p99 |
| dashboard | 161 | 0 (0.00%) | 4148.9 | 8094.1 | 10099.2 | 1250/3750/7500 | FAIL p50,p95,p99 |
| report | 89 | 0 (0.00%) | 3443.2 | 7661.3 | 8822.5 | 2000/6250/12500 | FAIL p50,p95 |
| sync | 49 | 0 (0.00%) | 3957.8 | 8479.4 | 11658.9 | 1000/3750/7500 | FAIL p50,p95,p99 |
| write | 27 | 0 (0.00%) | 3238.5 | 6959.5 | 9320.4 | 625/2000/3750 | FAIL p50,p95,p99 |

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 284 | 10 (3.52%) | 7082.7 | 24610.6 | 29664.0 | - | - |
| crm | 333 | 19 (5.71%) | 6577.0 | 23826.0 | 29068.3 | - | - |
| search | 136 | 7 (5.15%) | 6684.9 | 24863.0 | 29330.4 | - | - |
| warehouse | 178 | 10 (5.62%) | 7653.9 | 23034.5 | 27836.7 | - | - |
| dashboard | 184 | 13 (7.07%) | 7339.6 | 24989.4 | 28275.3 | - | - |
| report | 84 | 4 (4.76%) | 8237.7 | 21350.7 | 26458.1 | - | - |
| sync | 40 | 4 (10.00%) | 10410.0 | 22685.6 | 25932.8 | - | - |
| write | 34 | 2 (5.88%) | 5696.2 | 26167.2 | 29728.5 | - | - |

error breakdown: `{"crm|GET /crm/leads|ReadTimeout": 6, "crm|GET /crm/records|ReadTimeout": 6, "dashboard|GET /dashboard/summary|ReadTimeout": 5, "crm|GET /crm/activities|ReadTimeout": 4, "search|GET /search/|ReadTimeout": 4, "list|GET /sales/orders/|ReadTimeout": 4}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 225 | 0 (0.00%) | 264.2 | 1244.3 | 1620.8 | 225/750/1500 | FAIL p50,p95,p99 |
| crm | 231 | 0 (0.00%) | 199.3 | 1250.8 | 1511.8 | 300/900/1800 | FAIL p95 |
| search | 114 | 0 (0.00%) | 302.1 | 1061.0 | 1509.6 | 450/1200/2250 | PASS |
| warehouse | 150 | 0 (0.00%) | 212.5 | 1313.3 | 1716.0 | 600/1800/3750 | PASS |
| dashboard | 140 | 0 (0.00%) | 761.4 | 3092.3 | 3499.8 | 750/2250/4500 | FAIL p50,p95 |
| report | 55 | 0 (0.00%) | 403.3 | 1780.6 | 2284.3 | 1200/3750/7500 | PASS |
| sync | 28 | 0 (0.00%) | 437.8 | 1874.4 | 1990.3 | 600/2250/4500 | PASS |
| write | 40 | 0 (0.00%) | 252.5 | 1356.1 | 1604.4 | 375/1200/2250 | FAIL p95 |

### run_6b_cache_4workers_repeat.json  (2026-11-27 02:13:15, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1032 | 22.9 | 0 | 0.7% | 32.0 | 82.6% | 96.0% |
| peak | 100 | 1062 | 23.6 | 0 | 0.7% | 32.0 | 99.6% | 97.7% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 244 | 0 (0.00%) | 249.7 | 1358.1 | 1576.2 | 150/500/1000 | FAIL p50,p95,p99 |
| crm | 247 | 0 (0.00%) | 193.1 | 1205.8 | 1516.7 | 200/600/1200 | FAIL p95,p99 |
| search | 116 | 0 (0.00%) | 281.5 | 1200.8 | 1425.4 | 300/800/1500 | FAIL p95 |
| warehouse | 155 | 0 (0.00%) | 182.3 | 1140.4 | 1507.6 | 400/1200/2500 | PASS |
| dashboard | 137 | 0 (0.00%) | 550.1 | 2796.1 | 4041.9 | 500/1500/3000 | FAIL p50,p95,p99 |
| report | 69 | 0 (0.00%) | 356.3 | 1378.9 | 1773.8 | 800/2500/5000 | PASS |
| sync | 31 | 0 (0.00%) | 814.6 | 1842.4 | 2411.7 | 400/1500/3000 | FAIL p50,p95 |
| write | 33 | 0 (0.00%) | 246.5 | 1263.3 | 1419.3 | 250/800/1500 | FAIL p95 |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 247 | 0 (0.00%) | 3603.0 | 6837.3 | 9017.1 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 270 | 0 (0.00%) | 3387.2 | 7303.5 | 9184.8 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 113 | 0 (0.00%) | 3457.2 | 5720.1 | 8474.9 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 152 | 0 (0.00%) | 3544.6 | 6423.1 | 6703.8 | 1000/3000/6250 | FAIL p50,p95,p99 |
| dashboard | 152 | 0 (0.00%) | 4235.5 | 8599.2 | 10098.2 | 1250/3750/7500 | FAIL p50,p95,p99 |
| report | 70 | 0 (0.00%) | 4235.5 | 7765.2 | 8009.1 | 2000/6250/12500 | FAIL p50,p95 |
| sync | 36 | 0 (0.00%) | 4119.5 | 6899.7 | 9878.4 | 1000/3750/7500 | FAIL p50,p95,p99 |
| write | 22 | 0 (0.00%) | 3724.9 | 6231.1 | 6470.5 | 625/2000/3750 | FAIL p50,p95,p99 |

### run_6_cache_4workers.json  (2026-11-27 02:08:09, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 405 | 9.0 | 25 | 1.1% | 31.8 | 95.8% | 99.2% |
| peak | 100 | 445 | 9.9 | 113 | 0.7% | 31.9 | 99.9% | 99.8% |
| stress | 250 | 1019 | 22.6 | 131 | 0.5% | 31.9 | 99.7% | 97.9% |
| recovery | 25 | 926 | 20.6 | 0 | 0.7% | 32.0 | 98.5% | 99.0% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 82 | 5 (6.10%) | 670.2 | 13506.6 | 14366.5 | 150/500/1000 | FAIL p50,p95,p99,errors |
| crm | 101 | 7 (6.93%) | 384.0 | 2247.6 | 14155.5 | 200/600/1200 | FAIL p50,p95,p99,errors |
| search | 43 | 2 (4.65%) | 531.7 | 13514.8 | 14117.8 | 300/800/1500 | FAIL p50,p95,p99,errors |
| warehouse | 70 | 5 (7.14%) | 478.9 | 13382.9 | 14106.3 | 400/1200/2500 | FAIL p50,p95,p99,errors |
| dashboard | 50 | 3 (6.00%) | 1929.9 | 7507.7 | 13601.6 | 500/1500/3000 | FAIL p50,p95,p99,errors |
| report | 34 | 0 (0.00%) | 873.3 | 3234.4 | 20745.9 | 800/2500/5000 | FAIL p50,p95,p99 |
| sync | 11 | 1 (9.09%) | 576.4 | 13106.2 | 13106.2 | 400/1500/3000 | FAIL p50,p95,p99,errors |
| write | 14 | 2 (14.29%) | 496.8 | 881.4 | 1017.2 | 250/800/1500 | FAIL p50,p95,errors |

error breakdown: `{"list|GET /sales/customers/|ReadTimeout": 3, "write|POST /crm-contacts|ReadTimeout": 2, "crm|GET /crm/activities|ReadTimeout": 2, "warehouse|GET /inventory/stock|ReadTimeout": 2, "dashboard|GET /crm/dashboard|ReadTimeout": 2, "crm|GET /crm/leads|ReadTimeout": 2}`

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 95 | 22 (23.16%) | 6350.0 | 20152.5 | 26383.0 | 375/1250/2500 | FAIL p50,p95,p99,errors |
| crm | 126 | 38 (30.16%) | 4728.9 | 26001.4 | 29659.6 | 500/1500/3000 | FAIL p50,p95,p99,errors |
| search | 39 | 14 (35.90%) | 6040.8 | 20970.0 | 24453.8 | 750/2000/3750 | FAIL p50,p95,p99,errors |
| warehouse | 75 | 11 (14.67%) | 6210.3 | 26191.4 | 27913.2 | 1000/3000/6250 | FAIL p50,p95,p99,errors |
| dashboard | 49 | 14 (28.57%) | 7291.6 | 20307.2 | 21763.1 | 1250/3750/7500 | FAIL p50,p95,p99,errors |
| report | 38 | 8 (21.05%) | 7387.7 | 16335.7 | 21663.8 | 2000/6250/12500 | FAIL p50,p95,p99,errors |
| sync | 8 | 3 (37.50%) | 3743.4 | 11628.5 | 11628.5 | 1000/3750/7500 | FAIL p50,p95,p99,errors |
| write | 15 | 3 (20.00%) | 4910.3 | 11317.4 | 11488.2 | 625/2000/3750 | FAIL p50,p95,p99,errors |

error breakdown: `{"crm|GET /crm/records|ReadTimeout": 14, "crm|GET /crm/activities|ReadTimeout": 10, "list|GET /sales/orders/|ReadTimeout": 8, "list|GET /sales/invoices/|ReadTimeout": 8, "search|GET /crm-contacts|ReadTimeout": 7, "search|GET /search/|ReadTimeout": 7}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 231 | 27 (11.69%) | 8429.8 | 24325.5 | 29543.9 | - | - |
| crm | 246 | 29 (11.79%) | 9010.5 | 24573.0 | 28382.1 | - | - |
| search | 95 | 13 (13.68%) | 10512.6 | 27716.0 | 28564.4 | - | - |
| warehouse | 161 | 27 (16.77%) | 9222.9 | 25598.6 | 30126.9 | - | - |
| dashboard | 132 | 19 (14.39%) | 10324.8 | 24194.0 | 28473.2 | - | - |
| report | 89 | 6 (6.74%) | 10459.7 | 27170.6 | 28736.1 | - | - |
| sync | 35 | 5 (14.29%) | 12519.5 | 23409.4 | 28313.2 | - | - |
| write | 30 | 5 (16.67%) | 8289.4 | 25149.7 | 28397.7 | - | - |

error breakdown: `{"list|GET /sales/orders/|ReadTimeout": 11, "crm|GET /crm/records|ReadTimeout": 9, "warehouse|GET /inventory/movements|ReadTimeout": 9, "list|GET /sales/invoices/|ReadTimeout": 9, "crm|GET /crm/activities|ReadTimeout": 9, "dashboard|GET /crm/dashboard|ReadTimeout": 7}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 226 | 0 (0.00%) | 278.6 | 1595.2 | 2135.0 | 225/750/1500 | FAIL p50,p95,p99 |
| crm | 225 | 0 (0.00%) | 231.8 | 1534.5 | 1911.1 | 300/900/1800 | FAIL p95,p99 |
| search | 88 | 0 (0.00%) | 334.6 | 1460.4 | 1990.9 | 450/1200/2250 | FAIL p95 |
| warehouse | 140 | 0 (0.00%) | 213.8 | 1475.0 | 2137.8 | 600/1800/3750 | PASS |
| dashboard | 112 | 0 (0.00%) | 827.4 | 4029.0 | 4814.0 | 750/2250/4500 | FAIL p50,p95,p99 |
| report | 68 | 0 (0.00%) | 582.1 | 2532.1 | 2693.2 | 1200/3750/7500 | PASS |
| sync | 45 | 0 (0.00%) | 253.6 | 3253.4 | 7682.0 | 600/2250/4500 | FAIL p95,p99 |
| write | 22 | 0 (0.00%) | 300.1 | 861.4 | 1776.0 | 375/1200/2250 | PASS |

## Runs 8-10 (2026-11-29, HEAD a25a145): auth snapshot and session-activity change

Same harness, same data scale (freshly seeded `m52_perf` from `m52_tmpl`, seed took about 650 s), heavy endpoints excluded, 45 s per phase, 8 s warm-up.
Files: `run_8_baseline_1worker`, `run_9_snapshot_1worker`, `run_10_snapshot_4workers` (.json and .md), `integrity_after_runs_8_10.json`.
The host was NOT idle (RAM 90-96% used, another test stack and an unrelated test run were active), so treat absolute numbers as pessimistic.
All three runs include G19 (session activity written at most every 30 s); only `AUTH_SNAPSHOT_TTL_S` and the worker count differ.

| Run | Workers | AUTH_SNAPSHOT_TTL_S | 25 users req/s | 100 users req/s | 250 users req/s | 250 users errors |
|---|---|---|---|---|---|---|
| 8 baseline | 1 | 0 | 13.2 | 23.0 | 24.6 | 8.6% |
| 9 snapshot | 1 | 10 | 17.6 | 35.0 | 37.7 | 4.4% |
| 10 snapshot | 4 | 10 | 16.5 | 58.5 | 39.2 | 3.8% |

p95 at the nominal tier (25 users), ms:

| class | budget p95 | run 8 | run 9 | run 10 |
|---|---|---|---|---|
| list | 500 | 1037 | 258 | 182 |
| crm | 600 | 1027 | 300 | 89 |
| search | 800 | 1189 | 183 | 193 |
| warehouse | 1200 | 1020 | 167 | 121 |
| dashboard | 1500 | 904 | 230 | 378 |
| report | 2500 | 908 | 740 | 698 |
| sync | 1500 | 997 | 781 | 1084 |
| write | 800 | 433 | 439 | 277 |

Verdicts:
- **Latency at 25 users: every class is inside its budget in runs 9 and 10** (it was inside for only 4 of 8 classes in run 8). It is also inside the owner's
  threshold for this machine (p95 <= 1.5 s, reports <= 2.5 s).
- **Error budget at 25 users: NOT met in any of the three runs.** One endpoint, `GET /analytics/sales`, timed out (30 s client timeout) on almost every
  call in every phase: 30 / 26 / 26 errors at nominal. Every other endpoint had 0 errors at nominal. This is a defect of that endpoint at this data size,
  not a capacity limit; it is tracked as the next performance task.
- **Peak (100 users):** one worker still misses most latency budgets (p95 3.3-3.8 s in run 9, down from 8-9 s in run 8); four workers meet them for crm,
  warehouse, report and sync and miss list p95 (1.73 s vs 1.25 s) and write p95 (2.28 s vs 2.0 s).
- **Stress (250 users):** 4.4% and 3.8% errors with the snapshot (budget <= 5%), nearly all from `/analytics/sales`; 8.6% without it.
- **Integrity:** 28 of 28 checks passed after the three runs (506 successful writes all present).
- Not a production claim: a measurement on the production-class server is still required before go-live (owner decision, open item).


## Run 11 (2026-11-29): after migration 0094 (foreign-key indexes), one worker, AUTH_SNAPSHOT_TTL_S=10

Cause of the `/analytics/sales` timeouts in runs 8-10: the multi-company re-keying turned unique keys such as so_lines(so_id, line_no) into
(company_id, so_id, line_no), so 78 foreign-key columns no longer led any index and every "children of this parent" lookup scanned the whole table.
Migration 20261203_0094 adds a plain index on each. The dashboard's SQL went from more than 240 s to about 0.5 s on this data set.

| phase | users | requests | req/s | errors |
|---|---|---|---|---|
| nominal | 25 | 1432 | 31.8 | 0 |
| peak | 100 | 2477 | 55.0 | 0 |
| stress | 250 | 2436 | 54.1 | 1 (ReadError on GET /sales/orders/) |
| recovery | 25 | 1445 | 32.1 | 0 |

Nominal p95 (ms) against budget: list 756 / 500 FAIL, crm 707 / 600 FAIL, search 636 / 800, warehouse 645 / 1200, dashboard 493 / 1500,
report 669 / 2500, sync 1177 / 1500, write 1131 / 800 FAIL. Full table: run_11_fkidx_snapshot_1worker.md.

Verdicts:
- **Error budget: met.** 0 errors at 25 and at 100 users; `GET /analytics/sales` had 0 errors in every phase (26-30 per phase before).
- **Owner threshold for this machine at 25 users (p95 <= 1.5 s, reports <= 2.5 s, 0 errors): met** (highest p95 is sync, 1.18 s).
- **Stricter per-class budgets at 25 users: 5 of 8 met**; list, crm and write p95 are over. Throughput is 31.8 req/s against 17.6 in run 9: the
  dashboard no longer times out, so the same 25 users send almost twice the load at one worker (backend CPU max 86%), and the host was at 94-95% RAM.
  Not comparable one-to-one with run 9; a four-worker run at this revision was not made.
- **Peak (100 users):** 0 errors; dashboard and report inside budget, the other six classes over on one worker. Recovery: all classes inside budget.
- Integrity checks were not re-run after this run.
- Not a production claim: a measurement on the production-class server is still required before go-live (owner decision, open item).


## Runs 12 and 13 (2026-11-30): same revision of the data and indexes as run 11, four and eight workers, AUTH_SNAPSHOT_TTL_S=30

Same machine (16 logical CPUs, 16.9 GB), load driver, PostgreSQL container, a second idle test stack and Docker all on it. Backend connects as the
database owner, as in the earlier runs (the restricted application role has no grants on this database).

Run 12, four workers:

| phase | users | requests | req/s | errors | host CPU max | host RAM max |
|---|---|---|---|---|---|---|
| nominal | 25 | 1550 | 34.4 | 0 | 66.7% | 94.2% |
| peak | 100 | 2878 | 64.0 | 0 | 97.4% | 94.7% |
| stress | 250 | 2368 | 52.6 | 1 (ReadError on GET /sales/invoices/) | 82.6% | 95.3% |
| recovery | 25 | 1509 | 33.5 | 0 | 50.5% | 95.3% |

Nominal p95 (ms) against budget: list 113 / 500, crm 65 / 600, search 146 / 800, warehouse 74 / 1200, dashboard 406 / 1500, report 500 / 2500,
sync 1018 / 1500, write 214 / 800. Full table: run_12_fkidx_snapshot_4workers.md.

Verdicts for run 12:
- **Per-class budgets at 25 users: 8 of 8 met** (p50, p95 and p99), 0 errors. Recovery: 8 of 8 met, 0 errors.
- **Peak (100 users): 0 errors; 3 of 8 classes inside budget** (warehouse, dashboard, report). list, crm, search, sync and write are over
  (p95 2.7-3.4 s). The host was at 97% CPU with the load driver on the same machine, so this is the limit of this machine, not a measured limit of the code.
- **Stress (250 users): 1 error in 2368 requests (0.04%)**, budget <= 5%.

Run 13, eight workers: worse. 2 errors at 100 users and 36 at 250 (HTTP 500), host RAM 99%. Cause read from the backend log:
`asyncpg.exceptions.TooManyConnectionsError: sorry, too many clients already` - eight workers' connection pools exceed the test PostgreSQL's
max_connections. Not a setting to use on this rig; a deployment with more workers needs the pool size and max_connections sized together
(or a pooler). Full table: run_13_fkidx_snapshot_8workers.md.

Integrity after runs 12 and 13: 28 of 28 checks passed (607 successful driver writes, none lost): integrity_after_runs_12_13.json.

Not done: no measurement on the production-class server (owner decision, open item); no run with the load driver on a separate machine;
the 100-user budgets are not met on this machine.


## Runs 14-16 (2026-11-30): the shipped configuration

Answers the review finding that run 12 was not the shipped configuration. Settings now: 2 workers (WEB_CONCURRENCY default), AUTH_SNAPSHOT_TTL_S=10
(as in .env.production.example), heavy endpoints included, backend connected as the restricted application role (row level security on). The
load driver's backend CPU/RSS columns now sum the whole process tree (before, with --workers they measured the supervisor only): 100% = one core.

| run | what | 25 users: classes inside budget | 25 users: errors | backend CPU max at 25 users |
|---|---|---|---|---|
| 14 | shipped settings, before the fix | 0 of 8 (p95 3.3-7.1 s) | 0 | 178% |
| 15 | same, heavy endpoints left out (comparison) | 8 of 8 | 0 | 105% |
| 16 | shipped settings, after the fix | 8 of 8 | 0 | 129% |

Cause found with run 14 and 15: `GET /data-sync/reconcile/invoices` took 5 s per call (p50) and held the event loop, so every other request of
that worker waited. On a ledger where many invoices have no posted entry it fetched every problem row (250,000) into Python. Fix in
`app/services/m50_sync.py`: one row per invoice and the count are computed in SQL, only the first 200 invoices are fetched. Same data, old
algorithm against new (`reconcile_invoices_equivalence_check.py`): 250,000 problems both, first 200 identical, 3.88 s -> 0.26 s.

Run 16, nominal p95 (ms) against budget: list 345 / 500, crm 196 / 600, search 286 / 800, warehouse 551 / 1200, dashboard 581 / 1500,
report 597 / 2500, sync 1486 / 1500, write 373 / 800. Full tables: run_16_shipped_2workers_heavy_after_fix.md.

Verdicts for run 16:
- **25 users: 8 of 8 classes inside budget, 0 errors.** sync is at the limit (p95 1486 ms of 1500): `GET /data-sync/reconcile/stock` is still 0.8 s per
  call (it loads every stock row into Python) and is the next candidate.
- **100 users: 0 errors, budgets not met**; both workers are at 100% CPU (200% of one core). On two workers this is the limit of the process count,
  not of the machine (host CPU 64%).
- **250 users: 4 errors in 1773 requests (0.2%)**, budget <= 5%. Recovery: 0 errors.
- Integrity after runs 14-16: 28 of 28 checks (611 driver writes, none lost): integrity_after_runs_14_16.json.
- Tests after the fix: DB tests for data sync and all M52 files, 38 of 38 files passed (db_tests_after_reconcile_fix.md); no-DB suite 2304 passed.

Not done: production-class server measurement (owner, open); the 100-user budgets with two workers; stock reconciliation not optimised.

## Runs 17 and 18 (2026-12-06, HEAD 28d08538 + batching fix): web tier and background worker apart

Run 17 repeated run 16's shipped settings on the current HEAD (2 web workers, background loops inside the web workers): **nominal 4 of 8
classes failed, backend CPU 186%.** Cause: the daily jobs ran inside the web processes and restarted their per-customer/per-contact loops
(N+1 queries) on every process start. Two of them dominated:

- `customer_intel_service._run_batch` (intent/health per customer, several queries per customer): 332 s for 25,000 customers -> **20 s**
  (`signals_many`: five queries per batch of customers; today's snapshots read once per batch).
- `crm_contact_service.recompute_smart_properties` (three or four queries per contact): 409 s for 100,000 contacts -> **1.6 s**
  (`smart_values_many`: four reads per 1,000 contacts, one multi-row upsert).
- Tests: both changed services keep one-at-a-time results equal to the batched ones (test_m45_s01_t004_t006_customer_intel,
  test_m47_s01_t010_platform_depth); 13 of 13 DB test files that touch the two services passed; no-DB suite 2484 passed.

Run 18 is the layout shipped in docker-compose.prod.yml: web with `RUN_BACKGROUND_JOBS_IN_WEB=false` (2 workers) plus the separate `worker`
service (`python -m app.worker`), heavy endpoints included, restricted application role.

| run | layout | 25 users: classes inside budget | 25 users: errors | backend CPU max at 25 users |
|---|---|---|---|---|
| 17 | loops inside web workers | 4 of 8 | 0 | 186% |
| 18 | web + separate worker, after the fix | **8 of 8** | 0 | 92% |

Verdicts for run 18 (full tables: run_18_head_shipped_web_plus_worker.md):
- **25 users: 8 of 8 classes inside budget, 0 errors** (sync p95 792 ms of 1500, write 789 of 800).
- **100 users: 2 errors in 2506 (0.08%), budgets not met** for 6 of 8 classes; both web workers at 100% CPU. Same limit as run 16: process
  count, not host (host CPU 77%).
- **250 users: 6 errors in 2049 (0.3%)**, budget <= 5%. Recovery: 0 errors.
- Integrity after runs 17-18: 28 of 28 checks (457 driver writes, none lost): integrity_after_runs_17_18.json.

Not done: production-class server measurement (owner, open); 100-user budgets on two web workers.

## Runs 19 and 20 (2026-12-10, HEAD fd094dd4, DB migrated to 20270101_0144): repeat of run 18 to check the 25-user verdict is stable

Same layout and settings as run 18: web `uvicorn --workers 2` with `RUN_BACKGROUND_JOBS_IN_WEB=false`, separate `python -m app.worker`,
heavy endpoints included, restricted application role, 45 s per phase, nothing else running on the host (walk stack stopped).

| run | when | 25 users: classes inside budget | 25 users: errors | backend CPU max at 25 users | 100 users errors | 250 users errors |
|---|---|---|---|---|---|---|
| 18 | 2026-12-06 | 8 of 8 | 0 | 92% | 2 / 2506 | 6 / 2049 |
| 19 | started about 1 min after the worker process | 7 of 8 (list p99 1027 ms, budget 1000) | 0 | 149% | 2 / 2188 | 2 / 1813 |
| 20 | worker running about 5 min | **8 of 8** | 0 | 132% | 7 / 2090 (0.33%) | 1 / 1756 |

- Run 19's one miss is a p99 2.7% over budget (p50/p95 inside). It started while the worker was still in its first minutes; the cause is
  not proven. Run 20, a few minutes later, met all 8 budgets with margin (list p99 462 ms).
- Recovery phase (25 users right after the 250-user stress), reported after the 21 re-score found it missing: run 18 8 of 8 classes,
  run 19 4 of 8 (list p95/p99, search p95, sync p50, write p95/p99 over), run 20 6 of 8 (list p95 872 of 750, write p50/p95). The
  backlog drains in about 3 s, but latencies stay above the steady-state level for the 45 s phase on two web workers. 0 errors.
- Verdict: 25 users met all budgets in 2 of 3 runs at HEAD-equivalent code (18, 20); the third missed one p99 by 27 ms. 0 errors in all three.
- 100 users: budgets still not met on two web workers (both at 100% CPU), errors 0.1-0.3%. 250 users: errors <= 0.1%, budget <= 5%.
- Integrity after runs 19-20: 28 of 28 checks (477 driver writes, none lost): integrity_after_runs_19_20.json (checked as the DB owner,
  because the application role sees no rows without a tenant context).
- Full tables: run_19_repeat_of_18_shipped_web_plus_worker.md, run_20_repeat_of_18_worker_settled.md.

Not done: production-class server measurement (owner, open); 100-user budgets on two web workers.

## Runs 21 and 22 (2026-12-10, after the 21 re-score): recovery-phase check, worker settled 5 min first

Same layout as runs 18-20. Started 5 minutes after the worker, back to back. Host RAM was 96-98% used (Docker Desktop had restarted).

| run | 25 users: classes inside budget | recovery: classes inside budget | 25-user / recovery errors | 100 users classes inside | errors 100 / 250 users |
|---|---|---|---|---|---|
| 18 | 8 of 8 | 8 of 8 | 0 / 0 | 2 of 8 | 2 / 6 |
| 19 | 7 of 8 (list p99) | 4 of 8 | 0 / 0 | - | 2 / 2 |
| 20 | 8 of 8 | 6 of 8 | 0 / 0 | - | 7 / 1 |
| 21 | 8 of 8 | 8 of 8 | 0 / 0 | 2 of 8 | 0 / 1 |
| 22 | 7 of 8 (sync p50 688 ms vs 400 and p95 1895 ms vs 1500) | 8 of 8 | 0 / 0 | 2 of 8 (both runs together: 4 of 16) | 0 / 2 |

- Over five runs at the same code layout: 25 users met all 8 budgets in 3 runs and 7 of 8 in 2 (one class, a different one each
  time); recovery met 8 of 8 in 3 runs. 0 errors at 25 users in every run. The misses move between classes and runs. That is consistent with
  run-to-run noise on this shared development host (driver, PostgreSQL, Docker and the backend on one machine, RAM 96-98% used in
  runs 21-22), but these runs do not isolate the cause: a slow path that shows only under memory pressure is not ruled out.
  From run 23 on, load_driver.py writes code_sha, tree_dirty and ram_used_pct_at_start into each run JSON (runs 18-22 have no SHA
  field; their code was 26126aa8-6894724c, perf paths unchanged between them).
  The 25-user verdict is therefore "8 of 8 most of the time, never below 7 of 8", not a stable 8 of 8.
- Integrity after runs 21-22: 28 of 28 checks (522 driver writes, none lost): integrity_after_runs_21_22.json.
- Not done: production-class server measurement (owner); 100-user budgets on two web workers.

## Run 23 (2026-12-13, code_sha e21eabb4, tree_dirty false): SHA-stamped repeat of run 18 after the 24 re-score fixes

Same layout as runs 18-22: web `uvicorn --workers 2` with `RUN_BACKGROUND_JOBS_IN_WEB=false`, separate `python -m app.worker` settled
5 min first, heavy endpoints included, restricted application role `m52perf_app`, 45 s per phase. DB `m52_perf` migrated
20270101_0144 -> 20270102_0145 (sales order line backorder) before the run. Procedure: `run_23_procedure.sh`.
Host: the persona walk stack and the test service containers were stopped; the owner's own containers (povu-connect, fmcg-erp-system-*)
kept running, `ram_used_pct_at_start` 92.1%.

| run | 25 users: classes inside budget | recovery: classes inside budget | 25-user / recovery errors | 100 users classes inside | errors 100 / 250 users |
|---|---|---|---|---|---|
| 23 | **8 of 8** | 5 of 8 (list, dashboard, write: p99 only, 10.9-11.4 s) | 0 / 0 | 3 of 8 | 1 / 6 |

- 25 users: 8 of 8, 0 errors in 1530 requests. Runs 18-23 together: 8 of 8 in 4 of 6 runs, 7 of 8 in 2.
- Recovery: p50 and p95 inside budget for every class (list p95 179 ms, write p95 650 ms); three p99 values of about 11 s equal the
  stress-phase latencies (p95 10-12 s) — requests queued during stress that finish at the start of recovery. The backlog probe reported
  the queue drained after 3.3 s; the 45 s recovery window still counts those late completions. Not a steady-state regression.
- 100 users: 3 of 8 (dashboard, report, warehouse inside), 1 error in 2837; both web workers at 100% CPU (203% process CPU). Same limit
  as runs 16-22: two web processes, not the host.
- 250 users: 6 errors in 2215 (0.27%), budget <= 5%.
- Integrity after run 23: 28 of 28 checks (291 driver writes, none lost): integrity_after_run_23.json.
- Full tables: run_23_head_shipped_web_plus_worker.md.

Not done: production-class server measurement (owner); 100-user budgets on two web workers.

## Run 24 (2026-12-14, code_sha 4308b11e, tree_dirty false): repeat of run 23 for its recovery p99 question

Same layout and procedure as run 23 (`run_24_procedure.sh`): web `uvicorn --workers 2`, `RUN_BACKGROUND_JOBS_IN_WEB=false`, separate
`app.worker` settled 5 min, restricted role `m52perf_app`, heavy endpoints included, 45 s per phase. DB `m52_perf` migrated to
20270105_0148. Walk stack stopped; `ram_used_pct_at_start` 92.6% (the owner's own containers kept running).

| run | 25 users: classes inside budget | recovery: classes inside budget | 25-user / recovery errors | 100 users classes inside | errors 100 / 250 users |
|---|---|---|---|---|---|
| 23 | 8 of 8 | 5 of 8 (list, dashboard, write: p99 only, 10.9-11.4 s) | 0 / 0 | 3 of 8 | 1 / 6 |
| 24 | 7 of 8 (list p99 1082 ms, budget 1000) | **7 of 8** (sync p50 660 / p95 2643 ms, budgets 600 / 2250) | 0 / 0 | 2 of 8 | 0 / 1 |

- Run 23's question: the ~11 s recovery p99 values did not come back. Highest recovery p99 in run 24 is 3.3 s (sync); list, dashboard
  and write p99 are 1.06 s, 1.97 s and 0.94 s, all inside budget. Backlog drained 3.4 s after stress (run 23: 3.3 s). This supports
  the stress-queue-tail explanation for run 23; it is one repeat, not proof.
- New misses are small and come from the mix: recovery drew 40 of 73 sync requests from the two reconcile endpoints
  (`/data-sync/reconcile/stock` p50 1545 ms, `/reconcile/invoices` p50 859 ms) against 23 of 50 in nominal, so the class p50 moved
  past 600 ms. Nominal list p99 1082 ms is 8% over 1000 ms. Runs 18-24 at 25 users: 8 of 8 in 4 of 7 runs, 7 of 8 in 3.
- 100 users: 2 of 8 inside (dashboard, report), 0 errors in 2225; two web workers at 100% CPU (200% process CPU), as runs 16-23.
- 250 users: 1 error in 1728 (0.06%), budget <= 5%.
- Integrity after run 24: 29 of 29 checks (`integrity_after_run_24.json`).
- Full tables: `run_24_head_shipped_web_plus_worker.md`.

Not done: production-class server measurement (owner); 100-user budgets on two web workers.

## P-2 (2026-12-14, code_sha 6d61fde6, tree_dirty false): Kenya mixed profile on this laptop, 2 and 4 web workers — lower bound only

Profile: `perf/profile_driver.py` (P-1 kit), the deployment target mix 300 field / 50 factory / 10 Turkey HQ with think time
(field 20-60 s, factory 10-40 s, HQ 15-60 s, bell poll 60 s), steps 30 / 60 / 120 / 240 / 360 users, 30 s warm-up + 120 s per step.
Web `uvicorn --workers N` with `RUN_BACKGROUND_JOBS_IN_WEB=false`, separate `app.worker` settled 5 min, restricted role `m52perf_app`,
DB `m52_perf` migrated to 20270103_0146. Driver, API, worker and Postgres all on the same 16-CPU / 16.9 GB laptop (RAM 84% used at
start). Runner `p2.sh` (scratch), files `p2_laptop_2w.*`, `p2_laptop_4w.*`.

| web workers | max users within budget | 360 users: req/s | screens/min | errors | p95 list / search / write / dashboard / report ms | backend CPU max | integrity |
|---|---|---|---|---|---|---|---|
| 2 | **360 of 360** (every step PASS) | 21.7 | 936 | 0 of 2605 | 170 / 207 / 347 / 291 / 875 | 147% | 29 of 29 |
| 4 | **360 of 360** (every step PASS) | 21.7 | 950 | 0 of 2600 | 75 / 106 / 136 / 240 / 498 | 66% | 29 of 29 |

- With real think time, 360 concurrent users produce about 22 requests/s — inside the ~20-25 req/s this laptop sustains (runs 16-23
  measured the no-think-time stress limit). Two workers already hold the full target mix with 0 errors; four workers halve the p95s.
- Lower bound only: load generator, API, worker and database share one laptop. The Kenya server number needs the P-1 kit run on the
  real server (owner).

## Runs 25 and 26 (2026-12-19, code_sha 573aeb36 / bd4af9ee, tree_dirty false): repeat at the M52 closure head (re-score 26: perf stale)

Same layout as runs 23-24 (`run_25_procedure.sh`, `run_26_procedure.sh`, both in the repo): web `uvicorn --workers 2`,
`RUN_BACKGROUND_JOBS_IN_WEB=false`, separate `app.worker` settled 5 min, restricted role `m52perf_app`, heavy endpoints included,
45 s per phase. DB `m52_perf` migrated to 20270129_0360 (alembic head). `ram_used_pct_at_start` 81.0% / 83.2%. Run 26 adds a
`pg_stat_activity` watcher (`pg_slow_watch.sh`: statements of m52_perf running > 1.5 s, sampled every 0.5 s).

| run | 25 users: classes inside budget | recovery: classes inside budget | 25-user / recovery errors | 100 users classes inside | errors 100 / 250 users |
|---|---|---|---|---|---|
| 25 | 6 of 8 (list p99 1409 ms, report p99 9469 ms) | **8 of 8** | 0 / 0 | 0 of 8 | 2 / 4 |
| 26 | **8 of 8** | 6 of 8 (report p99 10936 ms, write p99 11031 ms) | 0 / 0 | 3 of 8 | 0 / 5 |

- p50 and p95 at 25 users are inside budget in both runs for every class. The misses are p99 only, and in each run they come from
  one ~10 s pause that hit the few requests in flight at that moment across unrelated endpoints: run 25 nominal
  (`/crm/records`, `/finance/reports/receivables`, `/sales/invoices/`, `/data-sync/reconcile/stock`, all 9.4-10.0 s) and run 26
  recovery (`/analytics/sales`, `/finance/reports/receivables`, `POST /crm-contacts`, 10.9-11.5 s).
- What the pause is not: the run 26 watcher saw no statement waiting on a lock and none running longer than 2.4 s
  (`run_26_pg_slow_statements.txt`, 4 rows, all the stock reconcile SELECT); docker stats kept its ~4 s cadence through both
  phases, so the WSL VM did not freeze.
- Not reproduced (`diag_20261219/`): a 300 s nominal run and a second 4-phase run with server-side JSON request logging
  (`logcfg.json`), a /health lag probe and a 0.7 s `pg_stat_activity` watcher showed no pause at 25 users (nominal 300 s:
  all class p99 <= 1260 ms; 4-phase: nominal and recovery without a p99 above 4 s). A 240 s, 25-client GET probe (`stall_probe.py`)
  had 0 of 9881 requests over 3 s. Cause still unknown; it is rare (2 of 6 25-user phases in runs 25-26, 0 in the 3 diagnostic
  25-user phases) and laptop-only evidence. **Open**: measure on the production-class server (owner), where it either shows again
  with the same JSON request log or does not.
- 100 users: two web workers at ~200% process CPU, as runs 16-24. 250 users: 4 errors in 2478 (0.16%) / 5 in 2495 (0.20%), budget <= 5%.
- Integrity after run 25 and run 26: 29 of 29 checks each (`integrity_after_run_25.json`, `integrity_after_run_26.json`).

## P-2 repeat (2026-12-19, code_sha 573aeb36, tree_dirty false): runner in the repo, DB at alembic head

Re-score 26 noted that the P-2 of 2026-12-14 ran before migrations 0147-0360 with an uncommitted runner. Repeated with the committed
runner `p2_procedure.sh` on `m52_perf` at 20270129_0360, same profile and steps; files `p2_laptop_2w_20261219.*`, `p2_laptop_4w_20261219.*`.

| web workers | max users within budget | 360 users: req/s | screens/min | errors | p95 list / search / warehouse / dashboard / report / write ms | backend CPU max | integrity |
|---|---|---|---|---|---|---|---|
| 2 | **360 of 360** (every step PASS) | 22.2 | 948 | 0 of 2662 | 54 / 62 / 44 / 187 / 333 / 85 | 52% | 29 of 29 |
| 4 | **360 of 360** (every step PASS) | 22.2 | 945 | 0 of 2659 | 55 / 62 / 49 / 182 / 338 / 88 | 54% | 29 of 29 |

- Same verdict as 2026-12-14 with lower p95s (2 workers: list 170 -> 54 ms, report 875 -> 333 ms). Lower bound only: driver, API,
  worker and Postgres share one laptop. The Kenya server number needs the P-1 kit on the real server (owner).

## Runs 27 and 28 (2026-12-21, code_sha ab98c701, tree_dirty false): repeat of run 26 with network stall probes (re-score 27 point 1)

Same layout as runs 25-26 (`run_27_procedure.sh`, `RUN=27` / `RUN=28`): web `uvicorn --workers 2`, separate `app.worker` settled
5 min, restricted role `m52perf_app`, heavy endpoints included, 45 s per phase, `m52_perf` migrated to alembic head, the
`pg_stat_activity` watcher of run 26. New beside the load, for 600 s each: `backend/perf/net_stall_probe.py` (`SELECT 1` and Redis
`PING` every 100 ms over TCP through the Docker Desktop port forward, the path the API uses) and `backend/perf/net_stall_inside.sh`
(`SELECT 1` every 100 ms over the unix socket inside the Postgres container). `ram_used_pct_at_start` 74.1% / 75.6%.

| run | 25 users: classes inside budget | recovery: classes inside budget | 25-user / recovery errors | 100 users classes inside | errors 100 / 250 users | integrity |
|---|---|---|---|---|---|---|
| 27 | **8 of 8** (worst p99 write 919 ms) | **8 of 8** (worst p99 search 839 ms) | 0 / 0 | 2 of 8 | 2 / 2 | 29 of 29 |
| 28 | **8 of 8** (worst p99 warehouse 863 ms) | **8 of 8** (worst p99 warehouse 951 ms) | 0 / 0 | 3 of 8 | 0 / 2 | 29 of 29 |

- No ~10 s pause in either run (4 of 4 25-user phases inside budget, no p99 above 1 s).
- Probes: host TCP path `pg_tcp` 5518 / 5519 samples, `redis_tcp` 5517 / 5518, **0 slow (> 500 ms), worst 16 ms** in both runs
  (`run_2{7,8}_net_probe_tcp_summary.txt`; the `.jsonl` files hold only slow round trips, none); in-container unix socket
  5922 / 5923 samples, **0 slow** (`run_2{7,8}_net_probe_inside.txt`).
- Watcher (`run_2{7,8}_pg_slow_statements.txt`): apart from the inside probe's own 600 s `DO` block (expected), run 27 had 7 rows,
  all the stock reconcile SELECT at 1.5-1.8 s; run 28 none; no lock waits.
- Reading: the pause of runs 25-26 has now not shown in 8 consecutive 25-user phases (3 diagnostic + 4 here + run 26 nominal).
  Since the probes were added it has not occurred, so they could not yet tell a port-forward stall from an ERP stall. They stay in
  the procedure: if it shows again, the probe files say which side paused. The Kenya server run (owner) remains the real number.
- 100 users: two web workers at ~200% process CPU as before; 250 users: 2 errors in 2291 (0.09%) / 2 in 2558 (0.08%), budget <= 5%.

