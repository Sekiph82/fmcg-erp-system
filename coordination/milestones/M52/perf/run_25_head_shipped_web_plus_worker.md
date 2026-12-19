### run_25_head_shipped_web_plus_worker.json  (2026-12-19 10:26:19, host 16 logical CPUs / 16.9 GB, heavy endpoints included)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1579 | 35.1 | 0 | 89.5% | 1445.2 | 29.8% | 87.1% |
| peak | 100 | 3141 | 69.8 | 2 | 201.8% | 1499.5 | 67.7% | 89.4% |
| stress | 250 | 2478 | 55.1 | 4 | 197.1% | 1511.6 | 70.9% | 89.8% |
| recovery | 25 | 1579 | 35.1 | 0 | 78.6% | 1505.9 | 43.3% | 89.3% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 317 | 0 (0.00%) | 39.8 | 143.7 | 1408.9 | 150/500/1000 | FAIL p99 |
| crm | 412 | 0 (0.00%) | 24.2 | 73.9 | 369.8 | 200/600/1200 | PASS |
| search | 131 | 0 (0.00%) | 53.3 | 174.0 | 316.5 | 300/800/1500 | PASS |
| warehouse | 254 | 0 (0.00%) | 25.4 | 199.4 | 592.3 | 400/1200/2500 | PASS |
| dashboard | 203 | 0 (0.00%) | 14.6 | 245.6 | 835.9 | 500/1500/3000 | PASS |
| report | 130 | 0 (0.00%) | 15.9 | 399.6 | 9469.2 | 800/2500/5000 | FAIL p99 |
| sync | 73 | 0 (0.00%) | 101.3 | 672.2 | 774.0 | 400/1500/3000 | PASS |
| write | 59 | 0 (0.00%) | 79.9 | 154.7 | 505.7 | 250/800/1500 | PASS |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 663 | 0 (0.00%) | 547.5 | 1945.0 | 13214.9 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 714 | 0 (0.00%) | 487.7 | 1830.3 | 13546.9 | 500/1500/3000 | FAIL p95,p99 |
| search | 307 | 0 (0.00%) | 648.1 | 2352.3 | 13531.8 | 750/2000/3750 | FAIL p95,p99 |
| warehouse | 539 | 1 (0.19%) | 543.2 | 2048.5 | 13646.3 | 1000/3000/6250 | FAIL p99 |
| dashboard | 429 | 0 (0.00%) | 424.7 | 1859.8 | 13957.2 | 1250/3750/7500 | FAIL p99 |
| report | 267 | 1 (0.38%) | 398.2 | 1972.6 | 14002.7 | 2000/6250/12500 | FAIL p99 |
| sync | 129 | 0 (0.00%) | 1145.6 | 2821.8 | 13828.6 | 1000/3750/7500 | FAIL p50,p99 |
| write | 93 | 0 (0.00%) | 907.8 | 2205.0 | 14485.4 | 625/2000/3750 | FAIL p50,p95,p99 |

error breakdown: `{"warehouse|GET /inventory/aging|ReadError": 1, "report|GET /finance/reports/receivables|ReadError": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 548 | 1 (0.18%) | 3862.1 | 9934.4 | 12265.0 | - | - |
| crm | 558 | 1 (0.18%) | 3494.1 | 8450.2 | 10666.1 | - | - |
| search | 222 | 1 (0.45%) | 3725.8 | 9699.0 | 11594.9 | - | - |
| warehouse | 417 | 0 (0.00%) | 3473.7 | 9421.4 | 11238.0 | - | - |
| dashboard | 335 | 0 (0.00%) | 3412.9 | 9347.0 | 12103.8 | - | - |
| report | 238 | 1 (0.42%) | 3602.7 | 9670.1 | 11738.2 | - | - |
| sync | 84 | 0 (0.00%) | 4390.8 | 10405.9 | 12722.1 | - | - |
| write | 76 | 0 (0.00%) | 3279.9 | 8616.5 | 10401.5 | - | - |

error breakdown: `{"crm|GET /crm/records|ReadError": 1, "search|GET /search/|ReadError": 1, "list|GET /sales/invoices/|ReadError": 1, "report|GET /web-analytics/summary|RemoteProtocolError": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 358 | 0 (0.00%) | 42.7 | 134.6 | 267.3 | 225/750/1500 | PASS |
| crm | 360 | 0 (0.00%) | 28.4 | 81.7 | 142.4 | 300/900/1800 | PASS |
| search | 141 | 0 (0.00%) | 46.7 | 201.3 | 724.6 | 450/1200/2250 | PASS |
| warehouse | 261 | 0 (0.00%) | 27.6 | 195.3 | 695.0 | 600/1800/3750 | PASS |
| dashboard | 220 | 0 (0.00%) | 18.8 | 248.6 | 582.6 | 750/2250/4500 | PASS |
| report | 130 | 0 (0.00%) | 23.2 | 415.3 | 569.9 | 1200/3750/7500 | PASS |
| sync | 59 | 0 (0.00%) | 405.7 | 779.4 | 866.6 | 600/2250/4500 | PASS |
| write | 50 | 0 (0.00%) | 94.2 | 708.4 | 850.5 | 375/1200/2250 | PASS |

