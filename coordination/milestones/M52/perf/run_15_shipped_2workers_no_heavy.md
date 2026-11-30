### perf_run_H.json  (2026-11-30 14:00:14, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1571 | 34.9 | 0 | 104.7% | 1384.7 | 33.5% | 90.5% |
| peak | 100 | 2231 | 49.6 | 0 | 138.2% | 1408.8 | 46.5% | 91.9% |
| stress | 250 | 1849 | 41.1 | 5 | 170.4% | 1450.9 | 55.9% | 92.0% |
| recovery | 25 | 1524 | 33.9 | 0 | 132.6% | 1450.3 | 38.8% | 91.9% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 342 | 0 (0.00%) | 56.1 | 118.7 | 175.9 | 150/500/1000 | PASS |
| crm | 373 | 0 (0.00%) | 38.2 | 79.7 | 141.7 | 200/600/1200 | PASS |
| search | 167 | 0 (0.00%) | 65.2 | 185.8 | 214.3 | 300/800/1500 | PASS |
| warehouse | 250 | 0 (0.00%) | 35.4 | 85.5 | 607.0 | 400/1200/2500 | PASS |
| dashboard | 229 | 0 (0.00%) | 22.4 | 321.5 | 875.7 | 500/1500/3000 | PASS |
| report | 129 | 0 (0.00%) | 24.7 | 481.5 | 595.7 | 800/2500/5000 | PASS |
| sync | 47 | 0 (0.00%) | 31.6 | 730.7 | 742.6 | 400/1500/3000 | PASS |
| write | 34 | 0 (0.00%) | 115.7 | 197.5 | 888.0 | 250/800/1500 | PASS |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 493 | 0 (0.00%) | 1155.1 | 3933.2 | 5863.8 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 560 | 0 (0.00%) | 1121.7 | 3650.3 | 5984.8 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 240 | 0 (0.00%) | 1205.0 | 3918.9 | 5062.7 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 336 | 0 (0.00%) | 1291.7 | 3774.0 | 5529.5 | 1000/3000/6250 | FAIL p50,p95 |
| dashboard | 328 | 0 (0.00%) | 1001.4 | 4150.7 | 5207.3 | 1250/3750/7500 | FAIL p95 |
| report | 157 | 0 (0.00%) | 1141.1 | 4749.7 | 6193.9 | 2000/6250/12500 | PASS |
| sync | 64 | 0 (0.00%) | 1420.0 | 3894.1 | 4229.0 | 1000/3750/7500 | FAIL p50,p95 |
| write | 53 | 0 (0.00%) | 1785.4 | 5208.6 | 5377.4 | 625/2000/3750 | FAIL p50,p95,p99 |

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 413 | 1 (0.24%) | 5496.8 | 12842.1 | 17527.3 | - | - |
| crm | 437 | 2 (0.46%) | 5142.3 | 14486.2 | 16834.6 | - | - |
| search | 197 | 0 (0.00%) | 5123.1 | 13323.9 | 17048.4 | - | - |
| warehouse | 300 | 0 (0.00%) | 5001.6 | 13500.6 | 16625.1 | - | - |
| dashboard | 252 | 2 (0.79%) | 5451.9 | 13537.1 | 23138.3 | - | - |
| report | 142 | 0 (0.00%) | 5361.1 | 11741.7 | 13983.0 | - | - |
| sync | 47 | 0 (0.00%) | 4113.8 | 12368.7 | 17333.1 | - | - |
| write | 61 | 0 (0.00%) | 5844.1 | 12532.6 | 12908.3 | - | - |

error breakdown: `{"dashboard|GET /dashboard/summary|ReadError": 1, "crm|GET /crm-contacts|RemoteProtocolError": 1, "list|GET /sales/invoices/|ReadError": 1, "dashboard|GET /crm/forecast|ReadError": 1, "crm|GET /crm-contacts|ReadError": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 373 | 0 (0.00%) | 68.9 | 148.0 | 882.7 | 225/750/1500 | PASS |
| crm | 352 | 0 (0.00%) | 44.3 | 112.0 | 179.6 | 300/900/1800 | PASS |
| search | 151 | 0 (0.00%) | 97.4 | 235.6 | 393.2 | 450/1200/2250 | PASS |
| warehouse | 225 | 0 (0.00%) | 42.6 | 119.6 | 179.3 | 600/1800/3750 | PASS |
| dashboard | 241 | 0 (0.00%) | 26.8 | 387.1 | 1359.3 | 750/2250/4500 | PASS |
| report | 113 | 0 (0.00%) | 28.8 | 714.0 | 874.5 | 1200/3750/7500 | PASS |
| sync | 35 | 0 (0.00%) | 81.8 | 1510.3 | 2026.9 | 600/2250/4500 | PASS |
| write | 34 | 0 (0.00%) | 170.5 | 1018.4 | 1193.4 | 375/1200/2250 | PASS |

