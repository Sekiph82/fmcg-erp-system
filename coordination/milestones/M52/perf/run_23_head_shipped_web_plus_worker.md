### run_23_head_shipped_web_plus_worker.json  (2026-12-13 07:31:41, host 16 logical CPUs / 16.9 GB, heavy endpoints included)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1530 | 34.0 | 0 | 101.5% | 1421.7 | 61.1% | 95.6% |
| peak | 100 | 2837 | 63.0 | 1 | 203.3% | 1459.7 | 76.2% | 96.4% |
| stress | 250 | 2215 | 49.2 | 6 | 203.8% | 1487.4 | 74.0% | 96.4% |
| recovery | 25 | 1533 | 34.1 | 0 | 90.3% | 1486.3 | 36.6% | 96.4% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 320 | 0 (0.00%) | 47.9 | 127.0 | 747.7 | 150/500/1000 | PASS |
| crm | 361 | 0 (0.00%) | 30.0 | 95.8 | 671.8 | 200/600/1200 | PASS |
| search | 124 | 0 (0.00%) | 79.8 | 223.4 | 757.0 | 300/800/1500 | PASS |
| warehouse | 254 | 0 (0.00%) | 32.7 | 238.6 | 909.4 | 400/1200/2500 | PASS |
| dashboard | 210 | 0 (0.00%) | 18.4 | 308.3 | 776.7 | 500/1500/3000 | PASS |
| report | 139 | 0 (0.00%) | 22.0 | 336.7 | 600.9 | 800/2500/5000 | PASS |
| sync | 69 | 0 (0.00%) | 396.5 | 1170.2 | 1435.8 | 400/1500/3000 | PASS |
| write | 53 | 0 (0.00%) | 107.7 | 190.8 | 785.7 | 250/800/1500 | PASS |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 600 | 0 (0.00%) | 755.7 | 2377.0 | 3831.0 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 697 | 1 (0.14%) | 660.0 | 2336.9 | 3588.9 | 500/1500/3000 | FAIL p50,p95,p99,errors |
| search | 279 | 0 (0.00%) | 851.9 | 2627.0 | 3768.3 | 750/2000/3750 | FAIL p50,p95,p99 |
| warehouse | 464 | 0 (0.00%) | 766.2 | 2367.7 | 3396.8 | 1000/3000/6250 | PASS |
| dashboard | 371 | 0 (0.00%) | 649.8 | 2369.8 | 3627.7 | 1250/3750/7500 | PASS |
| report | 240 | 0 (0.00%) | 701.4 | 2488.5 | 4512.6 | 2000/6250/12500 | PASS |
| sync | 99 | 0 (0.00%) | 1297.6 | 3227.1 | 3743.8 | 1000/3750/7500 | FAIL p50 |
| write | 87 | 0 (0.00%) | 1320.4 | 2684.7 | 3531.4 | 625/2000/3750 | FAIL p50,p95 |

error breakdown: `{"crm|GET /crm/leads|ReadError": 1}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 442 | 1 (0.23%) | 4011.1 | 11836.3 | 14216.4 | - | - |
| crm | 525 | 1 (0.19%) | 3700.1 | 11806.7 | 14676.0 | - | - |
| search | 204 | 0 (0.00%) | 4602.4 | 11669.5 | 14725.1 | - | - |
| warehouse | 403 | 0 (0.00%) | 3913.9 | 12262.1 | 14385.3 | - | - |
| dashboard | 294 | 1 (0.34%) | 3998.4 | 10599.3 | 14528.4 | - | - |
| report | 183 | 0 (0.00%) | 4127.4 | 10284.5 | 11446.1 | - | - |
| sync | 98 | 1 (1.02%) | 4064.3 | 11654.8 | 13757.0 | - | - |
| write | 66 | 2 (3.03%) | 3664.6 | 11160.6 | 14504.6 | - | - |

error breakdown: `{"write|POST /crm-contacts|ReadError": 2, "list|GET /sales/orders/|RemoteProtocolError": 1, "crm|GET /crm/activities|RemoteProtocolError": 1, "dashboard|GET /dashboard/summary|RemoteProtocolError": 1, "sync|GET /data-sync|ReadError": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 325 | 0 (0.00%) | 43.7 | 178.8 | 10852.8 | 225/750/1500 | FAIL p99 |
| crm | 362 | 0 (0.00%) | 26.6 | 71.9 | 283.0 | 300/900/1800 | PASS |
| search | 151 | 0 (0.00%) | 56.6 | 173.0 | 318.6 | 450/1200/2250 | PASS |
| warehouse | 249 | 0 (0.00%) | 29.1 | 199.7 | 569.4 | 600/1800/3750 | PASS |
| dashboard | 213 | 0 (0.00%) | 16.2 | 329.7 | 11370.6 | 750/2250/4500 | FAIL p99 |
| report | 122 | 0 (0.00%) | 23.2 | 483.5 | 938.1 | 1200/3750/7500 | PASS |
| sync | 69 | 0 (0.00%) | 358.8 | 1068.4 | 1314.9 | 600/2250/4500 | PASS |
| write | 42 | 0 (0.00%) | 93.6 | 650.2 | 11002.1 | 375/1200/2250 | FAIL p99 |

