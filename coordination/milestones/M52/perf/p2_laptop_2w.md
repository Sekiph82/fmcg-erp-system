### p2_laptop_2w.json  (2026-12-14 12:42:15, code 6d61fde6, tree_dirty False, driver host 16 CPUs / 16.9 GB)

mix {'field': 300.0, 'factory': 50.0, 'hq': 10.0}, think {'field': [20.0, 60.0], 'factory': [10.0, 40.0], 'hq': [15.0, 60.0]} s, bell poll 60 s, 120 s per step after 30 s warm-up, budgets x1.0

**max users within budget: 360**; no step outside budget

| users | field/factory/hq | req/s | screens/min | errors | list p95 ms | search p95 ms | warehouse p95 ms | dashboard p95 ms | report p95 ms | write p95 ms | verdict | host CPU max | backend CPU max | containers CPU max |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 30 | 25/4/1 | 2.02 | 81.5 | 0 of 243 | 80.8 ok | 127.5 ok | 299.1 ok | 108.8 ok | 839.3 ok | 175.9 ok | PASS | 20.0% | 14.9% | m49-gate-pg 6.55% (1.053GiB / 7.611GiB) |
| 60 | 50/8/2 | 3.38 | 152.0 | 0 of 406 | 65.3 ok | 84.4 ok | 171.2 ok | 286.9 ok | 237.4 ok | 104.0 ok | PASS | 20.9% | 12.7% | m49-gate-pg 12.81% (1.078GiB / 7.611GiB) |
| 120 | 100/17/3 | 7.17 | 309.4 | 0 of 860 | 66.6 ok | 71.0 ok | 106.1 ok | 193.5 ok | 339.2 ok | 154.1 ok | PASS | 35.3% | 24.3% | m49-gate-pg 34.05% (1.169GiB / 7.611GiB) |
| 240 | 200/33/7 | 14.6 | 621.9 | 0 of 1752 | 152.9 ok | 231.1 ok | 98.3 ok | 239.8 ok | 714.3 ok | 265.8 ok | PASS | 47.0% | 86.5% | m49-gate-pg 54.21% (1.222GiB / 7.611GiB) |
| 360 | 300/50/10 | 21.71 | 936.5 | 0 of 2605 | 170.0 ok | 207.3 ok | 161.1 ok | 291.2 ok | 875.0 ok | 346.5 ok | PASS | 71.5% | 147.4% | m49-gate-pg 136.51% (1.221GiB / 7.611GiB) |

**30 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 8 | 0 | 38.4 | 205.2 | 205.2 | {"200": 8} |
| factory | inventory_overview | 4 | 0 | 108.5 | 113.6 | 113.6 | {"200": 12} |
| factory | production_execution | 2 | 0 | 72.5 | 81.7 | 81.7 | {"200": 4} |
| factory | production_plan_create | 2 | 0 | 132.4 | 145.9 | 145.9 | {"200": 4, "201": 2} |
| factory | production_plans | 3 | 0 | 50.4 | 90.3 | 90.3 | {"200": 3} |
| factory | quality_inspections | 8 | 0 | 47.6 | 118.5 | 118.5 | {"200": 8} |
| factory | shop_floor | 2 | 0 | 74.9 | 143.7 | 143.7 | {"200": 4} |
| factory | stock_movements | 2 | 0 | 94.9 | 376.3 | 376.3 | {"200": 6} |
| field | bell_poll | 48 | 0 | 41.3 | 71.4 | 86.1 | {"200": 48} |
| field | field_catalog_search | 19 | 0 | 67.7 | 127.5 | 128.5 | {"200": 19} |
| field | field_check_in | 11 | 0 | 93.3 | 221.2 | 221.2 | {"201": 11, "200": 11} |
| field | field_collect_invoices | 4 | 0 | 44.2 | 44.5 | 44.5 | {"200": 4} |
| field | field_open_app | 23 | 0 | 81.2 | 104.9 | 124.2 | {"200": 46} |
| field | field_order | 9 | 0 | 208.5 | 385.1 | 385.1 | {"200": 18, "201": 9} |
| field | field_route | 13 | 0 | 54.6 | 83.4 | 140.3 | {"200": 13} |
| hq | bell_poll | 2 | 0 | 43.2 | 51.6 | 51.6 | {"200": 2} |
| hq | finance_overview | 2 | 0 | 412.4 | 894.8 | 894.8 | {"200": 8} |
| hq | reports | 1 | 0 | 519.5 | 519.5 | 519.5 | {"200": 3} |

