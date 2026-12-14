### p2_laptop_4w.json  (2026-12-14 13:01:12, code 6d61fde6, tree_dirty False, driver host 16 CPUs / 16.9 GB)

mix {'field': 300.0, 'factory': 50.0, 'hq': 10.0}, think {'field': [20.0, 60.0], 'factory': [10.0, 40.0], 'hq': [15.0, 60.0]} s, bell poll 60 s, 120 s per step after 30 s warm-up, budgets x1.0

**max users within budget: 360**; no step outside budget

| users | field/factory/hq | req/s | screens/min | errors | list p95 ms | search p95 ms | warehouse p95 ms | dashboard p95 ms | report p95 ms | write p95 ms | verdict | host CPU max | backend CPU max | containers CPU max |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 30 | 25/4/1 | 1.87 | 79.0 | 0 of 224 | 81.0 ok | 102.0 ok | 230.7 ok | 683.7 ok | 29.5 ok | 163.6 ok | PASS | 36.1% | 9.4% | m49-gate-pg 3.74% (941MiB / 7.611GiB) |
| 60 | 50/8/2 | 3.5 | 153.0 | 0 of 420 | 123.3 ok | 131.8 ok | 120.0 ok | 295.1 ok | 284.9 ok | 223.1 ok | PASS | 51.1% | 29.0% | m49-gate-pg 14.45% (964.1MiB / 7.611GiB) |
| 120 | 100/17/3 | 7.44 | 312.5 | 0 of 893 | 76.2 ok | 98.6 ok | 50.4 ok | 299.4 ok | 416.9 ok | 123.9 ok | PASS | 35.5% | 24.2% | m49-gate-pg 14.84% (946.7MiB / 7.611GiB) |
| 240 | 200/33/7 | 14.77 | 632.4 | 0 of 1773 | 80.5 ok | 97.6 ok | 192.9 ok | 287.0 ok | 635.6 ok | 163.3 ok | PASS | 36.5% | 69.6% | m49-gate-pg 49.04% (983.1MiB / 7.611GiB) |
| 360 | 300/50/10 | 21.67 | 950.0 | 0 of 2600 | 75.2 ok | 106.0 ok | 68.3 ok | 239.8 ok | 497.8 ok | 135.7 ok | PASS | 39.7% | 66.2% | m49-gate-pg 96.3% (1013MiB / 7.611GiB) |

**30 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 8 | 0 | 34.4 | 104.9 | 104.9 | {"200": 8} |
| factory | inventory_overview | 1 | 0 | 197.2 | 197.2 | 197.2 | {"200": 3} |
| factory | production_execution | 2 | 0 | 88.7 | 129.0 | 129.0 | {"200": 4} |
| factory | production_plan_create | 1 | 0 | 121.6 | 121.6 | 121.6 | {"200": 2, "201": 1} |
| factory | production_plans | 1 | 0 | 54.9 | 54.9 | 54.9 | {"200": 1} |
| factory | quality_inspections | 7 | 0 | 44.0 | 84.6 | 84.6 | {"200": 7} |
| factory | quality_reports | 2 | 0 | 67.4 | 78.7 | 78.7 | {"200": 4} |
| factory | shop_floor | 2 | 0 | 53.8 | 142.7 | 142.7 | {"200": 4} |
| factory | stock_movements | 6 | 0 | 113.6 | 296.4 | 296.4 | {"200": 18} |
| field | bell_poll | 47 | 0 | 41.8 | 57.9 | 81.0 | {"200": 47} |
| field | field_catalog_search | 19 | 0 | 61.6 | 102.0 | 133.0 | {"200": 19} |
| field | field_check_in | 11 | 0 | 122.4 | 208.9 | 208.9 | {"201": 11, "200": 11} |
| field | field_collect_invoices | 5 | 0 | 54.3 | 86.3 | 86.3 | {"200": 5} |
| field | field_open_app | 18 | 0 | 83.7 | 96.5 | 105.1 | {"200": 36} |
| field | field_order | 6 | 0 | 207.6 | 275.8 | 275.8 | {"200": 12, "201": 6} |
| field | field_route | 17 | 0 | 54.8 | 118.3 | 173.8 | {"200": 17} |
| hq | bell_poll | 2 | 0 | 53.7 | 54.6 | 54.6 | {"200": 2} |
| hq | home_dashboard | 2 | 0 | 329.6 | 747.5 | 747.5 | {"200": 4} |
| hq | inventory_valuation | 1 | 0 | 259.3 | 259.3 | 259.3 | {"200": 2} |

