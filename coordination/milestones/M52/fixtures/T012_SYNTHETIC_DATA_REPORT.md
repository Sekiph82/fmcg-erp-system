# M52.S01.T012 synthetic data isolation report

Date: 2026-11-27. Scope scanned: `backend/app`, `backend/tests`, `backend/scripts`, `backend/alembic`, `frontend/src`, `frontend/e2e`, `frontend/tests`, `demo-data/`, `docker*`, `scripts/`, compose files. Static scan only; no database was seeded or reset (the empty-DB seed check and banner check belong to the gate).

## Replacements made

| Where | Before | After |
|---|---|---|
| `backend/app/db/seed.py` `DEMO_USERS` (7 demo C-suite/management users) | `ceo@erp.com`, `coo@erp.com`, `cfo@erp.com`, `cto@erp.com`, `cmo@erp.com`, `mktmanager@erp.com`, `data@erp.com` (`erp.com` is a real registrable domain) | `<name>@povu-demo.test` |
| `backend/app/api/v1/endpoints/bulk_import.py` sample CSV rows | `john@abc.com`, `utilities@plant.com,manager@plant.com` | `john@example.com`, `utilities@example.test,manager@example.test` |
| `demo-data/1_suppliers.csv` (15 suppliers) | contact e-mails on 15 invented-company domains (`chemsource.com`, `polypack.co.ke`, `solvay-local.com`, ...) that may be real | `<first>@povu-demo.test` |
| `demo-data/5_employees.csv` (15 employees) | `@company.com` (real domain) | `@povu-demo.test` |
| `frontend/src/app/dashboard/meetings/page.tsx` placeholder (+ 3 catalog keys in `staff_ui.json`) | `buyer@duka.co.ke, rep@povu.co.ke` | `buyer@example.test, rep@povu-demo.test` |
| `frontend/src/app/dashboard/email/page.tsx` placeholder | `sales@povu.co.ke` | `sales@povu-demo.test` |
| `frontend/src/app/dashboard/brand-assets/page.tsx` placeholder | `https://files.company.com/…` | `https://files.povu-demo.test/…` |
| `backend/tests/test_m35_s06_t003_receive_to_dispatch_db.py` | product name `Synthetic syrup {s}` (beverage) | `Synthetic dish liquid {s}` |

Existing demo users in an already seeded database keep their old e-mail (seeding skips an existing username); only a fresh seed uses the new addresses. No test asserted the old values.

## Checked and left as is (reason)

- Beverage terms: `BEVERAGE` enum value in `app/models/master.py`, `frontend/src/lib/products.ts`, the product page option and the `test_m20_v03_acceptance.py` product-family fixtures are a generic industry category, explicitly allowed by `backend/tests/test_m48_s01_t006_brand_context.py` (kept unchanged). "Soda ash" in `demo-data` is a detergent raw material (MAT004). No mango, cola, sugar, juice or soda product remains in app, seeds or tests; `test_m50_s01_t012_ai_eval.py` and the M48 test only list them as banned words.
- Phones: only obvious placeholders (`+254700000000`, `+254712345678`, `+254700000001` ...) in tests and placeholders; employee phones in `demo-data/5_employees.csv` follow a sequential pattern (`+25471110000N`, `+90532110000N`) and the supplier phones were saved by a spreadsheet as `2.54711E+11`; none is a real contact. Left unchanged; owner may replace them if a stricter rule is wanted.
- Domains already safe: `example.com`, `example.test`, `example.invalid`, `povu-demo.test`, `*.example`, `.invalid`, `.local` (`admin@erp.local` initial-admin default, `noreply@erp.local`), `.internal` (`support@erp.internal` in the OpenAPI contact).
- Test-only literals (`hashed_password="synthetic-test-only..."`, `sim-*` tokens, `test_webhook_secret_key`) are not credentials.
- Owner content: `coordination/brand-vault/` and the POVU brand package are untouched. `demo-data/` is the owner-visible POVU import sample set (detergent, dish liquid, soap and personal-care SKUs and their recipes); only contact e-mails were changed there.

## Secrets scan

Pattern scan (`sk-`, `AKIA`, `AIza`, `ghp_`, `xox*`, private key blocks, `*_KEY/SECRET/TOKEN/PASSWORD = "<16+ chars>"`) over the tracked source found no real credential in tracked files.

**Finding for the owner (not a repository leak):** the untracked, git-ignored local files `.env` and `.env.development` contain a `GEMINI_API_KEY` that looks like a live Google API key (line 43 and 86). `git log --all -S` finds it in no commit and `git ls-files` lists no `.env` except the `*.example` templates, so it is not in the public repository. If these files were ever shared, rotate that key. The committed `.env.development.example` still ships the development sample `INITIAL_ADMIN_PASSWORD=Admin1234!`; it is a documented dev-only default and production rejects default secrets.

## Demo flag and production seeding

- `SEED_DEMO_DATA` defaults to `false` (`backend/app/core/config.py`). `main.py` calls `seed_production_data` / `seed_inventory_data` only when it is true; `seed_admin` creates the demo users only when it is true and `DEMO_USER_PASSWORD` is set (no hard-coded password; `test_hardening.py` asserts no password in `DEMO_USERS`).
- `Settings` raises if `SEED_DEMO_DATA=true` in production (`test_hardening.py`).
- Always-on seeding is limited to permissions, the 42 system roles, the initial admin (password required) and the chart of accounts (`seed_finance.py`, reference data, not demo content).
- Reset: demo users are idempotent by username (never overwritten). `seed_production.py` and `seed_inventory.py` stamp dates from `datetime.now()`, so row dates differ between resets while keys, SKUs and quantities are fixed. A reset that does not touch owner records is the documented local reset in README (`docker compose ... down -v` on the local development stack only). A seed-twice and wipe-demo-only check is a gate task; no destructive cleanup command was added.

## Not changed on purpose

- No change to `app/core/integration_capabilities.py` status text, `app/main.py` OpenAPI description (still says Bearer header) or other backend runtime code (out of scope for this task; listed in the dependency/doc report).