**60 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 15 | 0 | 42.9 | 52.0 | 61.1 | {"200": 15} |
| factory | inventory_overview | 8 | 0 | 109.8 | 128.7 | 128.7 | {"200": 24} |
| factory | production_execution | 4 | 0 | 75.8 | 86.5 | 86.5 | {"200": 8} |
| factory | production_plan_create | 2 | 0 | 103.9 | 104.4 | 104.4 | {"200": 4, "201": 2} |
| factory | production_plans | 3 | 0 | 41.1 | 46.2 | 46.2 | {"200": 3} |
| factory | quality_inspections | 15 | 0 | 46.0 | 65.3 | 89.0 | {"200": 15} |
| factory | quality_reports | 4 | 0 | 59.4 | 62.5 | 62.5 | {"200": 8} |
| factory | shop_floor | 1 | 0 | 101.4 | 101.4 | 101.4 | {"200": 2} |
| factory | stock_movements | 1 | 0 | 108.5 | 108.5 | 108.5 | {"200": 3} |
| field | bell_poll | 93 | 0 | 38.9 | 52.1 | 56.2 | {"200": 93} |
| field | field_catalog_search | 38 | 0 | 60.2 | 84.4 | 110.9 | {"200": 38} |
| field | field_check_in | 20 | 0 | 95.0 | 109.2 | 112.1 | {"201": 20, "200": 20} |
| field | field_collect_invoices | 8 | 0 | 51.0 | 63.2 | 63.2 | {"200": 8} |
| field | field_open_app | 21 | 0 | 75.4 | 83.3 | 113.5 | {"200": 42} |
| field | field_order | 11 | 0 | 184.5 | 250.6 | 250.6 | {"200": 22, "201": 11} |
| field | field_route | 50 | 0 | 50.9 | 71.9 | 76.6 | {"200": 50} |
| hq | bell_poll | 4 | 0 | 39.4 | 52.8 | 52.8 | {"200": 4} |
| hq | finance_overview | 1 | 0 | 350.7 | 350.7 | 350.7 | {"200": 4} |
| hq | home_dashboard | 2 | 0 | 309.2 | 374.8 | 374.8 | {"200": 4} |
| hq | inventory_valuation | 3 | 0 | 193.0 | 213.6 | 213.6 | {"200": 6} |

**120 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 34 | 0 | 40.5 | 56.3 | 106.0 | {"200": 34} |
| factory | inventory_overview | 15 | 0 | 94.5 | 110.0 | 125.2 | {"200": 45} |
| factory | production_execution | 8 | 0 | 73.5 | 199.4 | 199.4 | {"200": 16} |
| factory | production_plans | 8 | 0 | 49.9 | 203.8 | 203.8 | {"200": 8} |
| factory | quality_inspections | 26 | 0 | 41.9 | 62.2 | 99.8 | {"200": 26} |
| factory | quality_reports | 7 | 0 | 61.9 | 78.1 | 78.1 | {"200": 14} |
| factory | shop_floor | 4 | 0 | 83.2 | 137.9 | 137.9 | {"200": 8} |
| factory | stock_movements | 11 | 0 | 110.3 | 207.1 | 207.1 | {"200": 33} |
| field | bell_poll | 197 | 0 | 38.5 | 54.3 | 181.0 | {"200": 197} |
| field | field_catalog_search | 76 | 0 | 59.6 | 71.0 | 155.9 | {"200": 76} |
| field | field_check_in | 51 | 0 | 93.3 | 145.1 | 3827.4 | {"201": 51, "200": 51} |
| field | field_collect_invoices | 20 | 0 | 47.4 | 56.5 | 65.3 | {"200": 20} |
| field | field_open_app | 29 | 0 | 79.0 | 101.6 | 102.4 | {"200": 58} |
| field | field_order | 38 | 0 | 177.8 | 301.7 | 678.0 | {"200": 76, "201": 38} |
| field | field_route | 79 | 0 | 52.1 | 64.1 | 67.5 | {"200": 79} |
| hq | bell_poll | 6 | 0 | 43.1 | 113.8 | 113.8 | {"200": 6} |
| hq | finance_overview | 2 | 0 | 319.2 | 398.3 | 398.3 | {"200": 8} |
| hq | home_dashboard | 3 | 0 | 219.9 | 332.5 | 332.5 | {"200": 6} |
| hq | inventory_valuation | 1 | 0 | 226.5 | 226.5 | 226.5 | {"200": 2} |
| hq | kpi_daily | 1 | 0 | 178.9 | 178.9 | 178.9 | {"200": 1} |
| hq | receivables | 1 | 0 | 251.5 | 251.5 | 251.5 | {"200": 1} |
| hq | sales_invoices | 2 | 0 | 437.0 | 670.4 | 670.4 | {"200": 6} |