**60 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 16 | 0 | 51.5 | 122.9 | 202.5 | {"200": 16} |
| factory | inventory_overview | 7 | 0 | 146.9 | 266.4 | 266.4 | {"200": 21} |
| factory | production_execution | 6 | 0 | 120.1 | 221.2 | 221.2 | {"200": 12} |
| factory | production_plan_create | 2 | 0 | 197.2 | 266.9 | 266.9 | {"200": 4, "201": 2} |
| factory | production_plans | 1 | 0 | 43.5 | 43.5 | 43.5 | {"200": 1} |
| factory | quality_inspections | 9 | 0 | 90.7 | 162.5 | 162.5 | {"200": 9} |
| factory | quality_reports | 5 | 0 | 70.3 | 102.0 | 102.0 | {"200": 10} |
| factory | shop_floor | 4 | 0 | 167.5 | 349.0 | 349.0 | {"200": 8} |
| factory | stock_movements | 3 | 0 | 147.1 | 184.3 | 184.3 | {"200": 9} |
| field | bell_poll | 95 | 0 | 46.0 | 86.1 | 151.6 | {"200": 95} |
| field | field_catalog_search | 38 | 0 | 73.2 | 131.8 | 148.7 | {"200": 38} |
| field | field_check_in | 24 | 0 | 129.8 | 231.5 | 304.1 | {"201": 24, "200": 24} |
| field | field_collect_invoices | 12 | 0 | 69.7 | 99.2 | 250.1 | {"200": 12} |
| field | field_open_app | 14 | 0 | 137.2 | 206.1 | 227.7 | {"200": 28} |
| field | field_order | 15 | 0 | 231.9 | 513.0 | 532.5 | {"200": 30, "201": 15} |
| field | field_route | 45 | 0 | 66.5 | 121.0 | 136.7 | {"200": 45} |
| hq | bell_poll | 4 | 0 | 66.2 | 68.9 | 68.9 | {"200": 4} |
| hq | finance_overview | 1 | 0 | 399.8 | 399.8 | 399.8 | {"200": 4} |
| hq | home_dashboard | 1 | 0 | 488.2 | 488.2 | 488.2 | {"200": 2} |
| hq | inventory_valuation | 1 | 0 | 224.8 | 224.8 | 224.8 | {"200": 2} |
| hq | kpi_daily | 1 | 0 | 295.1 | 295.1 | 295.1 | {"200": 1} |
| hq | receivables | 1 | 0 | 279.1 | 279.1 | 279.1 | {"200": 1} |
| hq | reports | 1 | 0 | 845.3 | 845.3 | 845.3 | {"200": 3} |

