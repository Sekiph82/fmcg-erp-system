### run_27_head_shipped_web_plus_worker.json  (2026-12-21 22:52:46, host 16 logical CPUs / 16.9 GB, heavy endpoints included)

| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |
|---|---|---|---|---|---|---|---|---|
| nominal | 25 | 1588 | 35.3 | 0 | 95.9% | 1463.5 | 38.1% | 80.0% |
| peak | 100 | 2804 | 62.3 | 2 | 201.5% | 1500.9 | 76.4% | 81.7% |
| stress | 250 | 2291 | 50.9 | 2 | 199.2% | 1532.3 | 70.9% | 82.6% |
| recovery | 25 | 1539 | 34.2 | 0 | 82.4% | 1531.7 | 54.7% | 81.8% |

**nominal (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 315 | 0 (0.00%) | 39.9 | 83.1 | 200.8 | 150/500/1000 | PASS |
| crm | 383 | 0 (0.00%) | 24.9 | 65.8 | 365.1 | 200/600/1200 | PASS |
| search | 170 | 0 (0.00%) | 48.8 | 176.1 | 222.6 | 300/800/1500 | PASS |
| warehouse | 280 | 0 (0.00%) | 24.9 | 180.8 | 803.1 | 400/1200/2500 | PASS |
| dashboard | 200 | 0 (0.00%) | 16.4 | 326.9 | 624.2 | 500/1500/3000 | PASS |
| report | 145 | 0 (0.00%) | 17.3 | 109.5 | 400.9 | 800/2500/5000 | PASS |
| sync | 54 | 0 (0.00%) | 375.8 | 714.2 | 758.9 | 400/1500/3000 | PASS |
| write | 41 | 0 (0.00%) | 91.2 | 180.9 | 919.4 | 250/800/1500 | PASS |

**peak (100 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 587 | 0 (0.00%) | 757.8 | 2526.1 | 3983.0 | 375/1250/2500 | FAIL p50,p95,p99 |
| crm | 642 | 0 (0.00%) | 629.5 | 2317.3 | 3800.8 | 500/1500/3000 | FAIL p50,p95,p99 |
| search | 267 | 0 (0.00%) | 756.4 | 2181.1 | 2766.5 | 750/2000/3750 | FAIL p50,p95 |
| warehouse | 440 | 0 (0.00%) | 803.1 | 2352.7 | 4012.1 | 1000/3000/6250 | PASS |
| dashboard | 398 | 0 (0.00%) | 631.7 | 2677.1 | 4403.0 | 1250/3750/7500 | PASS |
| report | 257 | 2 (0.78%) | 686.7 | 2448.8 | 3688.8 | 2000/6250/12500 | FAIL errors |
| sync | 123 | 0 (0.00%) | 1335.8 | 2958.5 | 3615.4 | 1000/3750/7500 | FAIL p50 |
| write | 90 | 0 (0.00%) | 1334.6 | 3125.5 | 4369.3 | 625/2000/3750 | FAIL p50,p95,p99 |

error breakdown: `{"report|GET /web-analytics/summary|ReadError": 2}`

**stress (250 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 487 | 0 (0.00%) | 3912.5 | 11693.4 | 15318.4 | - | - |
| crm | 526 | 0 (0.00%) | 3880.0 | 10767.7 | 13960.5 | - | - |
| search | 236 | 1 (0.42%) | 3916.8 | 10735.6 | 12511.4 | - | - |
| warehouse | 386 | 0 (0.00%) | 3974.5 | 10333.1 | 14926.6 | - | - |
| dashboard | 287 | 0 (0.00%) | 3982.0 | 10442.3 | 12738.3 | - | - |
| report | 212 | 0 (0.00%) | 3598.6 | 10229.7 | 13097.1 | - | - |
| sync | 89 | 0 (0.00%) | 4537.2 | 12137.0 | 14510.8 | - | - |
| write | 68 | 1 (1.47%) | 4116.0 | 11655.0 | 14087.0 | - | - |

error breakdown: `{"write|POST /crm-contacts|ReadError": 1, "search|GET /crm-contacts|RemoteProtocolError": 1}`

**recovery (25 users)** per class, ms (budget p50/p95/p99 for this tier in brackets):

| class | n | err | p50 | p95 | p99 | budget | verdict |
|---|---|---|---|---|---|---|---|
| list | 334 | 0 (0.00%) | 44.5 | 170.7 | 774.4 | 225/750/1500 | PASS |
| crm | 360 | 0 (0.00%) | 29.2 | 93.4 | 219.7 | 300/900/1800 | PASS |
| search | 151 | 0 (0.00%) | 76.7 | 195.1 | 838.8 | 450/1200/2250 | PASS |
| warehouse | 267 | 0 (0.00%) | 31.3 | 213.8 | 602.0 | 600/1800/3750 | PASS |
| dashboard | 195 | 0 (0.00%) | 17.5 | 229.4 | 549.7 | 750/2250/4500 | PASS |
| report | 127 | 0 (0.00%) | 22.3 | 478.9 | 691.9 | 1200/3750/7500 | PASS |
| sync | 46 | 0 (0.00%) | 32.9 | 641.7 | 667.3 | 600/2250/4500 | PASS |
| write | 59 | 0 (0.00%) | 102.5 | 215.9 | 780.4 | 375/1200/2250 | PASS |

