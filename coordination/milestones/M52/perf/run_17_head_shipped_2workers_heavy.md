### run_17_head_shipped_2workers_heavy.json  (2026-12-06 09:03:59, host 16 logical CPUs / 16.9 GB, heavy endpoints included)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1360 | 30.2 | 0 | 186.1% | 1446.2 | 55.0% | 86.9% |
| peak | 100 | 2032 | 45.2 | 2 | 202.6% | 1480.1 | 63.1% | 87.2% |
| stress | 250 | 1474 | 32.8 | 27 | 179.4% | 1515.4 | 42.5% | 86.9% |
| recovery | 25 | 1298 | 28.8 | 0 | 185.6% | 1515.9 | 56.4% | 87.1% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 289 | 0 (0.00%) | 119.6 | 394.9 | 1285.4 | 150/500/1000 | FAIL p99 |
| crm | 317 | 0 (0.00%) | 79.8 | 311.5 | 1297.7 | 200/600/1200 | FAIL p99 |
| search | 129 | 0 (0.00%) | 151.5 | 474.0 | 1366.1 | 300/800/1500 | PASS |
| warehouse | 234 | 0 (0.00%) | 88.7 | 599.6 | 1402.0 | 400/1200/2500 | PASS |
| dashboard | 178 | 0 (0.00%) | 50.1 | 1086.3 | 1570.9 | 500/1500/3000 | PASS |
| report | 114 | 0 (0.00%) | 87.6 | 700.4 | 1257.5 | 800/2500/5000 | PASS |
| sync | 61 | 0 (0.00%) | 575.7 | 1251.1 | 1586.8 | 400/1500/3000 | FAIL p50 |
| write | 38 | 0 (0.00%) | 249.3 | 922.7 | 1209.9 | 250/800/1500 | FAIL p95 |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 425 | 1 (0.24%) | 1370.3 | 3796.2 | 6546.2 | 375/1250/2500 | FAIL p50,p95,p99,errors |
| crm | 477 | 0 (0.00%) | 1268.9 | 3743.7 | 5938.6 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 205 | 0 (0.00%) | 1338.6 | 3534.1 | 4352.7 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 325 | 0 (0.00%) | 1194.6 | 3479.4 | 4820.6 | 1000/3000/6250 | FAIL p50,p95 |
| dashboard | 272 | 1 (0.37%) | 1185.4 | 3659.2 | 5785.6 | 1250/3750/7500 | PASS |
| report | 161 | 0 (0.00%) | 1136.0 | 3475.7 | 5070.6 | 2000/6250/12500 | PASS |
| sync | 91 | 0 (0.00%) | 2034.0 | 5190.3 | 6534.9 | 1000/3750/7500 | FAIL p50,p95 |
| write | 76 | 0 (0.00%) | 1885.8 | 4793.5 | 6138.8 | 625/2000/3750 | FAIL p50,p95,p99 |

error breakdown: `{"dashboard|GET /analytics/sales|RemoteProtocolError": 1, "list|GET /sales/orders/|ReadError": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 315 | 8 (2.54%) | 6713.9 | 21564.1 | 26863.3 | - | - |
| crm | 346 | 5 (1.44%) | 6373.2 | 18780.2 | 26048.0 | - | - |
| search | 123 | 1 (0.81%) | 6844.7 | 21769.3 | 26091.2 | - | - |
| warehouse | 246 | 6 (2.44%) | 6566.9 | 22278.5 | 26457.6 | - | - |
| dashboard | 197 | 3 (1.52%) | 5885.4 | 19029.0 | 27317.5 | - | - |
| report | 151 | 4 (2.65%) | 6715.5 | 19130.9 | 27995.9 | - | - |
| sync | 55 | 0 (0.00%) | 6489.7 | 20128.7 | 25542.1 | - | - |
| write | 41 | 0 (0.00%) | 9988.1 | 24018.9 | 25800.0 | - | - |

error breakdown: `{"list|GET /sales/orders/|ReadTimeout": 4, "crm|GET /crm/records|ReadTimeout": 3, "warehouse|GET /inventory/stock|ReadTimeout": 3, "list|GET /sales/customers/|ReadTimeout": 2, "crm|GET /crm-contacts|ReadTimeout": 2, "warehouse|GET /inventory/movements|ReadTimeout": 2}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 268 | 0 (0.00%) | 133.3 | 506.4 | 1085.4 | 225/750/1500 | PASS |
| crm | 284 | 0 (0.00%) | 88.5 | 397.7 | 2156.2 | 300/900/1800 | FAIL p99 |
| search | 148 | 0 (0.00%) | 192.9 | 527.7 | 1203.5 | 450/1200/2250 | PASS |
| warehouse | 234 | 0 (0.00%) | 96.3 | 823.4 | 1654.8 | 600/1800/3750 | PASS |
| dashboard | 174 | 0 (0.00%) | 61.6 | 774.0 | 1604.4 | 750/2250/4500 | PASS |
| report | 106 | 0 (0.00%) | 88.8 | 883.8 | 1464.3 | 1200/3750/7500 | PASS |
| sync | 51 | 0 (0.00%) | 876.0 | 1935.7 | 2657.5 | 600/2250/4500 | FAIL p50 |
| write | 33 | 0 (0.00%) | 309.4 | 887.4 | 2174.1 | 375/1200/2250 | PASS |