**120 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 34 | 0 | 39.7 | 57.8 | 67.0 | {"200": 34} |
| factory | inventory_overview | 16 | 0 | 114.8 | 146.3 | 179.5 | {"200": 46} |
| factory | production_execution | 5 | 0 | 93.2 | 192.7 | 192.7 | {"200": 10} |
| factory | production_plan_create | 1 | 0 | 114.9 | 114.9 | 114.9 | {"200": 2, "201": 1} |
| factory | production_plans | 5 | 0 | 43.3 | 50.7 | 50.7 | {"200": 5} |
| factory | quality_inspections | 24 | 0 | 46.3 | 78.7 | 739.8 | {"200": 24} |
| factory | quality_reports | 15 | 0 | 69.4 | 95.9 | 117.8 | {"200": 30} |
| factory | shop_floor | 6 | 0 | 99.1 | 154.2 | 154.2 | {"200": 12} |
| factory | stock_movements | 9 | 0 | 112.3 | 138.8 | 138.8 | {"200": 27} |
| field | bell_poll | 195 | 0 | 39.1 | 61.1 | 83.3 | {"200": 195} |
| field | field_catalog_search | 66 | 0 | 62.0 | 98.6 | 117.7 | {"200": 66} |
| field | field_check_in | 39 | 0 | 101.1 | 147.9 | 176.9 | {"201": 39, "200": 39} |
| field | field_collect_invoices | 24 | 0 | 51.6 | 89.4 | 95.5 | {"200": 24} |
| field | field_open_app | 44 | 0 | 91.3 | 158.5 | 252.7 | {"200": 88} |
| field | field_order | 47 | 0 | 190.0 | 275.6 | 301.1 | {"200": 94, "201": 47} |
| field | field_route | 80 | 0 | 55.1 | 86.7 | 102.6 | {"200": 80} |
| hq | bell_poll | 6 | 0 | 43.6 | 67.2 | 67.2 | {"200": 6} |
| hq | finance_overview | 2 | 0 | 501.5 | 883.8 | 883.8 | {"200": 8} |
| hq | home_dashboard | 2 | 0 | 350.6 | 645.0 | 645.0 | {"200": 4} |
| hq | kpi_daily | 2 | 0 | 207.1 | 279.9 | 279.9 | {"200": 2} |
| hq | reports | 2 | 0 | 362.5 | 554.5 | 554.5 | {"200": 7} |
| hq | sales_invoices | 1 | 0 | 711.2 | 711.2 | 711.2 | {"200": 3} |

**240 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 66 | 0 | 41.7 | 62.2 | 163.0 | {"200": 66} |
| factory | inventory_overview | 35 | 0 | 104.8 | 160.0 | 210.8 | {"200": 105} |
| factory | production_execution | 13 | 0 | 89.1 | 155.9 | 213.8 | {"200": 26} |
| factory | production_plan_create | 3 | 0 | 121.1 | 174.2 | 174.2 | {"200": 6, "201": 3} |
| factory | production_plans | 15 | 0 | 44.7 | 108.9 | 3013.3 | {"200": 15} |
| factory | quality_inspections | 40 | 0 | 50.0 | 86.6 | 196.7 | {"200": 40} |
| factory | quality_reports | 20 | 0 | 65.2 | 182.0 | 249.6 | {"200": 40} |
| factory | shop_floor | 13 | 0 | 96.3 | 136.8 | 940.3 | {"200": 26} |
| factory | stock_movements | 21 | 0 | 116.5 | 253.1 | 374.4 | {"200": 63} |
| field | bell_poll | 391 | 0 | 40.9 | 66.9 | 89.9 | {"200": 391} |
| field | field_catalog_search | 149 | 0 | 62.3 | 97.6 | 166.9 | {"200": 149} |
| field | field_check_in | 93 | 0 | 107.3 | 160.0 | 242.5 | {"201": 93, "200": 93} |
| field | field_collect_invoices | 40 | 0 | 48.1 | 88.5 | 260.6 | {"200": 40} |
| field | field_open_app | 80 | 0 | 82.3 | 147.3 | 203.7 | {"200": 160} |
| field | field_order | 64 | 0 | 212.6 | 417.7 | 617.6 | {"200": 128, "201": 64} |
| field | field_route | 182 | 0 | 56.6 | 100.9 | 198.4 | {"200": 182} |
| hq | bell_poll | 14 | 0 | 47.4 | 55.1 | 73.3 | {"200": 14} |
| hq | finance_overview | 7 | 0 | 448.9 | 1133.3 | 1133.3 | {"200": 28} |
| hq | home_dashboard | 5 | 0 | 305.6 | 418.9 | 418.9 | {"200": 10} |
| hq | inventory_valuation | 3 | 0 | 235.4 | 308.1 | 308.1 | {"200": 6} |
| hq | kpi_daily | 3 | 0 | 282.5 | 287.0 | 287.0 | {"200": 3} |
| hq | receivables | 2 | 0 | 288.5 | 4731.8 | 4731.8 | {"200": 2} |
| hq | reports | 3 | 0 | 378.0 | 416.1 | 416.1 | {"200": 11} |
| hq | sales_invoices | 3 | 0 | 555.4 | 751.6 | 751.6 | {"200": 9} |

