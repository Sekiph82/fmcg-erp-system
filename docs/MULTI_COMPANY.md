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
  `USING (company_id = nullif(current_setting('app.company_id', true), '')::uuid)`
  and the same `WITH CHECK`. A write into another company fails with SQLSTATE 42501 (the API answers 403 `wrong_company`);
  reading or updating another company's id simply finds nothing (404 / 0 rows).
* Every transaction of the application engine starts with `set_config('app.company_id', ..., true)` and
  `app.company_id` is transaction-local, so a pooled connection never carries a company into the next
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
   client** and never guessed after the fact. `app/core/public_resolver.py` works it out BEFORE any handler query, from what the request
   proves (a globally unique token / slug row, the provider's own record id, the site's domain, the signed realm cookie), in a short
   private session through SECURITY DEFINER functions. The handler then runs as that company, with no bypass at all. If nothing is found, a single-company
   installation uses its only company (behaviour unchanged); a multi-company installation gets the empty ("nil") company: the route sees
   no data and writes nothing. Every public router and its method (first match wins):

| route (after /api/v1) | company is resolved from |
|---|---|
| `^/(health\|metrics\|auth/\|sso/\|public/mcp\|public/crm-addin/)` | global: sign-in, SSO, token APIs (company chosen after authentication) |
| `^/portal-self/auth/` | portal sign-in: the person's e-mail (unique across companies) |
| `^/portal-self/connect/otp/` | POVU CONNECT phone sign-in: the partner's phone, normalized to `portal_users.phone_e164` (unique across companies, else closed) |
| `^/supplier-self/connect/otp/` | POVU CONNECT phone sign-in: the supplier contact's phone, normalized to `sp_users.phone_e164` (unique across companies, else closed) |
| `^/supplier-self/auth/` | supplier sign-in: the person's e-mail (unique across companies) |
| `^/public/lead-forms/([^/]+)` | lead form slug (globally unique) |
| `^/public/kb/articles/([^/]+)` | KB article slug (globally unique) |
| `^/public/kb/members/articles/([^/]+)` | KB article slug (globally unique) |
| `^/public/kb/(search\|members/articles)$` | site domain (Host / Origin vs cms_sites.domain) or the portal cookie's company |
| `^/public/cms/site/([^/]+)` | site domain, else the site key when unique across companies |
| `^/public/cms/media/([^/]+)` | CMS media id |
| `^/public/book/manage/([^/]+)` | booking manage token (SHA-256) |
| `^/public/book/([^/]+)` | booking page slug (globally unique) |
| `^/public/calendar/([^/]+?)(?:\.ics)?$` | calendar feed token (SHA-256) |
| `^/public/nps/([^/]+)` | survey link token (SHA-256) |
| `^/public/documents/([^/]+)` | shared quotation token (SHA-256) |
| `^/public/deal-plans/([^/]+)` | deal plan share token (SHA-256) |
| `^/public/cards/([^/]+?)(?:\.vcf)?(?:/photo)?$` | business card slug (globally unique) |
| `^/public/lp/([^/]+)` | landing page slug (globally unique) |
| `^/public/video/([^/]+)` | video message token (SHA-256) |
| `^/public/docs/([^/]+)` | shared document token (SHA-256) |
| `^/public/pay/([^/]+)` | payment link token (SHA-256) |
| `^/public/assets/([^/]+)/` | DAM document id (the URL signature is checked by the handler) |
| `^/public/survey/([^/]+)` | service survey token (SHA-256) |
| `^/public/chat/sessions/([^/]+)` | chat session id |
| `^/public/crm-workflow-hooks/([^/]+)` | workflow id |
| `^/public/data-sync/([^/]+)` | data sync id |
| `^/public/media-files/member/([^/]+)` | CMS media id |
| `^/webhooks/inbound/(.+)$` | inbound endpoint path (globally unique) |
| `^/traceability/blockchain/public/([^/]+)` | QR token (globally unique) |
| `^/integrations/mpesa/reversal-result$` | CheckoutRequestID in the result URL we gave Daraja (?cid=) |
| `^/public/card-ipn/stripe$` | Stripe Checkout Session id (= our tracking id) or, for refund events, the PaymentIntent (= our confirmation code); both globally unique. An event that resolves to no company on a multi-company server is answered 503, so Stripe retries it |
| `^/public/card-ipn/flutterwave$` | Flutterwave tx_ref (= our tracking id, globally unique) |
| `^/public/card-ipn/` | Pesapal tracking id (globally unique), from the query or a POST IPN's JSON body |
| `^/public/ecommerce/(shopify\|woocommerce)/` | the company holding that web-shop webhook token (?t=) |
| `^/integrations/oauth/callback` | OAuth state (globally unique) |
| `^/public/t/[oc]/([^/]+?)(?:\.gif)?$` | signed tracking token carries the outbound message id |
| `^/public/(unsubscribe\|consent-confirm)$` | company id inside the signed unsubscribe / confirmation token |
| `^/public/channels/([^/]+)` | channel bearer token (SHA-256), else the channel key when unique |
| `^/public/mail-events/` | provider message id in the event body |
| `^/public/esign/` | envelope id in the provider body |
| `^/public/calendar-hooks/google` | Google channel token (SHA-256) |
| `^/public/calendar-hooks/microsoft` | Microsoft clientState (SHA-256) |
| `^/public/social/(meta\|tiktok)` | page / account id in the webhook body (social_channels.external_id) |
| `^/(integrations\|sales\|moto-sales)/mpesa/callback` | CheckoutRequestID in the body, else the company holding that callback secret |
| `^/dealer-self/mpesa/(?:stk-callback\|c2b)/([^/]+)` | the dealer M-Pesa account holding the token in the callback address (sha256 of it, dealer_mpesa_accounts.callback_token_hash) |
| `^/dealer-self/mpesa/company-c2b/` | the company holding that M-Pesa callback secret (company Paybill, a dealer pays with its dealer code) |
| `^/whatsapp/webhook` | phone_number_id in the body / verify token (whatsapp_configs) |
| `^/calls/cc/twilio/webhook` | CallSid (call_logs) |
| `^/calls/provider/callback` | the company holding that voice callback secret |
| `^/public/` | site domain (Host / Origin vs cms_sites.domain) |


   Site-bound routes (`/public/web/*`, KB search, CMS, chat start, visitor verification, media files) need the site's domain in
   `cms_sites.domain` to be attributed in a multi-company installation (Host / Origin header); two companies may use the same site key
   because the domain decides. HMAC-signed unsubscribe / confirmation links now carry the sending company inside the signed token
   (older links without it fall back to the domain / single-company rule).
