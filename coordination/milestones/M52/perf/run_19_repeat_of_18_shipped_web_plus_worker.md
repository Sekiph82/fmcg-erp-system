### run_19_repeat_of_18_shipped_web_plus_worker.json  (2026-12-10 01:20:49, host 16 logical CPUs / 16.9 GB, heavy endpoints included)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1450 | 32.2 | 0 | 149.2% | 1410.7 | 37.5% | 82.9% |
| peak | 100 | 2188 | 48.6 | 2 | 200.0% | 1456.8 | 72.6% | 84.3% |
| stress | 250 | 1813 | 40.3 | 2 | 198.1% | 1477.3 | 68.7% | 84.1% |
| recovery | 25 | 1197 | 26.6 | 0 | 108.2% | 1477.0 | 44.8% | 84.3% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 286 | 0 (0.00%) | 79.3 | 389.6 | 1026.9 | 150/500/1000 | FAIL p99 |
| crm | 336 | 0 (0.00%) | 45.0 | 246.4 | 1022.0 | 200/600/1200 | PASS |
| search | 147 | 0 (0.00%) | 125.6 | 417.8 | 879.7 | 300/800/1500 | PASS |
| warehouse | 235 | 0 (0.00%) | 48.4 | 454.3 | 1129.0 | 400/1200/2500 | PASS |
| dashboard | 207 | 0 (0.00%) | 26.5 | 425.9 | 1058.7 | 500/1500/3000 | PASS |
| report | 130 | 0 (0.00%) | 35.3 | 554.8 | 1285.1 | 800/2500/5000 | PASS |
| sync | 64 | 0 (0.00%) | 60.6 | 1097.5 | 1527.0 | 400/1500/3000 | PASS |
| write | 45 | 0 (0.00%) | 158.9 | 385.9 | 471.2 | 250/800/1500 | PASS |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 448 | 1 (0.22%) | 1253.2 | 3461.3 | 5682.8 | 375/1250/2500 | FAIL p50,p95,p99,errors |
| crm | 501 | 0 (0.00%) | 1082.5 | 3449.6 | 5127.6 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 221 | 0 (0.00%) | 1308.9 | 3534.9 | 4889.4 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 368 | 0 (0.00%) | 1203.1 | 3575.7 | 5473.1 | 1000/3000/6250 | FAIL p50,p95 |
| dashboard | 309 | 1 (0.32%) | 1064.5 | 4011.3 | 5822.2 | 1250/3750/7500 | FAIL p95 |
| report | 180 | 0 (0.00%) | 1143.8 | 3220.9 | 4916.3 | 2000/6250/12500 | PASS |
| sync | 86 | 0 (0.00%) | 1922.8 | 4532.3 | 5005.5 | 1000/3750/7500 | FAIL p50,p95 |
| write | 75 | 0 (0.00%) | 1720.4 | 3374.2 | 3727.7 | 625/2000/3750 | FAIL p50,p95 |

error breakdown: `{"dashboard|GET /dashboard/summary|ReadError": 1, "list|GET /sales/orders/|ReadError": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 371 | 0 (0.00%) | 5898.3 | 13394.9 | 17979.8 | - | - |
| crm | 434 | 0 (0.00%) | 6096.8 | 14524.8 | 19684.2 | - | - |
| search | 185 | 1 (0.54%) | 4775.1 | 13165.4 | 16131.3 | - | - |
| warehouse | 284 | 0 (0.00%) | 5256.0 | 12684.4 | 16968.5 | - | - |
| dashboard | 244 | 1 (0.41%) | 5484.2 | 13315.4 | 17680.7 | - | - |
| report | 174 | 0 (0.00%) | 5559.4 | 14577.9 | 16539.0 | - | - |
| sync | 70 | 0 (0.00%) | 5291.8 | 16521.2 | 18774.8 | - | - |
| write | 51 | 0 (0.00%) | 6846.0 | 16615.6 | 20674.3 | - | - |

error breakdown: `{"dashboard|GET /crm/forecast|ReadError": 1, "search|GET /search/|ReadError": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 251 | 0 (0.00%) | 187.3 | 1115.3 | 1810.2 | 225/750/1500 | FAIL p95,p99 |
| crm | 280 | 0 (0.00%) | 130.8 | 882.7 | 1295.1 | 300/900/1800 | PASS |
| search | 107 | 0 (0.00%) | 242.2 | 1224.5 | 1389.1 | 450/1200/2250 | FAIL p95 |
| warehouse | 197 | 0 (0.00%) | 152.3 | 1399.3 | 2105.7 | 600/1800/3750 | PASS |
| dashboard | 165 | 0 (0.00%) | 103.5 | 1085.9 | 1444.5 | 750/2250/4500 | PASS |
| report | 89 | 0 (0.00%) | 129.6 | 1270.1 | 1807.9 | 1200/3750/7500 | PASS |
| sync | 59 | 0 (0.00%) | 619.6 | 1832.6 | 2123.3 | 600/2250/4500 | FAIL p50 |
| write | 49 | 0 (0.00%) | 352.5 | 1503.5 | 2266.8 | 375/1200/2250 | FAIL p95,p99 |

