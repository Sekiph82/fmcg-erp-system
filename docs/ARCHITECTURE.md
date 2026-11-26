# Architecture

Status: current as of 2026-11-27 (M52.S01.T011). Facts below were taken from the source; paths are relative to the repository root. Older snapshots (`docs/PROJECT_INVENTORY.md`, `docs/FULL_REPOSITORY_REVIEW.md`) are historical and carry a banner.

## Software versus activation

This repository is **software**. Nothing in it is activated against a real provider account: every external connector is exercised against local simulators (`backend/tests/provider_sim/`) and stays `NOT_CONFIGURED` until the owner supplies credentials and sets `PROVIDER_EGRESS=live`. A capability status such as `LIVE_READY` means "the code path is real and can run live once configured", not "connected". See [INTEGRATION_HARNESS.md](INTEGRATION_HARNESS.md) and [CONNECTORS.md](CONNECTORS.md).

## Stack

| Layer | Technology | Source |
|---|---|---|
| API | FastAPI, async SQLAlchemy 2, asyncpg, Pydantic v2, Alembic | `backend/requirements.txt`, `backend/app/main.py` |
| Web UI | Next.js 16 (App Router), React 18, TypeScript, Tailwind 3, TanStack Query, Recharts | `frontend/package.json` |
| Database | PostgreSQL 16 | `docker-compose.yml` |
| Cache / limits | Redis 7 (rate limits, token blocklist, sessions) | `docker-compose.yml`, `backend/app/core/rate_limit.py` |
| Containers | `python:3.12-slim` (backend), `node:20-alpine` (frontend), `clamav/clamav:stable` (production only) | `backend/Dockerfile*`, `frontend/Dockerfile*`, `docker-compose.prod.yml` |

Size today: 209 Alembic revisions, 242 endpoint modules, 147 model modules, 266 service modules, 868 frontend `page.tsx` routes, 411 backend test files.

## Request path

Browser -> Next.js (UI only, no server-side business logic) -> `/api/v1/*` FastAPI. Authentication uses HttpOnly cookies (`erp_access_token`, `erp_refresh_token`; `AUTH_RETURN_TOKEN_IN_BODY=false`) with JWT (PyJWT) and an origin check for state-changing browser requests (`backend/app/core/csrf.py`). Authorization is permission-code based (`module.action`, optional scoped variants such as `view_own_branch`) resolved in `backend/app/core/access_control.py` and `module_registry.py`. Two separate token realms exist for people outside the company: `portal_self` (distributors/customers) and `supplier_self` (`backend/app/core/external_auth.py`).

Routers are not mounted by hand. `backend/app/core/module_registry.py` holds `MODULE_DEFINITIONS` (permission modules with a route prefix, AI mode and sidebar group) and `ENDPOINT_ROUTE_DEFINITIONS` (one entry per endpoint module: prefix, tags, `critical`, `external_realm`). `GET /api/v1/modules/manifest` returns the permission registry. Public (unauthenticated) routes are an explicit allowlist, `PUBLIC_ROUTES`, in the same file.

## Modules and route prefixes

Permission modules (`MODULE_DEFINITIONS`, 29), all under `/api/v1`:

| Key | Label | Route prefix | AI mode |
|---|---|---|---|
| `users` | Users | `/users` | rule_based |
| `roles` | Roles | `/roles` | rule_based |
| `inventory` | Inventory | `/inventory` | rule_based |
| `production` | Production | `/production` | statistical |
| `planning` | Advanced Planning | `/planning` | statistical |
| `npd` | New Product Development | `/npd-workflow` | hybrid |
| `bom` | Advanced BOM / Formula | `/bom` | statistical |
| `recipe` | Recipes | `/recipes` | rule_based |
| `procurement` | Procurement | `/procurement` | rule_based |
| `sales` | Sales | `/sales` | rule_based |
| `crm` | CRM | `/crm` | rule_based |
| `finance` | Finance | `/finance` | rule_based |
| `hr` | Human Resources | `/hr` | rule_based |
| `payroll_ke` | Kenya Payroll | `/payroll-ke` | rule_based |
| `quality` | Quality | `/quality` | rule_based |
| `consumer_complaints` | Consumer Complaints | `/consumer-complaints` | rule_based |
| `gs1` | GS1 / Label Printing | `/gs1` | rule_based |
| `maintenance` | Maintenance | `/maintenance` | rule_based |
| `utilities` | Utilities | `/utilities` | hybrid |
| `reports` | Report Builder | `/reports-builder` | rule_based |
| `notifications` | Notification Center | `/notifications` | rule_based |
| `documents` | Documents | `/documents` | rule_based |
| `knowledge_base` | Knowledge Base | `/kb` | rule_based |
| `esign` | Electronic Signatures | `/esign` | rule_based |
| `ai` | AI & Intelligence | `/ai` | llm_powered |
| `shelf_life` | Shelf-Life / FEFO | `/shelf-life` | rule_based |
| `iot` | IoT / Machine Streaming | `/iot` | rule_based |
| `company` | Company & Branches | `/companies` | rule_based |
| `mps` | Master Production Scheduling | `/mps` | statistical |

