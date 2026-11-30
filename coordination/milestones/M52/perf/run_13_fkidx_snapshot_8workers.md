### perf_run_F.json  (2026-11-30 09:46:35, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1433 | 31.8 | 0 | 0.5% | 30.9 | 66.1% | 99.3% |
| peak | 100 | 3390 | 75.3 | 2 | 1.0% | 31.0 | 99.9% | 99.4% |
| stress | 250 | 2232 | 49.6 | 36 | 0.7% | 31.0 | 96.2% | 99.5% |
| recovery | 25 | 1504 | 33.4 | 2 | 1.1% | 31.0 | 64.5% | 98.9% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 324 | 0 (0.00%) | 58.4 | 107.1 | 285.5 | 150/500/1000 | PASS |
| crm | 353 | 0 (0.00%) | 36.9 | 62.9 | 106.1 | 200/600/1200 | PASS |
| search | 144 | 0 (0.00%) | 60.1 | 135.9 | 567.0 | 300/800/1500 | PASS |
| warehouse | 196 | 0 (0.00%) | 38.7 | 87.1 | 596.1 | 400/1200/2500 | PASS |
| dashboard | 206 | 0 (0.00%) | 23.5 | 853.3 | 1380.1 | 500/1500/3000 | PASS |
| report | 105 | 0 (0.00%) | 24.1 | 498.4 | 962.0 | 800/2500/5000 | PASS |
| sync | 52 | 0 (0.00%) | 43.9 | 904.4 | 1342.2 | 400/1500/3000 | PASS |
| write | 53 | 0 (0.00%) | 151.0 | 199.2 | 210.2 | 250/800/1500 | PASS |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 749 | 0 (0.00%) | 422.7 | 1871.6 | 3256.4 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 848 | 0 (0.00%) | 315.0 | 1898.9 | 3348.0 | 500/1500/3000 | FAIL p95,p99 |
| search | 348 | 0 (0.00%) | 516.3 | 2540.9 | 5000.6 | 750/2000/3750 | FAIL p95,p99 |
| warehouse | 490 | 0 (0.00%) | 320.0 | 1861.8 | 2735.8 | 1000/3000/6250 | PASS |
| dashboard | 497 | 0 (0.00%) | 356.2 | 2901.7 | 4118.0 | 1250/3750/7500 | PASS |
| report | 229 | 2 (0.87%) | 342.5 | 2827.8 | 3495.8 | 2000/6250/12500 | FAIL errors |
| sync | 118 | 0 (0.00%) | 597.7 | 4019.6 | 5952.3 | 1000/3750/7500 | FAIL p95 |
| write | 111 | 0 (0.00%) | 834.3 | 2353.5 | 6865.7 | 625/2000/3750 | FAIL p50,p95,p99 |

error breakdown: `{"report|GET /sales/reports/summary|500": 1, "report|GET /sales/reports/summary|RemoteProtocolError": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 497 | 8 (1.61%) | 3988.3 | 12093.7 | 16481.7 | - | - |
| crm | 581 | 8 (1.38%) | 3867.4 | 12539.3 | 17250.6 | - | - |
| search | 212 | 1 (0.47%) | 4310.5 | 11765.4 | 16938.8 | - | - |
| warehouse | 324 | 6 (1.85%) | 3667.2 | 12223.6 | 18897.2 | - | - |
| dashboard | 308 | 7 (2.27%) | 4011.6 | 12261.0 | 16390.7 | - | - |
| report | 157 | 4 (2.55%) | 3618.8 | 11815.6 | 15029.3 | - | - |
| sync | 83 | 0 (0.00%) | 4572.8 | 15574.2 | 18099.7 | - | - |
| write | 70 | 2 (2.86%) | 4659.3 | 15475.0 | 18774.1 | - | - |

error breakdown: `{"crm|GET /crm/records|500": 6, "list|GET /sales/orders/|500": 4, "report|GET /sales/reports/summary|500": 4, "warehouse|GET /inventory/aging|500": 3, "list|GET /sales/invoices/|500": 3, "dashboard|GET /dashboard/summary|500": 2}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 338 | 1 (0.30%) | 64.0 | 107.3 | 128.8 | 225/750/1500 | FAIL errors |
| crm | 364 | 1 (0.27%) | 42.7 | 80.3 | 116.7 | 300/900/1800 | FAIL errors |
| search | 152 | 0 (0.00%) | 66.2 | 168.4 | 195.7 | 450/1200/2250 | PASS |
| warehouse | 238 | 0 (0.00%) | 39.5 | 82.0 | 116.2 | 600/1800/3750 | PASS |
| dashboard | 202 | 0 (0.00%) | 22.9 | 363.8 | 1217.6 | 750/2250/4500 | PASS |
| report | 108 | 0 (0.00%) | 25.0 | 499.2 | 600.7 | 1200/3750/7500 | PASS |
| sync | 53 | 0 (0.00%) | 52.0 | 896.4 | 1661.9 | 600/2250/4500 | PASS |
| write | 49 | 0 (0.00%) | 159.1 | 225.6 | 241.7 | 375/1200/2250 | PASS |

error breakdown: `{"crm|GET /crm/leads|ReadTimeout": 1, "list|GET /sales/orders/|ReadTimeout": 1}`

