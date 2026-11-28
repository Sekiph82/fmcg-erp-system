# Data and integration (current behaviour)

## Purpose
Move data into and out of the POVU ERP and connect it to outside systems: no-code data syncs, bulk import, warehouse exports, webhooks, developer API keys, a read-only GraphQL API, connector settings, bank feeds, IoT readings, controlled documents and projects.

## Who can use it
- **Data syncs (CRM > Data sync):** only users with `crm.view_all` or `crm.edit_all` (else "Only CRM administrators see data syncs."). Running a sync into a target also needs that target's permission (customers: `sales.edit` or `sales.create`; CRM contacts: `crm.edit` or `crm.edit_all`).
- **Integrations menu:** `integrations.view` / `integrations.edit`; provider keys need `integrations.provider_keys`; M-Pesa screens use `mpesa.view_transactions`, `mpesa.initiate_payment`, `mpesa.retry_transaction`; IoT ingest uses `iot.ingest`.
- **Webhooks / Event engine:** superuser only.
- **Warehouse exports (Security > Warehouse exports):** `reports.admin`.
- **Bulk import:** per module `<module>.import_template` and `<module>.import`.
- **Configuration bundles (export/plan/apply between environments):** `roles.manage`. API only.
- **Documents:** `documents.view / create / edit / approve`. Bank API: finance module access.

## Screens
| Task | Where |
|---|---|
| No-code sync, history, conflicts, reconciliation | CRM > Data sync (`/dashboard/crm/data-sync`) |
| Prospecting, business-card scan, authorised sources | CRM > Data hub |
| Connector status, console, marketplace, provider keys, M-Pesa, barcode, logs, marketing sync | Integrations (`/dashboard/integrations/...`) |
| Webhook subscriptions, deliveries, dead-letter, definitions, inbound endpoints, reports | Webhooks (`/dashboard/webhooks/...`) |
| API keys, API applications, GraphQL schema | Developer (`/dashboard/developer/...`) |
| Past imports and error files | Import history |
| Warehouse export targets and jobs | Security > Warehouse exports |
| Bank connections and synced transactions | Bank API (`/dashboard/bank-api`) |
| Sensor streams, alert thresholds | IoT (`/dashboard/iot`) |
| Controlled documents (new, expiring, compliance) | Documents |
| Projects, Gantt, dashboard | Projects |
| Product master | Products |

## Main tasks
**Create and run a data sync.** Data sync > "New sync": give a name, source (file upload, JSON endpoint, webhook), direction (into the ERP / out), target, conflict rule (source wins, ERP wins, skip existing), delete handling (ignore / deactivate) and the field mapping (ERP field, source column, transformations such as `trim, upper, phone_ke, default:KES`). "Create sync". Under "Run", pick the sync, paste CSV/JSON (or choose a .parquet file), then "Dry run" first to see the diff, then "Run". Editing a mapping creates a new version.
**Undo / repeat.** In History, a finished real run has "Roll back" and "Replay".
**Conflicts and approvals.** "Open conflicts" lists where the ERP value was kept; choose "Use source" or "Keep ERP". Targets marked "needs approval" (orders) never write directly: a second person approves the proposal ("Order proposals"). Read-only targets can only be used for export.
**Reconcile.** Two read-only checks: "Stock vs movement ledger" and "Invoices vs general ledger".
**Bulk import.** Per module: download the CSV template, validate (no write), then import. Errors can be downloaded per run from Import history. Contract import with PDF attachments accepts PDFs only, each once.
**Warehouse export.** Add a target (LOCAL_DIR, S3-compatible, POSTGRES, SNOWFLAKE, BIGQUERY), save its credential, "Test connection". Snowflake and BigQuery targets must be approved ("Approve") by an administrator who neither created the target nor set its credential; replacing the credential withdraws the approval. Add a job (dataset, csv / jsonl / parquet, optional every-N-minutes), "Dry run", then "Run". Cloud writers upsert with MERGE, poll the provider's statement/job until done, and resume from the last checkpoint; a failed batch is replayed without duplicates.
**Webhooks.** Subscriptions: new subscription, "Test", "Rotate secret", "Copy secret". Deliveries are signed with HMAC (`X-Webhook-Signature`, with the previous signature during rotation); failures retry, then land in the Dead-Letter queue where they can be retried. "Reports & AI" has anomaly, health and payload-advisor views. Inbound endpoints have their own HMAC secret.
**API access.** Developer > API keys (create, rotate) and API applications (register, rotate, revoke). Personal access tokens (scopes `crm.addin`, `mcp.read`, `mcp.write`, 1-365 days) are created under CRM > Add-ins & AI access. GraphQL is query-only (mutations refused: "Only queries are supported; use the REST API for changes."), depth limit 6. The MCP endpoint (`/api/v1/public/mcp`, bearer token) runs as the token's user; write tools only create approval requests.
**Bank API.** "New Bank Connection", "Sync", then classify or reconcile each transaction.
**IoT.** Add alert thresholds, acknowledge open alerts ("Ack"), or ingest readings manually.

## Statuses
- Sync run: RUNNING, DONE, FAILED, ROLLED_BACK; trigger MANUAL, SCHEDULE, WEBHOOK, REPLAY.
- Warehouse run: RUNNING, DONE, FAILED. Cloud target: NOT_CONFIGURED, CONFIGURED, APPROVED.
- Document: DRAFT, APPROVED, OBSOLETE, ARCHIVED; file scan NOT_SCANNED / CLEAN / infected. Project: PLANNING, ACTIVE, ON_HOLD, COMPLETED, CANCELLED.
- Bank transaction classes: SALES_RECEIPT, PAYMENT, SUPPLIER_PAYMENT, PAYROLL, BANK_CHARGE, TAX, UTILITIES, RENT, TRANSFER, OTHER.

## Rules that refuse actions
- Sync, target not recognised: "Target must be one of ...". Direction IN on a read-only target is refused.
- A document with an unscanned or infected file cannot be approved; a quarantined file returns 423; stored files are immutable (new version instead).
- Config bundles: "Only administrators move configuration between environments."
- Warehouse approval: "An independent administrator must approve: you created this target or set its credential."
- Importing shop orders needs the right to create sales orders.

## Simulator vs live
Nothing here has been connected to a real account (no live credentials exist yet). Each connector shows NOT_CONNECTED / NOT_CONFIGURED until configured; a simulated success is never shown as live.
- **Snowflake, BigQuery, S3, Google/Microsoft OAuth, DocuSign, Slack, Search Console:** tested only against local simulators; they need the owner's accounts and keys.
- **Bank API:** simulated only. "Sync" generates demo transactions and is refused in production ("Provider only returns simulated/demo results ..."). Real bank statements are imported on the Bank reconciliation screen instead.
- **IoT/MQTT and eTIMS** are sandbox-ready (need broker / KRA details). **Shopify** sandbox-ready (needs shop domain and token). **M-Pesa Daraja:** sandbox-ready, tested against a local Daraja simulator.
- **CRM sync and marketing sync connectors:** stub only.
- **Working locally in the app:** data sync, bulk import, CSV/JSONL/Parquet exports, LOCAL_DIR, POSTGRES, webhooks (HMAC), GraphQL, MCP, documents, projects.
