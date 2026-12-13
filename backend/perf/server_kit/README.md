# Server perf kit

Measures how many people the ERP serves on the real server before response times leave the budgets in
`docs/PERFORMANCE_BUDGETS.md`. It runs the production images (`docker-compose.prod.yml`) as a separate **staging** stack with
its own disposable database `m52_perf`, fills it with synthetic POVU home-care data and drives it with realistic users.
**Never point it at production data.**

## What it simulates

| class | default users | screens (real pages, see `profile_driver.py`) | think time |
|---|---|---|---|
| field (Kenya reps, moto riders) | 300 | field app: my day, check-in (POST visit), catalogue search, order (POST order), open invoices | 20-60 s |
| factory (production, quality, warehouse) | 50 | production plans (+ create), execution, shop floor, QC inspections/reports, stock, movements | 10-40 s |
| hq (Turkey: finance, reports) | 10 | home dashboard, finance overview, receivables, analytics reports, invoices, valuation, KPIs | 15-60 s |

Every user has its own login (seeded `perf_field_0001` ... with the role a real user of that class has) and the notification bell
polls once a minute, as in the browser. The 300/50/10 split is the owner's estimate: change it with `MIX=` and the seed sizes
with `FIELD_N= FACTORY_N= HQ_N=`.

## Preconditions

1. A **separate checkout** of this repository on the server (for example `/opt/fmcg-erp-perf`), with no `.env.production` in
   it. `docker-compose.prod.yml` loads `.env.production` when present, and production provider keys (M-Pesa, SMS, mail) must
   never reach the perf stack. The kit refuses to run when that file exists.
2. Docker with compose v2; about 4 GB free disk for the synthetic database; python3 with `httpx` and `psutil` on the host
   (`python3 -m pip install --user httpx psutil`).
3. Run it when the server is otherwise idle (before go-live, or in a maintenance window): the kit loads the same CPUs, disk and
   memory that production uses.

`init` creates `.env.staging` with fresh random secrets (`scripts/make_staging_env.py`, never printed), database `m52_perf`,
application role `m52perf_app`. The stack runs as compose project `fmcg-erp-perf`, so its containers and volumes are separate
from production; the backend listens on `127.0.0.1:18000` only.

## One command

```bash
cd /opt/fmcg-erp-perf
WEB_CONCURRENCY=2 backend/perf/server_kit/run_server_kit.sh        # init, up, seed, settle 5 min, ramp, report, integrity, down -v
```

Steps one by one (keep `OUT` the same across them): `OUT=~/fmcg-erp-perf-results/try1 run_server_kit.sh init|up|seed|run|report|down`.
`KEEP=1` keeps the stack and its seeded database after the run (the seed takes several minutes, so keep it when you compare
settings; `up` again after changing `WEB_CONCURRENCY`, then `seed` only mints new tokens and `run`, `report`).

Default ramp: `STEPS=60,120,240,360,480,600` total users, `STEP_S=180` s measured per step after `WARMUP_S=60` s, users added
on top of the previous step. About 25 minutes plus seeding. Results in `~/fmcg-erp-perf-results/<timestamp>/`:
`profile.md` (tables), `profile.json` (raw, with code SHA and host), `integrity.json` (no data lost or duplicated).

## Reading the result

* **Capacity curve**: the first table, one row per step: requests/s, screens/min, errors, p95 per budget class with `ok` or
  `FAIL(p50,p95,p99,errors)`, CPU of host, backend, worker and database containers.
  `max users within budget` is the largest step where every class stayed inside budget.
* **Which class fails first**: the `first step outside budget` line names it. Per-screen tables show which page is slow.
  - `report` / `dashboard` first, database CPU high: heavy HQ queries; add database CPU/RAM or move reports to a replica.
  - all classes slow together, backend container at its CPU limit (200% = 2 cores) while the database is idle: add web workers.
  - errors that are timeouts with low CPU everywhere: connection pool exhausted (see below).
  - host RAM above 90%: the server is too small for the containers' memory limits.
* **What to change**
  - Web workers: `WEB_CONCURRENCY` (gunicorn workers, about one per core given to the backend). `docker-compose.prod.yml` caps
    the backend at 2 CPUs / 1 GB: more workers need a higher cap (an override file with `deploy.resources.limits`); each
    worker loads the whole application, so check the container memory column before adding more.
  - Database pool: each web worker opens up to `DATABASE_POOL_SIZE + DATABASE_MAX_OVERFLOW` (20 + 20 in the prod compose)
    connections; workers x 40 + the background worker must stay below PostgreSQL `max_connections` (100 by default). At 4
    workers lower the pool to 10 + 10 or raise `max_connections`.
  - Server size: the database container is capped at 2 CPUs / 1 GB; with 25k customers and 250k orders it needs more memory
    for the reports to stay in cache. Raise its limits before buying a bigger server, then re-run.
* Re-run after every change and compare `max users within budget`.

## Sizing note: users are not requests per second

A person on a phone opens a screen, reads it, walks to the next shop, types an order. Between two screens there is "think
time" (20-60 s for a rep). One screen is 1-4 API calls. So 300 reps on site produce roughly
300 users / 40 s average think x about 2 calls = **15 requests per second**, plus the bell (300 / 60 s = 5/s), not 300 requests
per second. 360 users in the default mix are about 20-25 requests/s. The capacity question is therefore how many such users the
server carries while each request still meets its budget, which is what the ramp measures. If your users think faster (busy
order desk) lower `THINK`; the request rate rises in proportion.

## Notes

* The kit writes only to `m52_perf`: perf users, routes, visits, DRAFT field orders (`offline_id field:pfk-...`) and DRAFT
  production plans (`PERF-PP-...`). The integrity check subtracts the field orders from the seed counts.
* The driver uses one access token per user (8 h lifetime), minted inside the backend container; the tokens file is mode 600
  and deleted after the run. HQ users hold finance rights, so the seed enrols the TOTP flag for them as `perf/mint_token.py` does.
* Measure from the server itself (the driver runs on the host); Kenya mobile network latency comes on top and is not included.
