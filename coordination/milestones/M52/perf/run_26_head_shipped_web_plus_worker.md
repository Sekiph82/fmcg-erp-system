### run_26_head_shipped_web_plus_worker.json  (2026-12-19 11:12:24, host 16 logical CPUs / 16.9 GB, heavy endpoints included)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1591 | 35.4 | 0 | 132.3% | 1451.7 | 34.4% | 88.1% |
| peak | 100 | 3041 | 67.6 | 0 | 200.0% | 1484.4 | 67.9% | 89.9% |
| stress | 250 | 2495 | 55.4 | 5 | 197.4% | 1505.7 | 75.5% | 90.4% |
| recovery | 25 | 1516 | 33.7 | 0 | 79.4% | 1503.4 | 29.7% | 89.4% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 344 | 0 (0.00%) | 39.6 | 86.3 | 194.5 | 150/500/1000 | PASS |
| crm | 378 | 0 (0.00%) | 26.5 | 57.1 | 184.4 | 200/600/1200 | PASS |
| search | 155 | 0 (0.00%) | 40.6 | 126.9 | 145.8 | 300/800/1500 | PASS |
| warehouse | 252 | 0 (0.00%) | 25.4 | 171.9 | 618.4 | 400/1200/2500 | PASS |
| dashboard | 230 | 0 (0.00%) | 15.3 | 194.5 | 490.3 | 500/1500/3000 | PASS |
| report | 135 | 0 (0.00%) | 17.1 | 152.0 | 529.3 | 800/2500/5000 | PASS |
| sync | 59 | 0 (0.00%) | 363.3 | 650.9 | 704.0 | 400/1500/3000 | PASS |
| write | 38 | 0 (0.00%) | 86.3 | 173.2 | 227.4 | 250/800/1500 | PASS |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 688 | 0 (0.00%) | 637.0 | 2372.0 | 3348.1 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 689 | 0 (0.00%) | 606.7 | 2164.8 | 3206.6 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 293 | 0 (0.00%) | 665.8 | 2317.7 | 3296.6 | 750/2000/3750 | FAIL p95 |
| warehouse | 471 | 0 (0.00%) | 606.3 | 1881.3 | 2883.3 | 1000/3000/6250 | PASS |
| dashboard | 433 | 0 (0.00%) | 505.6 | 2407.7 | 3040.0 | 1250/3750/7500 | PASS |
| report | 254 | 0 (0.00%) | 569.3 | 2133.9 | 3600.3 | 2000/6250/12500 | PASS |
| sync | 141 | 0 (0.00%) | 1109.8 | 2737.3 | 3907.3 | 1000/3750/7500 | FAIL p50 |
| write | 72 | 0 (0.00%) | 1072.8 | 2127.4 | 3937.3 | 625/2000/3750 | FAIL p50,p95,p99 |

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 477 | 1 (0.21%) | 3381.3 | 9956.3 | 11877.4 | - | - |
| crm | 552 | 0 (0.00%) | 3501.0 | 9966.6 | 11648.0 | - | - |
| search | 261 | 1 (0.38%) | 3485.7 | 10165.8 | 12700.5 | - | - |
| warehouse | 428 | 2 (0.47%) | 3681.2 | 9822.2 | 12085.2 | - | - |
| dashboard | 368 | 1 (0.27%) | 4020.9 | 9029.5 | 11944.0 | - | - |
| report | 233 | 0 (0.00%) | 3566.8 | 9025.2 | 10523.4 | - | - |
| sync | 113 | 0 (0.00%) | 4271.1 | 10300.5 | 13124.4 | - | - |
| write | 63 | 0 (0.00%) | 4747.3 | 10280.8 | 11086.7 | - | - |

error breakdown: `{"list|GET /sales/orders/|ReadError": 1, "dashboard|GET /dashboard/summary|ReadError": 1, "search|GET /crm-contacts|ReadError": 1, "warehouse|GET /inventory/stock/summary|ReadError": 1, "warehouse|GET /inventory/movements|RemoteProtocolError": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 333 | 0 (0.00%) | 44.6 | 131.1 | 643.3 | 225/750/1500 | PASS |
| crm | 354 | 0 (0.00%) | 30.1 | 133.8 | 673.8 | 300/900/1800 | PASS |
| search | 152 | 0 (0.00%) | 51.9 | 176.6 | 227.9 | 450/1200/2250 | PASS |
| warehouse | 243 | 0 (0.00%) | 32.5 | 588.3 | 1029.2 | 600/1800/3750 | PASS |
| dashboard | 212 | 0 (0.00%) | 18.1 | 358.0 | 1134.9 | 750/2250/4500 | PASS |
| report | 130 | 0 (0.00%) | 21.4 | 505.2 | 10935.8 | 1200/3750/7500 | FAIL p99 |
| sync | 49 | 0 (0.00%) | 370.6 | 934.9 | 1123.3 | 600/2250/4500 | PASS |
| write | 43 | 0 (0.00%) | 98.2 | 167.5 | 11031.4 | 375/1200/2250 | FAIL p99 |

