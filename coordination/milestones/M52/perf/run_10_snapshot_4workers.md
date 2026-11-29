### perf_run_C.json  (2026-11-29 17:46:28, host 16 logical CPUs / 16.9 GB, heavy endpoints excluded)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 743 | 16.5 | 26 | 0.7% | 30.8 | 73.4% | 92.1% |
| peak | 100 | 2632 | 58.5 | 93 | 0.7% | 30.9 | 99.6% | 93.6% |
| stress | 250 | 1762 | 39.2 | 67 | 0.7% | 30.9 | 99.9% | 96.1% |
| recovery | 25 | 585 | 13.0 | 32 | 0.4% | 30.9 | 73.9% | 96.3% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 172 | 0 (0.00%) | 96.2 | 181.8 | 209.9 | 150/500/1000 | PASS |
| crm | 169 | 0 (0.00%) | 53.1 | 89.2 | 111.6 | 200/600/1200 | PASS |
| search | 67 | 0 (0.00%) | 96.7 | 192.7 | 200.0 | 300/800/1500 | PASS |
| warehouse | 122 | 0 (0.00%) | 51.7 | 121.1 | 1084.0 | 400/1200/2500 | PASS |
| dashboard | 118 | 26 (22.03%) | 32.5 | 378.0 | 445.9 | 500/1500/3000 | FAIL errors |
| report | 41 | 0 (0.00%) | 33.5 | 698.1 | 3174.3 | 800/2500/5000 | PASS |
| sync | 32 | 0 (0.00%) | 59.8 | 1084.4 | 1797.1 | 400/1500/3000 | PASS |
| write | 22 | 0 (0.00%) | 193.3 | 277.0 | 284.9 | 250/800/1500 | PASS |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 26}`

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 594 | 1 (0.17%) | 281.6 | 1728.9 | 3867.3 | 375/1250/2500 | FAIL p95,p99,errors |
| crm | 635 | 0 (0.00%) | 143.4 | 684.4 | 2800.2 | 500/1500/3000 | PASS |
| search | 293 | 1 (0.34%) | 266.8 | 1198.6 | 3411.7 | 750/2000/3750 | FAIL errors |
| warehouse | 373 | 0 (0.00%) | 148.0 | 799.7 | 2285.8 | 1000/3000/6250 | PASS |
| dashboard | 373 | 91 (24.40%) | 87.6 | 1042.5 | 2144.9 | 1250/3750/7500 | FAIL errors |
| report | 186 | 0 (0.00%) | 88.8 | 1465.3 | 3258.8 | 2000/6250/12500 | PASS |
| sync | 87 | 0 (0.00%) | 148.8 | 3007.5 | 3608.4 | 1000/3750/7500 | PASS |
| write | 91 | 0 (0.00%) | 581.4 | 2278.2 | 3137.5 | 625/2000/3750 | FAIL p95 |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 91, "search|GET /search/|RemoteProtocolError": 1, "list|GET /sales/orders/|ReadError": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 359 | 0 (0.00%) | 4950.5 | 14847.4 | 17497.0 | - | - |
| crm | 432 | 1 (0.23%) | 4332.2 | 13378.9 | 17495.2 | - | - |
| search | 192 | 1 (0.52%) | 5043.3 | 14092.2 | 17533.0 | - | - |
| warehouse | 271 | 0 (0.00%) | 4704.8 | 13564.9 | 17413.5 | - | - |
| dashboard | 278 | 65 (23.38%) | 4914.9 | 15548.7 | 17846.9 | - | - |
| report | 124 | 0 (0.00%) | 5354.6 | 14231.8 | 19666.7 | - | - |
| sync | 52 | 0 (0.00%) | 6339.9 | 17102.9 | 17570.4 | - | - |
| write | 54 | 0 (0.00%) | 4962.2 | 11318.4 | 13262.7 | - | - |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 65, "crm|GET /crm/records|ReadError": 1, "search|GET /search/|RemoteProtocolError": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 121 | 0 (0.00%) | 124.2 | 186.6 | 1170.4 | 225/750/1500 | PASS |
| crm | 138 | 0 (0.00%) | 51.8 | 113.2 | 255.0 | 300/900/1800 | PASS |
| search | 48 | 0 (0.00%) | 111.4 | 200.9 | 4103.6 | 450/1200/2250 | FAIL p99 |
| warehouse | 93 | 0 (0.00%) | 50.4 | 108.7 | 126.0 | 600/1800/3750 | PASS |
| dashboard | 97 | 32 (32.99%) | 32.1 | 454.0 | 496.2 | 750/2250/4500 | FAIL errors |
| report | 50 | 0 (0.00%) | 33.7 | 644.0 | 721.0 | 1200/3750/7500 | PASS |
| sync | 18 | 0 (0.00%) | 56.4 | 851.1 | 853.4 | 600/2250/4500 | PASS |
| write | 20 | 0 (0.00%) | 190.6 | 286.2 | 1173.2 | 375/1200/2250 | PASS |

error breakdown: `{"dashboard|GET /analytics/sales|ReadTimeout": 32}`