Endpoint route prefixes mounted from `ENDPOINT_ROUTE_DEFINITIONS` (208 definitions, 206 distinct prefixes, all under `/api/v1`):

`/abm`, `/access-tokens`, `/ads`, `/ads-lifecycle`, `/ai-agents`, `/alarms`, `/allergen`, `/analytics`, `/appraisals`, `/approvals`, `/audience-sync`, `/audiences`, `/audit`, `/auth`, `/auth/2fa`, `/bank-api`, `/bank-reconciliation`, `/billing`, `/booking-pages`, `/brand-assets`, `/bulk-import`, `/calendar`, `/calendar-subscriptions`, `/calls`, `/calls/cc`, `/calls/transcripts`, `/chatter`, `/chemical-treatment`, `/cms`, `/cms-layout`, `/collections`, `/commissions`, `/compressor`, `/config-bundles`, `/containers`, `/content-studio`, `/contracts`, `/conversation-intel`, `/copacking`, `/cpq`, `/crm-channels`, `/crm-contacts`, `/crm-engagement`, `/crm-playbooks`, `/crm-routing`, `/crm-teams`, `/crm-workflows`, `/crm-workspace`, `/crm/card-ocr`, `/custom-fields`, `/custom-objects`, `/customer-data`, `/customer-intel`, `/cycle-count`, `/dashboard`, `/data-sync`, `/dedupe`, `/deliverability`, `/delivery`, `/developer`, `/dimensions`, `/distributors`, `/dunning`, `/dynamic-pricing`, `/electricity`, `/email`, `/email-designs`, `/esg`, `/ess`, `/ess-self`, `/expenses`, `/field`, `/field-sales`, `/fixed-assets`, `/fleet`, `/graphql`, `/health`, `/helpdesk`, `/hr`, `/impersonation`, `/integrations`, `/integrations/oauth`, `/inventory/serials`, `/invoice-match`, `/kanban`, `/landed-cost`, `/landing`, `/logistics`, `/logs`, `/lookup`, `/loyalty`, `/machine-ops`, `/machine-utility`, `/market-intel`, `/marketing`, `/marketing-assets`, `/marketing-studio`, `/material-flow`, `/materials`, `/media-studio`, `/meeting-series`, `/meetings`, `/messaging`, `/mobile`, `/modules`, `/moto-sales`, `/mrp`, `/nps`, `/payment-links`, `/platform-depth`, `/portal`, `/portal-self`, `/pos`, `/price-lists`, `/pricing`, `/procurement/suggestions`, `/production-adv`, `/production-ai`, `/production-cost`, `/production-execution`, `/products`, `/projects`, `/promotions`, `/prospecting-agent`, `/public/assets`, `/public/book`, `/public/calendar`, `/public/calendar-hooks`, `/public/card-ipn`, `/public/cards`, `/public/channels`, `/public/chat`, `/public/cms`, `/public/consent-confirm`, `/public/crm-addin`, `/public/crm-workflow-hooks`, `/public/data-sync`, `/public/deal-plans`, `/public/docs`, `/public/documents`, `/public/esign`, `/public/kb`, `/public/lead-forms`, `/public/lp`, `/public/mail-events`, `/public/mcp`, `/public/media-files`, `/public/nps`, `/public/pay`, `/public/slack`, `/public/social/meta`, `/public/social/tiktok`, `/public/survey`, `/public/t`, `/public/unsubscribe`, `/public/video`, `/public/visitor-verify`, `/public/web`, `/qms`, `/quality-enterprise`, `/quotes`, `/receipt-ocr`, `/recruitment`, `/recurring-orders`, `/regulatory-certs`, `/report-datasets`, `/returns`, `/sales-depth`, `/sales-docs`, `/sales-quotas`, `/search`, `/secondary-sales`, `/security`, `/sensitive-data`, `/seo-pro`, `/service-desk`, `/shared-mailboxes`, `/shop-floor`, `/social`, `/soft-water`, `/solar`, `/sso`, `/steam`, `/subcontracting`, `/supplier-portal`, `/supplier-self`, `/suppliers`, `/surveys`, `/tax`, `/timesheets`, `/tpm`, `/traceability`, `/training`, `/utilities-reports`, `/utility-kpi`, `/utility-management`, `/van-sales`, `/visitor-verification`, `/warehouse-exports`, `/warehouses`, `/wastewater`, `/water`, `/web-analytics`, `/webhooks`, `/whatsapp`, `/wms`

