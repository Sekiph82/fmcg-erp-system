### perf_run_B.json  (2026-11-29 17:36:53, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 790 | 17.6 | 26 | 92.5% | 697.2 | 57.7% | 92.0% |
| peak | 100 | 1573 | 35.0 | 59 | 99.6% | 742.7 | 71.2% | 93.9% |
| stress | 250 | 1698 | 37.7 | 75 | 99.6% | 790.5 | 63.3% | 94.7% |
| recovery | 25 | 760 | 16.9 | 27 | 80.3% | 789.8 | 57.2% | 95.5% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 191 | 0 (0.00%) | 89.7 | 257.9 | 921.6 | 150/500/1000 | PASS |
| crm | 200 | 0 (0.00%) | 51.8 | 299.6 | 964.3 | 200/600/1200 | PASS |
| search | 62 | 0 (0.00%) | 93.9 | 182.6 | 850.4 | 300/800/1500 | PASS |
| warehouse | 118 | 0 (0.00%) | 51.7 | 167.4 | 737.7 | 400/1200/2500 | PASS |
| dashboard | 119 | 26 (21.85%) | 30.2 | 230.4 | 606.8 | 500/1500/3000 | FAIL errors |
| report | 51 | 0 (0.00%) | 33.3 | 740.3 | 938.5 | 800/2500/5000 | PASS |
| sync | 19 | 0 (0.00%) | 51.6 | 780.9 | 1553.2 | 400/1500/3000 | PASS |
| write | 30 | 0 (0.00%) | 213.0 | 438.8 | 1276.3 | 250/800/1500 | PASS |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 26}`

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 348 | 0 (0.00%) | 1234.1 | 3457.1 | 4988.0 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 385 | 0 (0.00%) | 1138.9 | 3393.9 | 4498.2 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 181 | 0 (0.00%) | 1512.5 | 3758.1 | 5742.2 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 216 | 0 (0.00%) | 1139.3 | 3446.7 | 4304.7 | 1000/3000/6250 | FAIL p50,p95 |
| dashboard | 236 | 59 (25.00%) | 1223.6 | 3313.5 | 5147.4 | 1250/3750/7500 | FAIL errors |
| report | 109 | 0 (0.00%) | 1118.7 | 3455.3 | 5264.6 | 2000/6250/12500 | PASS |
| sync | 44 | 0 (0.00%) | 1438.0 | 3357.3 | 5965.5 | 1000/3750/7500 | FAIL p50 |
| write | 54 | 0 (0.00%) | 1449.6 | 3487.3 | 4544.7 | 625/2000/3750 | FAIL p50,p95,p99 |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 59}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 426 | 2 (0.47%) | 4587.5 | 14844.4 | 24855.4 | - | - |
| crm | 374 | 0 (0.00%) | 4740.6 | 15716.8 | 19810.1 | - | - |
| search | 178 | 1 (0.56%) | 4604.2 | 14891.7 | 19639.5 | - | - |
| warehouse | 255 | 0 (0.00%) | 4486.1 | 15929.3 | 18774.4 | - | - |
| dashboard | 263 | 72 (27.38%) | 4165.9 | 16029.8 | 18912.1 | - | - |
| report | 108 | 0 (0.00%) | 4662.0 | 14493.1 | 18133.2 | - | - |
| sync | 52 | 0 (0.00%) | 5408.0 | 13525.9 | 21439.4 | - | - |
| write | 42 | 0 (0.00%) | 4404.6 | 16682.7 | 21211.8 | - | - |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 72, "list|GET /sales/orders/|ReadError": 1, "search|GET /search/|ReadTimeout": 1, "list|GET /sales/invoices/|ReadTimeout": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 158 | 0 (0.00%) | 107.5 | 270.5 | 426.7 | 225/750/1500 | PASS |
| crm | 176 | 0 (0.00%) | 45.3 | 134.4 | 206.2 | 300/900/1800 | PASS |
| search | 84 | 0 (0.00%) | 81.7 | 210.2 | 304.6 | 450/1200/2250 | PASS |
| warehouse | 118 | 0 (0.00%) | 45.4 | 111.3 | 530.2 | 600/1800/3750 | PASS |
| dashboard | 107 | 27 (25.23%) | 25.9 | 217.9 | 433.9 | 750/2250/4500 | FAIL errors |
| report | 73 | 0 (0.00%) | 24.1 | 469.2 | 1002.3 | 1200/3750/7500 | PASS |
| sync | 17 | 0 (0.00%) | 40.2 | 671.7 | 796.6 | 600/2250/4500 | PASS |
| write | 27 | 0 (0.00%) | 172.1 | 372.4 | 394.0 | 375/1200/2250 | PASS |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 27}`