**240 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 66 | 0 | 56.3 | 106.5 | 417.6 | {"200": 66} |
| factory | inventory_overview | 33 | 0 | 167.6 | 257.6 | 964.9 | {"200": 99} |
| factory | production_execution | 8 | 0 | 112.1 | 153.4 | 153.4 | {"200": 16} |
| factory | production_plan_create | 4 | 0 | 162.1 | 207.8 | 207.8 | {"200": 8, "201": 4} |
| factory | production_plans | 14 | 0 | 64.8 | 108.4 | 114.9 | {"200": 14} |
| factory | quality_inspections | 44 | 0 | 64.9 | 93.3 | 101.8 | {"200": 44} |
| factory | quality_reports | 17 | 0 | 105.5 | 133.5 | 137.7 | {"200": 34} |
| factory | shop_floor | 16 | 0 | 138.6 | 286.5 | 294.5 | {"200": 32} |
| factory | stock_movements | 20 | 0 | 164.0 | 365.7 | 861.8 | {"200": 60} |
| field | bell_poll | 382 | 0 | 55.2 | 153.4 | 441.5 | {"200": 382} |
| field | field_catalog_search | 177 | 0 | 99.7 | 231.1 | 607.8 | {"200": 177} |
| field | field_check_in | 84 | 0 | 153.8 | 494.6 | 860.2 | {"201": 84, "200": 84} |
| field | field_collect_invoices | 45 | 0 | 71.5 | 473.1 | 1442.9 | {"200": 45} |
| field | field_open_app | 71 | 0 | 132.9 | 190.1 | 225.8 | {"200": 142} |
| field | field_order | 83 | 0 | 310.3 | 880.0 | 949.2 | {"200": 165, "201": 82} |
| field | field_route | 144 | 0 | 80.8 | 340.5 | 537.3 | {"200": 144} |
| hq | bell_poll | 11 | 0 | 74.2 | 157.0 | 157.0 | {"200": 11} |
| hq | finance_overview | 6 | 0 | 709.7 | 1752.0 | 1752.0 | {"200": 24} |
| hq | home_dashboard | 8 | 0 | 254.9 | 399.7 | 399.7 | {"200": 16} |
| hq | inventory_valuation | 1 | 0 | 456.1 | 456.1 | 456.1 | {"200": 2} |
| hq | kpi_daily | 5 | 0 | 211.7 | 312.1 | 312.1 | {"200": 5} |
| hq | receivables | 2 | 0 | 714.3 | 1601.7 | 1601.7 | {"200": 2} |
| hq | reports | 2 | 0 | 384.7 | 514.1 | 514.1 | {"200": 7} |
| hq | sales_invoices | 1 | 0 | 832.0 | 832.0 | 832.0 | {"200": 3} |

**360 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 100 | 0 | 47.2 | 121.3 | 492.5 | {"200": 100} |
| factory | inventory_overview | 47 | 0 | 142.3 | 624.8 | 868.0 | {"200": 141} |
| factory | production_execution | 14 | 0 | 101.8 | 169.0 | 612.9 | {"200": 28} |
| factory | production_plan_create | 3 | 0 | 178.1 | 193.5 | 193.5 | {"200": 6, "201": 3} |
| factory | production_plans | 23 | 0 | 56.2 | 226.4 | 863.8 | {"200": 23} |
| factory | quality_inspections | 70 | 0 | 57.8 | 107.6 | 145.4 | {"200": 70} |
| factory | quality_reports | 31 | 0 | 77.8 | 693.2 | 1807.1 | {"200": 62} |
| factory | shop_floor | 27 | 0 | 127.7 | 360.1 | 371.7 | {"200": 54} |
| factory | stock_movements | 29 | 0 | 164.1 | 644.3 | 658.9 | {"200": 87} |
| field | bell_poll | 584 | 0 | 47.3 | 134.2 | 768.6 | {"200": 584} |
| field | field_catalog_search | 222 | 0 | 77.3 | 207.3 | 357.0 | {"200": 222} |
| field | field_check_in | 130 | 0 | 122.1 | 691.7 | 1995.9 | {"200": 130, "201": 129} |
| field | field_collect_invoices | 80 | 0 | 59.2 | 156.8 | 216.5 | {"200": 80} |
| field | field_open_app | 98 | 0 | 115.0 | 1075.7 | 1808.0 | {"200": 196} |
| field | field_order | 117 | 0 | 240.2 | 613.7 | 2136.6 | {"200": 234, "201": 117} |
| field | field_route | 245 | 0 | 62.3 | 165.0 | 600.3 | {"200": 245} |
| hq | bell_poll | 20 | 0 | 43.5 | 81.2 | 103.7 | {"200": 20} |
| hq | finance_overview | 6 | 0 | 491.0 | 970.5 | 970.5 | {"200": 24} |
| hq | home_dashboard | 9 | 0 | 268.4 | 2656.6 | 2656.6 | {"200": 18} |
| hq | inventory_valuation | 2 | 0 | 229.7 | 2126.0 | 2126.0 | {"200": 4} |
| hq | kpi_daily | 3 | 0 | 256.1 | 266.9 | 266.9 | {"200": 3} |
| hq | receivables | 7 | 0 | 350.0 | 890.1 | 890.1 | {"200": 7} |
| hq | reports | 1 | 0 | 2514.0 | 2514.0 | 2514.0 | {"200": 3} |
| hq | sales_invoices | 5 | 0 | 529.5 | 839.8 | 839.8 | {"200": 15} |

successful writes (whole run): {"POST /field/visits": 331, "POST /production/plans/": 14, "POST /field/orders": 294}