The full operation list with request/response schemas is [api/openapi.json](api/openapi.json) (OpenAPI 3.1; regenerate as shown at the end of this page).

## Provider egress model

All outbound provider HTTP goes through `provider_client()` in `backend/app/core/provider_http.py`:

| `PROVIDER_EGRESS` | Effect |
|---|---|
| `live` | any https host (default in production) |
| `local` | loopback, `*.localhost` and `*.test` hosts only: the local simulators (default outside production) |
| `off` | no provider traffic |

Credentials are stored encrypted per provider (`provider_credentials.py`, Integrations -> Provider keys) or per row (for example `WhatsAppConfig`); blank means `NOT_CONFIGURED`. Delegated OAuth (Google, Microsoft) is `oauth_service.py` with PKCE S256.

## Simulators

`backend/tests/provider_sim/` serves documented public contracts in-process: Google/Microsoft OAuth, mail/calendar, social, ads, e-sign, voice, SAML/OIDC, S3, SEO, prospecting, warehouse and others (`*_app.py`). Rules: identities end in `@povu-demo.test`, tokens start with `sim-`, fault injection through `/_control`, and a simulated success is never reported as `LIVE_*`. Tests reach them through `provider_http.set_test_transport()`.

## Connector capability registry

`backend/app/core/integration_capabilities.py` (shown in the UI under Integrations -> Console). It describes software readiness, not activation.

| Provider | Label | Status | Sandbox | Simulation | UI route |
|---|---|---|---|---|---|
| `MPESA_DARAJA` | M-Pesa Daraja | SANDBOX_READY | yes | yes | /dashboard/integrations/mpesa |
| `WEBHOOKS` | Webhook / Event Engine | SANDBOX_READY | yes | no | /dashboard/webhooks |
| `AI_PROVIDERS` | AI Providers | SIMULATED_ONLY | yes | yes | /dashboard/ai |
| `EMAIL_SYNC` | Email Sync | LIVE_READY | no | no | /dashboard/email |
| `WHATSAPP` | WhatsApp | SANDBOX_READY | yes | yes | /dashboard/whatsapp |
| `ETIMS` | KRA eTIMS (Kenya e-Invoice) | SANDBOX_READY | yes | yes | /dashboard/finance/etims |
| `IOT` | IoT / Machine Streaming (MQTT) | SANDBOX_READY | no | no | /dashboard/iot |
| `CRM_SYNC` | External CRM Sync (optional) | STUB_ONLY | no | yes | /dashboard/crm |
| `ECOMMERCE_SYNC` | E-commerce Sync (Shopify) | SANDBOX_READY | no | no | /dashboard/integrations/sync |
| `BARCODE_PRINTING` | Barcode / Label Printing (ZPL / TSPL over TCP 9100) | SANDBOX_READY | no | no | /dashboard/gs1/print-queue |
| `BANK_API` | Bank API / Open Banking | SIMULATED_ONLY | no | yes | /dashboard/bank-api |
| `BANK_STATEMENT_FILES` | Bank statement files (camt.053 / MT940 / OFX / CSV) | LIVE_READY | no | no | /dashboard/bank-reconciliation/import |
| `GRAPHQL_API` | GraphQL API (read-only) | LIVE_READY | no | no | /dashboard/developer/graphql |
| `MARKETING_SYNC` | Marketing Sync | STUB_ONLY | no | yes | /dashboard/integrations/marketing-sync |

## i18n runtime

Staff UI language: English, Kiswahili (`sw`), Turkish (`tr`). Code: `frontend/src/lib/i18n/core.ts`.