3. jobs: `for_each_company(fn)` runs `fn` once per active company with that company's context (one failing company never stops the others).

## Database roles (production and dev): owner vs application

`FORCE ROW LEVEL SECURITY` makes the policies apply to the table owner, but a PostgreSQL **superuser** (and any role with `BYPASSRLS`)
ignores them. Two roles therefore exist:

| role | who | rights |
|---|---|---|
| **owner** (`POSTGRES_USER`) | schema migrations, `scripts/tenancy_audit.py`, the SECURITY DEFINER functions | superuser or `BYPASSRLS` (required: migration 0090 refuses to run otherwise) |
| **`erp_app`** (`APP_DB_USER`) | the API and its workers (`DATABASE_URL`) | `NOSUPERUSER NOBYPASSRLS`, owns nothing, DML on tables, execute on functions, default privileges for tables created later |

`scripts/ensure_app_role.py` creates / refreshes the application role idempotently from the owner (so an existing dev volume keeps working)
and refuses an `APP_DB_USER` equal to the owner. `docker-compose.prod.yml` runs it in the one-shot **`migrate`** service
(`python scripts/ensure_app_role.py && alembic upgrade head`, with `MIGRATION_DATABASE_URL` = owner); the `backend` service starts only after
`migrate` completed successfully and connects as `erp_app` (`APP_DB_PASSWORD` is required, compose refuses to start without it). The dev compose does the same
inside the backend start command with a default dev password. At startup the API logs a CRITICAL warning when its role is a superuser and **refuses to
start** when `ENVIRONMENT=production`.

**No bypass in the application role.** The policies contain no `app.bypass_rls` term. The few operations that must look across companies are
`SECURITY DEFINER` functions owned by the owner role (migration 0090): `app_resolve_company(table, column, value)` (token / slug / provider id ->
company; only the pairs in `m52_resolver_keys` are answerable), `app_company_by_domain(hosts)`, `app_platform_config_put(...)` (only the
`web_push.vapid` platform key), and the reference guard triggers. Tests and maintenance that need a cross-company view use the owner
connection (`MIGRATION_DATABASE_URL` / the superuser URL), never a setting.

