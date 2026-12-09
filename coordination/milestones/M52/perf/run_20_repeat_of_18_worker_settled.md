### run_20_repeat_of_18_worker_settled.json  (2026-12-10 01:25:05, host 16 logical CPUs / 16.9 GB, heavy endpoints included)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1498 | 33.3 | 0 | 132.1% | 1473.5 | 42.6% | 84.1% |
| peak | 100 | 2090 | 46.4 | 7 | 201.9% | 1475.5 | 57.6% | 84.4% |
| stress | 250 | 1756 | 39.0 | 1 | 198.5% | 1484.9 | 69.2% | 84.6% |
| recovery | 25 | 1284 | 28.5 | 0 | 126.6% | 1483.9 | 41.3% | 84.3% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 320 | 0 (0.00%) | 71.5 | 217.3 | 461.5 | 150/500/1000 | PASS |
| crm | 364 | 0 (0.00%) | 43.8 | 182.4 | 548.2 | 200/600/1200 | PASS |
| search | 135 | 0 (0.00%) | 100.4 | 274.3 | 403.8 | 300/800/1500 | PASS |
| warehouse | 249 | 0 (0.00%) | 44.1 | 403.1 | 1156.7 | 400/1200/2500 | PASS |
| dashboard | 193 | 0 (0.00%) | 24.2 | 323.1 | 1224.9 | 500/1500/3000 | PASS |
| report | 131 | 0 (0.00%) | 33.6 | 645.5 | 784.3 | 800/2500/5000 | PASS |
| sync | 62 | 0 (0.00%) | 51.4 | 939.8 | 1112.9 | 400/1500/3000 | PASS |
| write | 44 | 0 (0.00%) | 151.4 | 644.3 | 1066.1 | 250/800/1500 | PASS |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 456 | 1 (0.22%) | 1270.8 | 3840.1 | 5614.3 | 375/1250/2500 | FAIL p50,p95,p99,errors |
| crm | 465 | 1 (0.21%) | 1012.4 | 3762.6 | 5081.9 | 500/1500/3000 | FAIL p50,p95,p99,errors |
| search | 187 | 0 (0.00%) | 1195.8 | 3828.0 | 5021.5 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 367 | 3 (0.82%) | 1067.5 | 3682.5 | 5047.7 | 1000/3000/6250 | FAIL p50,p95,errors |
| dashboard | 277 | 1 (0.36%) | 1034.2 | 4094.6 | 5364.0 | 1250/3750/7500 | FAIL p95 |
| report | 200 | 0 (0.00%) | 1146.7 | 3962.3 | 5770.0 | 2000/6250/12500 | PASS |
| sync | 73 | 0 (0.00%) | 1672.5 | 4699.9 | 5682.9 | 1000/3750/7500 | FAIL p50,p95 |
| write | 65 | 1 (1.54%) | 1776.5 | 4188.7 | 4493.8 | 625/2000/3750 | FAIL p50,p95,p99,errors |

error breakdown: `{"warehouse|GET /inventory/aging|ReadError": 1, "warehouse|GET /inventory/stock|ReadError": 1, "warehouse|GET /inventory/stock/summary|ReadError": 1, "crm|GET /crm/records|ReadError": 1, "dashboard|GET /crm/forecast|ReadError": 1, "list|GET /sales/orders/|ReadError": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 378 | 1 (0.27%) | 6223.4 | 14169.3 | 17831.4 | - | - |
| crm | 405 | 0 (0.00%) | 5764.7 | 13853.3 | 17653.0 | - | - |
| search | 172 | 0 (0.00%) | 5560.3 | 12857.8 | 18051.5 | - | - |
| warehouse | 293 | 0 (0.00%) | 6304.6 | 13928.3 | 17799.4 | - | - |
| dashboard | 234 | 0 (0.00%) | 5861.1 | 13842.1 | 19995.8 | - | - |
| report | 162 | 0 (0.00%) | 5871.8 | 14980.7 | 17734.0 | - | - |
| sync | 62 | 0 (0.00%) | 6375.5 | 15350.5 | 18170.0 | - | - |
| write | 50 | 0 (0.00%) | 5140.2 | 12454.5 | 14068.6 | - | - |

error breakdown: `{"list|GET /sales/customers/|ReadError": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 313 | 0 (0.00%) | 146.1 | 872.3 | 1350.9 | 225/750/1500 | FAIL p95 |
| crm | 299 | 0 (0.00%) | 92.8 | 510.4 | 1208.0 | 300/900/1800 | PASS |
| search | 106 | 0 (0.00%) | 171.4 | 697.2 | 986.1 | 450/1200/2250 | PASS |
| warehouse | 206 | 0 (0.00%) | 123.2 | 1069.6 | 1319.8 | 600/1800/3750 | PASS |
| dashboard | 167 | 0 (0.00%) | 74.8 | 972.8 | 1196.9 | 750/2250/4500 | PASS |
| report | 103 | 0 (0.00%) | 85.5 | 1075.6 | 1337.9 | 1200/3750/7500 | PASS |
| sync | 50 | 0 (0.00%) | 215.9 | 1291.1 | 1432.9 | 600/2250/4500 | PASS |
| write | 40 | 0 (0.00%) | 380.7 | 1253.9 | 1785.3 | 375/1200/2250 | FAIL p50,p95 |