- `tx("English text")` translates a source literal; the catalogs are keyed by the English text (`frontend/src/lib/i18n/messages/staff_ui.json`; `backend_messages.json` for API messages through `txApi`). `lx(() => ...)` is the lazy form for module-level constants. `tx()` is live only inside the dashboard shell (`enableTx()`), so server HTML and the first client render agree.
- Customer-facing screens (portal, chat, KB, booking, NPS, survey, pay, site) use the keyed `t()` catalogs (`common`, `portal`, `public`, `staff`, `docs`).
- `localStorage["povu.lang"]`, then `?lang=`, then the browser language choose the locale; `setLocale()` also sets `<html lang>`.
- Data values are never translated: every `<option>` carries an explicit `value`, and raw enum codes are displayed through `frontend/src/lib/enum-labels.ts`.
- Tooling: `frontend/scripts/i18n-codemod.mjs` (wrap, catalog), `i18n-report.mjs` (gaps), `i18n-options.mjs` (data/label separation); `npm run test:i18n`.

## Storage and media

- Documents and uploads: `document_storage_service.py`; malware scan through ClamAV (production compose) and magic-byte checks (`file_validator.py`).
- CMS media and generic objects: `m51_storage.py`, local disk or S3-compatible behind one interface (`M51_STORAGE_BACKEND`). Objects have opaque keys, are private and are served only by short-lived HMAC-signed URLs re-checked against the database row; uploads are resumable multipart sessions; backup and restore verify sha256 manifests. Local CMS path default `data/media` (`MEDIA_STORAGE_PATH`).
- Media tools: `m51_media_tools.py` runs `ffmpeg` (path from `M51_FFMPEG_PATH`, `PATH`, or the `imageio_ffmpeg` fallback) for transcode, trim, poster and captions; speech uses `tts_adapter.py` (`espeak-ng` binary, optional `piper` in a separate process). **The backend Dockerfiles install only `gcc` and `libpq-dev`; `ffmpeg` and `espeak-ng` are not in the image today**, so in a container the media tools report themselves unavailable until the owner adds them to the apt line (a deliberate licensing decision, see [DEPENDENCIES_SBOM.md](DEPENDENCIES_SBOM.md)).

## Background jobs

There is no external queue. `lifespan()` in `backend/app/main.py` starts asyncio tasks inside the API process: webhook dispatcher, MQTT bridge, CRM automation, provider-credentials refresh, CBK exchange rates, mailbox sync, calendar sync, booking reminders, weekly quota snapshots, call transcription, chat purge and the approval notifier. Media jobs are scheduled on demand (`m51_media_tools.schedule`). Because the tasks live in the API process, every API replica runs them; plan for that when scaling out.

## Seeds and synthetic data

- Always on: Alembic schema, permissions and the 42 system roles ([ROLE_MATRIX.md](ROLE_MATRIX.md)), the initial admin (`SEED_INITIAL_ADMIN`, password required) and the chart of accounts (`seed_finance.py`, reference data).
- Demo only: `SEED_DEMO_DATA=true` (default false) seeds the demo management users (`@povu-demo.test`, password from `DEMO_USER_PASSWORD`) and production/inventory samples. `Settings` refuses `SEED_DEMO_DATA=true` in production (`backend/app/core/config.py`).
- Importable POVU sample CSVs: `demo-data/` (detergent, dish liquid, soap and personal-care SKUs; synthetic contacts on `@povu-demo.test`).

## Data model (core flow)

```mermaid
flowchart LR
  Customer --> SalesOrder --> SOLine --> Product
  SalesOrder --> Shipment --> Invoice --> Payment
  Product --> BOM --> ProductionOrder --> Stock
  Stock --> StockMovement
  Lot --> Stock
```

Models live in `backend/app/models/`, one module per domain (`sales.py`, `inventory.py`, `production.py`, `bom.py`, `finance.py`, `crm.py`, `cms.py`, ...). Migrations: `backend/alembic/versions/`.

## Regenerating the generated parts

```bash
cd backend
PYTHONPATH=. python -c "import json; from app.main import app; json.dump(app.openapi(), open('../docs/api/openapi.json','w'), indent=1, sort_keys=True)"
```

Known OpenAPI wart: FastAPI reports two duplicate operation ids (`receive_inbound_webhook` across HTTP methods and `serve` in `m51_media_public.py` for GET/HEAD). Behaviour is unaffected; clients generated from the spec should key on path plus method. The description text in `app.main` still mentions a Bearer header; browsers use the cookies above.