**360 users: per screen** (screen time = all calls of the screen in sequence, ms)

| class | screen | screens | with error | p50 | p95 | p99 | call statuses |
|---|---|---|---|---|---|---|---|
| factory | bell_poll | 100 | 0 | 39.4 | 72.0 | 106.1 | {"200": 100} |
| factory | inventory_overview | 43 | 0 | 100.9 | 150.2 | 1100.4 | {"200": 129} |
| factory | production_execution | 13 | 0 | 82.2 | 103.1 | 117.8 | {"200": 26} |
| factory | production_plan_create | 2 | 0 | 113.6 | 142.9 | 142.9 | {"200": 4, "201": 2} |
| factory | production_plans | 22 | 0 | 50.4 | 107.0 | 145.9 | {"200": 22} |
| factory | quality_inspections | 83 | 0 | 46.7 | 65.9 | 73.3 | {"200": 83} |
| factory | quality_reports | 31 | 0 | 66.6 | 102.4 | 106.0 | {"200": 62} |
| factory | shop_floor | 20 | 0 | 85.0 | 148.5 | 258.0 | {"200": 40} |
| factory | stock_movements | 35 | 0 | 121.7 | 155.8 | 197.4 | {"200": 105} |
| field | bell_poll | 585 | 0 | 40.3 | 62.7 | 80.9 | {"200": 585} |
| field | field_catalog_search | 242 | 0 | 60.8 | 106.0 | 146.1 | {"200": 242} |
| field | field_check_in | 155 | 0 | 100.6 | 167.1 | 243.3 | {"201": 155, "200": 155} |
| field | field_collect_invoices | 90 | 0 | 49.4 | 77.4 | 90.8 | {"200": 90} |
| field | field_open_app | 82 | 0 | 80.2 | 129.0 | 133.5 | {"200": 164} |
| field | field_order | 100 | 0 | 192.1 | 320.5 | 498.4 | {"200": 200, "201": 100} |
| field | field_route | 245 | 0 | 56.6 | 98.5 | 128.2 | {"200": 245} |
| hq | bell_poll | 20 | 0 | 44.9 | 58.2 | 66.3 | {"200": 20} |
| hq | finance_overview | 3 | 0 | 435.4 | 1268.6 | 1268.6 | {"200": 12} |
| hq | home_dashboard | 9 | 0 | 199.7 | 607.3 | 607.3 | {"200": 18} |
| hq | inventory_valuation | 1 | 0 | 258.1 | 258.1 | 258.1 | {"200": 2} |
| hq | kpi_daily | 8 | 0 | 211.9 | 273.9 | 273.9 | {"200": 8} |
| hq | receivables | 2 | 0 | 262.7 | 264.9 | 264.9 | {"200": 2} |
| hq | reports | 4 | 0 | 513.0 | 737.7 | 737.7 | {"200": 14} |
| hq | sales_invoices | 5 | 0 | 182.0 | 622.1 | 622.1 | {"200": 15} |

successful writes (whole run): {"POST /production/plans/": 12, "POST /field/visits": 372, "POST /field/orders": 268}