`backend/tests/test_m52_s01_t017_sql_guard.py` fails when new SQL is built from variables (f-string, `.format()`, `%`, `+`) and passed to
`text()` / `exec_driver_sql()` in `backend/app`; the reviewed existing ones are in `backend/tests/sql_dynamic_allowlist.txt`
(report_builder_service builds SQL from stored report definitions and was allow-listed unreviewed in this task).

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

## Users, roles and company access (review fixes H1, H4)

* **Who may manage whom.** A non-superuser (a company ADMIN holding `users.*` rights) sees and may change only users whose EVERY company
  access is in a company where the actor is ADMIN, never a superuser; anyone else is answered 404 (list, get, update, activate,
  deactivate, reset password, roles, scopes).
* **Roles are per company.** `user_role.company_id` (NULL = all companies: superusers, users without company access, legacy rows). The
  migration copied each existing assignment of a user with company access to every one of their companies. Assigning roles through the API
  writes the active company's rows only; permission resolution (`activate_company`) narrows the user's roles to those of the active company.
* **Defining roles / permissions** (`roles.create`, `roles.edit`, `roles.manage`) is superuser-only because role definitions are global.
* **VIEWER** (`UserCompanyAccess.role`) is read-only in that company: `get_current_user` refuses non-GET requests with 403
  `company_read_only`, and `has_permission` grants such a user only view/export/read/list/report/search actions.

## system_configs: platform default + company override (H2)

`system_configs.company_id`: NULL = platform default (readable by all, writable only through the platform function), a company row is visible to that
company only and overrides the default. Every key is a company key except the shared web-push VAPID pair (`web_push.vapid`, platform).
Company keys: `production.*_warehouse_id` (warehouse links), `finance.posting_rules_mandatory` (MANDATORY posting rules),
`sales.discount_approval_limit_pct`, `crm.deal_score_weights`, every `provider_credentials.<provider>` (M-Pesa, voice, SMS, WhatsApp, e-mail,
Google, Microsoft) and any other key (the migration moved all existing rows to the default company). Provider credentials: `settings.X`
returns the ACTIVE company's value (`COMPANY_OVERLAYS`, filled per company by the provider-credentials job and by `save`); a company without
its own values sees the `.env` defaults, never another company's. Unique key per `(company, key)`.

## Other review fixes

* M2 frontend: the stored company is cleared at sign-in and sign-out, not sent to `/auth/login|logout|refresh|2fa` or `/companies/mine`, and a 403
  `no_company_access` clears it and reloads.
* M3: sign-in audit (see "Known limits"); dead letters: `record_isolated` writes in the caller's resolved company (nothing is stored for the nil company).
* M4: a savepoint rollback re-asserts the company (`after_soft_rollback`).
* M5: the warehouse export S3 target uses `app.services.m51_s3.S3Client` through `provider_client` (no boto3).
* M6: the 0088 downgrade first proves every original global key can be restored; if the same business key exists in several companies it
  stops with a message listing them and changes nothing.
* Production start-up refuses a superuser database role (`ENVIRONMENT=production`).

## Provider credentials: which are platform-wide (N3)

Every provider in `provider_credentials.PROVIDERS` (M-Pesa, voice, SMS, WhatsApp, e-mail, Google, Microsoft) is **per company**. With more than
one active company only the **default company** keeps the `.env` values as fallback; every other company without stored keys is
NOT_CONFIGURED (`settings.X` returns the code default for it), it never silently uses another company's `.env` keys. Deliberately platform-wide:
the web-push VAPID key pair (`web_push.vapid`), the AI / LLM keys and models read from `.env` (`ai_provider_configs`), and the platform
public-site mapping nothing else. Single-company installations are unchanged.

## Second review fixes (H1a, H1b, N1-N3, lows)

* H1a impersonation: a non-superuser can start it only for users they could manage (every company of the target is one they administer);
  the privilege ceiling compares the target's roles narrowed to the active company with the actor's rights.
* H1b `POST /users` refuses `is_superuser=true` (403) unless the actor is a superuser; no update path can set it.
* N2 SSO role mapping writes `user_role` rows for the user's default company only; an ORM assignment (`user.roles.append`) writes the ACTIVE company
  (SQL default `app_default_company_id()`), never NULL. NULL (all companies) exists only through explicit SQL by a superuser or the backfill.
