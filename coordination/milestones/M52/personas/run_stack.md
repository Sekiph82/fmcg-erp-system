# Running the persona matrix against a local stack (M52.S02.T002)

Everything below is local and disposable. Never point it at localhost:5432 (dev DB) or the dev Redis (6379).
Ports used in the proof run: backend **8262** (8252 was already taken by another agent's uvicorn; any free port works), frontend **3252**, Redis **46380**, Postgres container `m49-gate-pg` on 25432.

## 1. Database (one-off; the proof DB `m52_walk` was left in place)

```bash
docker exec m49-gate-pg createdb -U postgres -T m51_tmpl m52_walk
cd backend
export DATABASE_URL="postgresql+asyncpg://postgres:postgres@127.0.0.1:25432/m52_walk"
alembic upgrade head                      # m51_tmpl is at 0081; head had 0086 on 2026-11-27
export M52_PERSONA_PASSWORD='<choose a 10+ char synthetic password>'   # same value in every shell below
export M52_PERSONA_TOTP_SEED='<base32 secret, e.g. JBSWY3DPEHPK3PXP>'  # used by owner, admin and finance roles
cd .. && python backend/scripts/seed_personas.py        # idempotent; re-run after changing the password
```

Re-seed whenever you change the password or TOTP seed (it re-applies both). Re-generate the matrix after any permission,
nav or tab change: `PYTHONIOENCODING=utf-8 python backend/scripts/persona_matrix.py` (this also rewrites
`frontend/src/lib/routeGuards.generated.ts` and resets the cell statuses in `matrix.json`; the per-cell results live in `results/`).

## 2. Services

```bash
docker run -d --name m52walk-redis -p 127.0.0.1:46380:6379 redis:7-alpine

cd backend
export REDIS_URL="redis://127.0.0.1:46380/0" PROVIDER_EGRESS=local \
       BACKEND_CORS_ORIGINS='["http://localhost:3252","http://127.0.0.1:3252"]'
python -m uvicorn app.main:app --port 8262 --host 127.0.0.1 &

cd ../frontend
NEXT_DIST_DIR=.next-m52walk NEXT_PUBLIC_API_URL=http://localhost:8262 npx next dev --port 3252 &
```

Notes
- `BACKEND_CORS_ORIGINS` must contain the frontend origin or every login is refused ("Cross-site state-changing request blocked").
- On Windows two processes can bind the same port without an error; check `netstat -ano | grep :8262` shows one listener.
- `next dev` compiles each page on first visit (10-30 s). The first pass over a persona is slow; later passes are fast. A production build
  (`NEXT_DIST_DIR=.next-m52walk npx next build && npx next start --port 3252`) is much faster for a full run.
- `next dev` edits `frontend/tsconfig.json` (adds the dist dir to `include`): revert it with `git checkout -p frontend/tsconfig.json` or edit the two lines out.

## 3. Driver

```bash
cd frontend
export E2E_BASE_URL=http://localhost:3252 E2E_API_URL=http://localhost:8262
node e2e/persona-matrix.mjs --persona sales_manager,portal_customer_buyer --locale en,sw --viewport desktop,mobile --workers 3
```

| Flag | Meaning |
|---|---|
| `--persona` | `all`, staff role names (`sales_manager`), persona ids (`S.sales_manager`, `M52.S02.T045.P19`) or external keys (`portal_customer_buyer`) |
| `--locale`, `--viewport` | subsets of `en,sw,tr` and `desktop,mobile` (desktop 1280x800, mobile 375x812 touch) |
| `--workers N` | parallel (persona x locale x viewport) jobs, one browser context each |
| `--screen text` | only rows whose id contains the text; `--limit N` caps rows per job (smoke runs) |
| `--retry` / `--force` | redo FAIL/BLOCKED cells / redo everything. Default: resume, skipping every cell already recorded |
| `--no-sweep`, `--no-shots` | skip the safe button sweep / the JPEG screenshots |
| `--merge-matrix` | copy the statuses into `matrix.json` cells (otherwise `results/` is the only record) |

Output: `results/<persona>.json` (every cell: status, reason, ms, screenshot path, sweep log), `results/shots/<persona>/<locale>-<viewport>/<screen>.jpg`
(JPEG quality 50, 1280 px wide at most), `results/_last_run.json`.

What is automated (statuses: PASS, FAIL, BLOCKED, ACTION_VISIBLE_ONLY):
- **Routes and tabs**: ALLOW rows open the route/tab (no error boundary, no 401/403/5xx from the API, no uncaught page error, non-empty main), then a button sweep in which every non-GET API call is aborted. DENY rows must redirect, show access-denied, or lack the tab button.
- **Dynamic `[id]` routes**: the id is taken from the parent list (links, or the first `id` in the list's API response) and cached in `results/_ids.json`; DENY rows use a fixed fake id (the guard refuses before any fetch). A route whose parent list is empty is BLOCKED with that reason (seed a record to cover it).
- **Action rows**: the guard's label (English key) is translated with `staff_ui.json` for the cell's locale. ALLOW: the control must be visible and enabled; it is clicked unless its label is destructive/external, and PASS means a dialog/form opened (closed with Cancel/Escape, never submitted). Visible but no dialog, or a destructive label = `ACTION_VISIBLE_ONLY`. DENY: must be hidden/disabled, and only counts when an ALLOW run already saw the same label (`results/_actions_seen.json`), otherwise BLOCKED. Rows with no label in source, or a runtime permission expression, are BLOCKED.
- **Global rows**: login, 2FA challenge, home, menu (the real sidebar against the matrix), locale-switch persistence (switch, reload, storage and html lang), sign-out (back to login, protected route refused, back button shows no data), offline/reconnect for field personas (`context.setOffline`; the app has no client-side action queue on the field page, so the behaviour is recorded: page keeps rendering, banner present or not, page recovers online).
- **Partner portals**: tabs by position, cross-realm denial, foreign-record API probes. Order/claim action rows are not automated.
- **Public/token personas**: anonymous contexts. Static routes load clean; `<bad token>` probes must give a not-found/invalid state without 5xx or page errors; token routes use `results/_tokens.json`, written by `seed_personas.py` (`/kb/[slug]`, `/nps/[token]`; the NPS link is single-use, so re-run the seed before each full run). Booking, lead form, CMS site, signed media, chat message and Mailpit e-mail verification are not seeded: BLOCKED with the reason.
- **Token personas**: `api_client_pat` mints an `mcp.read` PAT through the API, calls `/api/v1/mcp`, and checks the general API refuses it; `addin_user` mints `crm.addin` and calls `/crm-addin/whoami`. SSO, impersonation and company-member rows need a second user or an IdP simulator: BLOCKED.
- **Field/ESS shell**: tab count/order by capability, stop modes (check in, shelf, order, collect) open without submitting. Trip start, POD, M-Pesa STK, van stock, collection record: BLOCKED (need data and a submit).
Not automated: locale text correctness and visual clipping (look at the JPEGs).

## 3b. Full gate run: command and wall-clock estimate

```bash
cd frontend
export E2E_BASE_URL=http://localhost:3252 E2E_API_URL=http://localhost:8262 M52_PERSONA_PASSWORD=... M52_PERSONA_TOTP_SEED=...
python ../backend/scripts/seed_personas.py          # fresh single-use NPS link in results/_tokens.json
node e2e/persona-matrix.mjs --persona all --locale en,sw,tr --viewport desktop,mobile --workers 6 --merge-matrix
# interrupted? run it again: finished cells are skipped. Redo failures after fixes: add --retry
```

Measured on this machine (warm `next dev`, 4 parallel jobs): 166 rows of one staff persona x locale x viewport took about 13 minutes, i.e. about 4.7 s per row per worker; the 5-persona tr proof (9 busy jobs, 1,062 cells) took 16 minutes; a retry pass over only failed/blocked rows took 3 minutes.
The full matrix is about 10,000 runnable rows x 6 locale/viewport cells = about 60,000 cells.
- `next dev`, 4 workers: about 60,000 x 4.7 s / 4 = **about 20 hours**. Not recommended.
- Production build (`NEXT_DIST_DIR=.next-m52walk npx next build && npx next start --port 3252`), **6 workers**: **about 4-5 hours** (assumes pages load about 3x faster than dev; not measured, so check the first persona's rate and scale). Owner and the other wide roles are the long jobs; start with `--persona owner,admin,ceo,coo,cto,data_manager` so they do not end up last.
- More than 6 workers on one Postgres/Redis and one Next server mostly adds renderer crashes (the driver re-opens a crashed tab and retries once, and records it if it crashes twice). If the gate allows it, shard by locale with `--locale sw` on a second stack for a near-linear speed-up.
- Cells that stay BLOCKED by design: records that do not exist in the DB (BOM, documents, NPD, payroll runs, trade spend, visits), control labels not present in source, DENY actions with no ALLOW sighting, SSO/impersonation/company-member flows, booking/lead-form/CMS/chat/e-mail verification (no fixtures). Seed those records to turn them into PASS.

## 4. Tear down

```bash
docker rm -f m52walk-redis
# stop uvicorn and next dev; rm -rf frontend/.next-m52walk
# the DB: docker exec m49-gate-pg dropdb -U postgres m52_walk   (kept after the proof run so the gate can reuse it)
```
