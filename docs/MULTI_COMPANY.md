# Multi-company row-level tenancy (M52.S01.T017)

One database, many companies. Every business table carries a `company_id`, and PostgreSQL itself refuses to show or accept a row
of another company. A single-company installation keeps working unchanged.

## How it works

| Piece | Where |
|---|---|
| Which tables are global, everything else is tenant | `backend/app/db/tenancy.py` (reasons per table in `coordination/milestones/M52/tenancy/TABLE_CLASSIFICATION.md`) |
| Schema, backfill, policies, unique keys | migration `20261202_0088_m52_tenancy.py` |
| The active company of a task, transaction stamping | `backend/app/core/tenant_context.py` |
| Request resolution (staff, API tokens) | `get_current_user` -> `resolve_company_id` in `backend/app/core/deps.py` |
| Per-company jobs | `for_each_company(fn)` and `async for _ in each_company()` in `tenant_context.py` |
| Company switcher | `frontend/src/components/CompanySwitcher.tsx` (lists `GET /api/v1/companies/mine`), `X-Company-Id` header and `erp_company` cookie set in `frontend/src/lib/api.ts` |

* Each tenant table has `company_id uuid NOT NULL DEFAULT app_default_company_id()`, an index, and
  `ENABLE` + `FORCE ROW LEVEL SECURITY` with one policy:
  `USING (current_setting('app.bypass_rls', true) = 'on' OR company_id = nullif(current_setting('app.company_id', true), '')::uuid)`
  and the same `WITH CHECK`. A write into another company fails with SQLSTATE 42501 (the API answers 403 `wrong_company`);
  reading or updating another company's id simply finds nothing (404 / 0 rows).
* Every transaction of the application engine starts with `set_config('app.company_id', ..., true)` and
  `set_config('app.bypass_rls', ..., true)`. Both are transaction-local, so a pooled connection never carries a company into the next
  borrower. This covers ORM, `text()`, `exec_driver_sql` and `engine.connect()` alike (hook on the engine `begin` event).
* With no company set the **default company** is used (`companies.is_default`, else the oldest active one). Scripts, tests and
  single-company installs therefore need no change. `app_default_company_id()` is also the column default, so a raw SQL `INSERT`
  without a company lands in the default company.
* **A multi-company job must say so.** A job that runs without `for_each_company` / `each_company` only ever touches the default
  company. All lifespan loops and every hub-tick stage were changed (list below).

## Which company does a request act for

1. staff session / bearer token (`get_current_user`, add-in and personal access tokens): `X-Company-Id` header, else the
   `erp_company` cookie, else the user's default `UserCompanyAccess`. The choice is validated against `UserCompanyAccess`; a superuser
   may pick any active company; anything else (unknown id, no access, malformed id, inactive company) is **403**. A user with no access
   row is allowed the default company only on a single-company installation (otherwise 403). New users get the creator's company; the
   migration granted every existing user the default company.
2. portal / supplier realm, public pages, webhooks, provider callbacks, signed URLs, MQTT messages: the company is **never taken from the
   client**. These requests start in *public scope* (RLS bypassed for the lookup of the token / slug / signature row). The first tenant
   row the handler loads through the ORM pins the request, and the open transaction, to that row's `company_id` and ends the bypass.
   A handler that looks up its row with a column-only `select` (no ORM instance) or never looks one up stays in default-company
   context with bypass on: see "Known limits".
3. jobs: `for_each_company(fn)` runs `fn` once per active company with that company's context (one failing company never stops the others).

## Production: the database role must not be a superuser

`FORCE ROW LEVEL SECURITY` makes the policy apply to the table owner, but a PostgreSQL **superuser** (and any role with `BYPASSRLS`)
ignores row level security completely. docker-compose and the dev stack connect as `postgres` (a superuser), so isolation is NOT
enforced there. In production:

```sql
CREATE ROLE erp_app LOGIN PASSWORD '...' NOSUPERUSER NOBYPASSRLS;   -- the application
GRANT USAGE ON SCHEMA public TO erp_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO erp_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO erp_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO erp_app;
```

Run `alembic upgrade head` as the owner role (migrations set `app.bypass_rls = on` for their own session); point `DATABASE_URL` of
the API containers at `erp_app`. At startup the API logs a **CRITICAL** warning when the connected role is a superuser. The isolation
tests (`backend/tests/test_m52_s01_t017_tenancy_db.py`) create such a role in the disposable database.

## Jobs that now run per company

`webhook-dispatcher`, `crm-automation` (all nine stages: automation, workflows, audience removals, sequences, campaigns, outbound mail,
social, Slack and the hub tick with all its jobs), `cbk-rates`, `mailbox-sync`, `calendar-sync`, `booking-reminders`, `quota-snapshots`,
`call-transcription`, `chat-purge` (all five retention purges), `approval-notifier`; `mqtt-bridge` resolves the company from the device
row of each message. `provider-credentials` reads `system_configs`, which is global: provider keys are platform-wide.

## Unique keys

Business keys (codes, numbers, SKUs, barcodes, number-series keys, ...) are unique per `(company_id, key)` under the same constraint
name. Keys that are looked up without a company (public tokens, slugs, hosts, signatures, idempotency keys, provider references) stay
global. Natural primary keys (monthly budget counters, provider settings, quotas, reason codes) became `(company_id, key)`; surrogate uuid
keys are unchanged. The full list with original definitions: `coordination/milestones/M52/tenancy/UNIQUE_KEYS.md`.
Code using `ON CONFLICT (cols)` names `company_id` too; `ON CONFLICT ON CONSTRAINT <name>` needed no change.

## Known limits (deliberate, to be revisited)

* Global tables (users, roles, auth, `system_configs`, reference data) are shared by all companies. Provider credentials are therefore
  platform-wide, not per company.
* Foreign-key existence checks are not subject to RLS: an API client that sends the id of another company's row may create a reference
  to it, but can never read it back.
* Public list endpoints without a token (public KB search, CMS listings) run in public scope and list published public content of all
  companies; per-company public sites need a host -> company mapping (not built).
* The public website chat widget creates its session in the default company (no row identifies the company before the session exists).
* The dev / docker-compose stack runs as a superuser: no isolation there (see above).
* A public handler that reads aggregates (`count(*)`, column-only selects) before it has loaded any ORM row runs with RLS bypassed and sees
  every company; all existing public handlers load their token / slug row first. Sign-in audit rows are written in the default company.
* Code that treated `company_id IS NULL` as "shared by all" (public KB articles, chat leads) was changed: every row has a company now.

## Downgrade

`alembic downgrade 20261202_0087` removes the policies and defaults, restores the original unique keys (keeping the per-company key when
the data no longer allows the global one) and drops the `company_id` columns it added. Company assignments that differ from the default
company are first copied to `m52_company_assignments_archived_20261202_0088` (kept as evidence, not mapped by the ORM). Upgrading again
backfills everything to the default company.