* Reference guards: `tr_company_refs` (insert) and `tr_company_refs_upd` (only when a foreign-key column or `company_id` changed) refuse a reference
  to another company's row; `tr_company_guard` on the referenced tables refuses moving a row to another company while rows still reference it.
* Public pages rendered by Next.js on the server forward the visitor's site host (`X-Forwarded-Host`) so a multi-company API resolves the site.
* A VIEWER may still sign out, change their own password, set their default company and mark their own notifications; nothing else.

## Gate remediation (M52.S01.T018, migration 0091)

* R1 The application role may only READ `m52_resolver_keys`, `m52_tenancy_log` and `alembic_version` (`REVOKE INSERT, UPDATE, DELETE, TRUNCATE`,
  applied by `scripts/ensure_app_role.py` and by migration 0091 for `APP_DB_USER`, default `erp_app`). `app_resolve_company` no longer reads
  `m52_resolver_keys`: the allow-list (`app.db.tenancy.RESOLVER_KEYS`) is hard-coded in the function, so a table edit cannot widen it. A new key
  needs a new migration that re-creates the function.
* R2 `app_resolve_company` compares in the column's native type (`atttypid::regtype`, `$1` cast to it) so the existing indexes are used; only
  uuid / text / varchar / integer / bigint columns are supported, anything else resolves nothing, and a value that is not a valid uuid / integer
  resolves nothing instead of raising.
* R3 `auth_impersonations.company_id` stores the company active when the session started; while the session runs, a request that selects any other
  company is refused (403 `no_company_access`). The privilege ceiling compares the target's roles in EVERY company they have access to (plus
  all-company assignments) with the actor's rights, not only the active company.
* R4 `REVOKE CREATE ON SCHEMA public FROM PUBLIC`; every SECURITY DEFINER function now runs with `search_path = pg_catalog, pg_temp` and
  schema-qualified tables (`public.<table>`).
* R5 The VAPID key is read and written only on the platform row (`company_id IS NULL`). `web_push.vapid` is reserved in the generic config CRUD
  (`POST /utilities/configs` answers 409, and the key is hidden from list / get).
* R6 `public_resolver._by_secret` treats the default company's `.env` `MPESA_CALLBACK_SECRET` / `VOICE_CALLBACK_SECRET` as its overlay entry
  (a company with its own stored secret overrides it).
* R7 `mpesa_service.query_status` reads the transaction without a lock, commits (no row lock or open transaction across the Daraja call), then
  re-locks and re-checks `status == PENDING` before settling, so a callback that arrived meanwhile settles exactly once.

## Known limits (deliberate, to be revisited)

* Global tables (users, roles, auth, reference data) are shared by all companies. Role *assignment* is per company (below); role
  *definitions* are global and editable by superusers only.
* Foreign-key existence checks are not subject to RLS. On the main business tables (customers, suppliers, products, warehouses,
  accounts, invoices, sales and purchase orders and lines, shipments, payments, journals, receipts, stock, quotations, returns) the trigger
  `tr_company_refs` refuses a reference to a row of another company; elsewhere the audit `python scripts/tenancy_audit.py` finds them.
* The company of an MQTT message with an unknown device (multi-company) is the nil company: the message is not stored.
* A public chat session is created in the company of the site domain (single-company installs: their company).
* A deployment that points `DATABASE_URL` at a superuser / owner role has no isolation (the API warns, and refuses to start in production).
* Sign-in audit rows of a known user are written in that user's default company (audit_logs stays a tenant table: each company's
  administrators see their own people's sign-ins; a global audit table would have needed a company filter in every reader). Unknown
  user names, 2FA and refresh events use the default company.
* Code that treated `company_id IS NULL` as "shared by all" (public KB articles, chat leads) was changed: every row has a company now.

## Downgrade

`alembic downgrade 20261202_0087` removes the policies and defaults, restores the original unique keys (keeping the per-company key when
the data no longer allows the global one) and drops the `company_id` columns it added. Company assignments that differ from the default
company are first copied to `m52_company_assignments_archived_20261202_0088` (kept as evidence, not mapped by the ORM). Upgrading again
backfills everything to the default company.
