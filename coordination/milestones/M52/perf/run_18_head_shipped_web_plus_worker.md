### run_18_head_shipped_web_plus_worker.json  (2026-12-06 09:30:52, host 16 logical CPUs / 16.9 GB, heavy endpoints included)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1551 | 34.5 | 0 | 92.3% | 1422.0 | 41.5% | 85.5% |
| peak | 100 | 2506 | 55.7 | 2 | 200.6% | 1459.4 | 76.7% | 88.5% |
| stress | 250 | 2049 | 45.5 | 6 | 192.5% | 1484.7 | 69.6% | 87.3% |
| recovery | 25 | 1466 | 32.6 | 0 | 98.9% | 1482.6 | 39.7% | 87.2% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 333 | 0 (0.00%) | 49.7 | 171.9 | 684.3 | 150/500/1000 | PASS |
| crm | 384 | 0 (0.00%) | 30.6 | 114.4 | 473.4 | 200/600/1200 | PASS |
| search | 163 | 0 (0.00%) | 77.4 | 240.2 | 587.3 | 300/800/1500 | PASS |
| warehouse | 234 | 0 (0.00%) | 31.9 | 268.1 | 834.5 | 400/1200/2500 | PASS |
| dashboard | 198 | 0 (0.00%) | 19.3 | 313.0 | 883.6 | 500/1500/3000 | PASS |
| report | 132 | 0 (0.00%) | 27.7 | 378.3 | 567.3 | 800/2500/5000 | PASS |
| sync | 64 | 0 (0.00%) | 46.0 | 791.9 | 935.2 | 400/1500/3000 | PASS |
| write | 43 | 0 (0.00%) | 120.0 | 788.5 | 923.7 | 250/800/1500 | PASS |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 495 | 1 (0.20%) | 1009.2 | 3266.9 | 4262.9 | 375/1250/2500 | FAIL p50,p95,p99,errors |
| crm | 592 | 1 (0.17%) | 778.9 | 2846.8 | 4485.3 | 500/1500/3000 | FAIL p50,p95,p99,errors |
| search | 248 | 0 (0.00%) | 1097.6 | 3096.4 | 4595.2 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 432 | 0 (0.00%) | 1011.3 | 2817.6 | 4132.5 | 1000/3000/6250 | FAIL p50 |
| dashboard | 346 | 0 (0.00%) | 731.6 | 3188.1 | 4575.6 | 1250/3750/7500 | PASS |
| report | 228 | 0 (0.00%) | 805.8 | 2957.0 | 4169.8 | 2000/6250/12500 | PASS |
| sync | 98 | 0 (0.00%) | 1490.3 | 3786.2 | 5256.0 | 1000/3750/7500 | FAIL p50,p95 |
| write | 67 | 0 (0.00%) | 1461.2 | 3288.7 | 4006.6 | 625/2000/3750 | FAIL p50,p95,p99 |

error breakdown: `{"list|GET /sales/invoices/|ReadError": 1, "crm|GET /crm/activities|ReadError": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 404 | 1 (0.25%) | 5119.6 | 11480.6 | 14425.2 | - | - |
| crm | 494 | 2 (0.40%) | 4549.3 | 12160.5 | 13911.2 | - | - |
| search | 208 | 0 (0.00%) | 5478.7 | 13507.7 | 16779.8 | - | - |
| warehouse | 336 | 1 (0.30%) | 4835.9 | 12156.1 | 15162.2 | - | - |
| dashboard | 258 | 1 (0.39%) | 4518.8 | 11133.1 | 13924.3 | - | - |
| report | 201 | 1 (0.50%) | 4162.6 | 11946.0 | 14185.1 | - | - |
| sync | 88 | 0 (0.00%) | 4302.6 | 11642.6 | 14518.7 | - | - |
| write | 60 | 0 (0.00%) | 5314.4 | 10411.5 | 10555.4 | - | - |

error breakdown: `{"report|GET /sales/reports/summary|ReadError": 1, "dashboard|GET /dashboard/summary|ReadError": 1, "crm|GET /crm/records|RemoteProtocolError": 1, "list|GET /sales/customers/|ReadError": 1, "crm|GET /crm/records|ReadError": 1, "warehouse|GET /inventory/stock|ReadError": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 298 | 0 (0.00%) | 65.5 | 475.4 | 979.5 | 225/750/1500 | PASS |
| crm | 350 | 0 (0.00%) | 40.7 | 288.4 | 943.2 | 300/900/1800 | PASS |
| search | 150 | 0 (0.00%) | 69.1 | 350.9 | 950.3 | 450/1200/2250 | PASS |
| warehouse | 229 | 0 (0.00%) | 41.7 | 454.2 | 830.6 | 600/1800/3750 | PASS |
| dashboard | 186 | 0 (0.00%) | 21.5 | 587.2 | 1016.4 | 750/2250/4500 | PASS |
| report | 149 | 0 (0.00%) | 29.5 | 469.8 | 745.0 | 1200/3750/7500 | PASS |
| sync | 60 | 0 (0.00%) | 84.9 | 1383.8 | 1612.0 | 600/2250/4500 | PASS |
| write | 44 | 0 (0.00%) | 137.6 | 385.6 | 451.1 | 375/1200/2250 | PASS |

