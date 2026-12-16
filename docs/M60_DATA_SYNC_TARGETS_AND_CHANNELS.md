# M60 data sync: targets, channels, accountant package

Owner decision (2026-12-16): the outside systems to connect now are the company's **accountant**, the **distributor/dealer software**
and **Excel / Google Sheets**. All of them use the one Data Sync engine (`/dashboard/crm/data-sync`); nothing else is connected yet.

## Targets (INT-061..075)

| Target | Mode | Notes |
|---|---|---|
| `supplier_prices` | propose in + read | one row = supplier code + material code + price; a second procurement user approves; the price history (revisions) keeps the old price |
| `supplier_price_revs` | read | immutable revision history |
| `packaging_specs`, `recipes`, `recipe_items`, `boms`, `bom_lines`, `production_orders`, `qc_specs`, `qc_results`, `lots`, `serial_numbers` | read | stock/production/quality change only through their own flows |
| `machines`, `warehouses`, `warehouse_zones`, `storage_locations`, `distributors` | read + write | zone and location codes must be unique across warehouses/zones for a sync; distributor credit terms are admin-run (controlled fields) |
| `utility_readings` | read + write | meter readings go through the reading service (duplicate/range/jump checks); an existing reading is never changed. `utility_devices` is read only |
| `maintenance_orders` | read + propose in | an external CMMS proposal becomes a PENDING work order after a second person approves |
| `shipments` | read + propose in | courier data only (carrier, tracking number, dated status note); dispatch, stock and proof of delivery stay in their flows |
| `employees` | read only | personal data (Kenya Data Protection Act): HR right, **off until an HR administrator switches it on** (Files and channels page / `PUT /api/v1/data-sync-io/employees-gate`), no pay, bank or M-Pesa fields |
| brand/product images (INT-074) | not a target | the Brand Vault owns them |

Every table is company-scoped (row-level security): a sync only reads and writes the caller's company.

## Channels

* **Excel / CSV**: template download, export and upload with a validation report (missing columns, unused columns, per-row errors, dry run first).
  .xlsx is read without extra libraries; dates typed in Excel become ISO dates; formulas are never evaluated and exported text that starts with
  `= + - @` is prefixed with an apostrophe.
* **Google Sheets**: a service account (JWT bearer) and Sheets API v4. Create the service account, share the spreadsheet with its e-mail as
  Editor, then enter the spreadsheet id, the service-account e-mail and the private key on *Files and channels*; press Test.
* **SFTP**: for accountant / dealer file drops. IN picks files by pattern (oldest first), runs them through the normal import, then moves them to
  `processed/` or `failed/`; OUT writes a dated file atomically (`.part` then rename). The host-key fingerprint (SHA256) must be pinned.
  Needs the `paramiko` package on the server (see the report); until installed the channel refuses with a clear message.
* **Generic HTTP JSON** (already there) for dealer software: *inbound* a sync of type JSON endpoint pulls `{"rows": [...]}` (or a bare list) from the
  dealer's URL with an optional bearer token, or a webhook sync receives `POST /api/v1/public/data-sync/{id}` with `Authorization: Bearer <token>` and
  body `{"rows": [...]}`; *outbound* an OUT sync POSTs `{"rows": [...]}` with the same bearer token to the dealer's URL (changed rows since the last run,
  retried on failure). Field names are whatever the sync's mapping says. Egress rules apply (https only in production).
* A channel-bound sync (`PUT /data-sync-io/syncs/{id}/channel`) can also run on a schedule (`every_minutes`); a scheduled run is refused if its creator
  is inactive or no longer holds the target's right.

## Accountant package (`/dashboard/crm/data-sync/accountant`)

Standard Excel (`.xlsx`: Summary + one sheet per dataset) or a zip of CSV files with `manifest.json`: invoices, receipts, purchases, supplier
payments, customer balances, supplier balances, GL journal (posted entries with account codes). Drafts are left out. Delivery by e-mail attachment and/or
an SFTP channel, on demand or daily / weekly / monthly (previous month, previous week, yesterday, month-to-date, year-to-date). The accountant's own
software and format are not known yet; a column mapping for a specific package can be added later without touching the data.
