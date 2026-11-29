### perf_run_A.json  (2026-11-29 17:27:40, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 592 | 13.2 | 30 | 98.1% | 729.6 | 40.7% | 90.1% |
| peak | 100 | 1034 | 23.0 | 33 | 100.0% | 779.2 | 44.6% | 90.1% |
| stress | 250 | 1105 | 24.6 | 95 | 100.0% | 854.6 | 43.3% | 91.8% |
| recovery | 25 | 663 | 14.7 | 23 | 97.4% | 854.4 | 47.0% | 91.9% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 141 | 0 (0.00%) | 207.8 | 1036.5 | 1390.4 | 150/500/1000 | FAIL p50,p95,p99 |
| crm | 143 | 0 (0.00%) | 135.8 | 1027.3 | 1314.9 | 200/600/1200 | FAIL p95,p99 |
| search | 68 | 0 (0.00%) | 167.9 | 1188.6 | 1418.0 | 300/800/1500 | FAIL p95 |
| warehouse | 88 | 0 (0.00%) | 131.0 | 1019.9 | 1209.9 | 400/1200/2500 | PASS |
| dashboard | 87 | 30 (34.48%) | 117.2 | 904.4 | 1064.2 | 500/1500/3000 | FAIL errors |
| report | 30 | 0 (0.00%) | 89.2 | 908.1 | 1301.0 | 800/2500/5000 | PASS |
| sync | 18 | 0 (0.00%) | 120.0 | 996.5 | 1145.8 | 400/1500/3000 | PASS |
| write | 17 | 0 (0.00%) | 183.7 | 433.1 | 685.3 | 250/800/1500 | PASS |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 30}`

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 245 | 0 (0.00%) | 2893.6 | 8835.1 | 12442.3 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 245 | 0 (0.00%) | 3063.8 | 9185.7 | 11968.0 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 99 | 0 (0.00%) | 3032.8 | 9233.3 | 12529.1 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 162 | 0 (0.00%) | 3167.3 | 8125.7 | 11147.9 | 1000/3000/6250 | FAIL p50,p95,p99 |
| dashboard | 145 | 33 (22.76%) | 2639.8 | 9628.3 | 11161.2 | 1250/3750/7500 | FAIL p50,p95,p99,errors |
| report | 68 | 0 (0.00%) | 3040.2 | 8110.5 | 8887.5 | 2000/6250/12500 | FAIL p50,p95 |
| sync | 38 | 0 (0.00%) | 3386.6 | 7829.9 | 10577.6 | 1000/3750/7500 | FAIL p50,p95,p99 |
| write | 32 | 0 (0.00%) | 3314.9 | 8531.7 | 9763.4 | 625/2000/3750 | FAIL p50,p95,p99 |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 33}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 230 | 15 (6.52%) | 9110.0 | 22374.7 | 29459.6 | - | - |
| crm | 284 | 17 (5.99%) | 9094.0 | 24620.8 | 28392.4 | - | - |
| search | 110 | 5 (4.54%) | 8955.5 | 24648.1 | 28367.1 | - | - |
| warehouse | 161 | 4 (2.48%) | 9045.9 | 21287.8 | 24670.7 | - | - |
| dashboard | 168 | 51 (30.36%) | 8676.9 | 23368.9 | 25411.9 | - | - |
| report | 80 | 1 (1.25%) | 8771.3 | 23404.7 | 24729.6 | - | - |
| sync | 32 | 1 (3.12%) | 9860.8 | 25525.2 | 29881.6 | - | - |
| write | 40 | 1 (2.50%) | 9450.3 | 18232.6 | 21246.3 | - | - |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 47, "list|GET /sales/orders/|ReadTimeout": 9, "crm|GET /crm/records|ReadTimeout": 7, "crm|GET /crm/activities|ReadTimeout": 6, "list|GET /sales/customers/|ReadTimeout": 4, "search|GET /search/|ReadTimeout": 4}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 148 | 0 (0.00%) | 207.6 | 1117.9 | 1433.0 | 225/750/1500 | FAIL p95 |
| crm | 160 | 0 (0.00%) | 158.8 | 1263.0 | 1371.9 | 300/900/1800 | FAIL p95 |
| search | 69 | 0 (0.00%) | 202.2 | 1316.2 | 1463.8 | 450/1200/2250 | FAIL p95 |
| warehouse | 106 | 0 (0.00%) | 150.2 | 1329.7 | 1493.7 | 600/1800/3750 | PASS |
| dashboard | 91 | 23 (25.27%) | 114.9 | 1273.3 | 1395.2 | 750/2250/4500 | FAIL errors |
| report | 51 | 0 (0.00%) | 136.9 | 1246.2 | 1432.9 | 1200/3750/7500 | PASS |
| sync | 21 | 0 (0.00%) | 712.5 | 1344.2 | 1726.7 | 600/2250/4500 | FAIL p50 |
| write | 17 | 0 (0.00%) | 193.9 | 278.4 | 288.7 | 375/1200/2250 | PASS |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 23}`

