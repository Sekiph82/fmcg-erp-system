# Sales-return lines with scanning (2026-12-10)

Follow-up to the barcode audit (`../barcode_audit/README.md`, "Not fixed": sales return creation posted `lines: []`).

## What changed

- **Backend**
  - `app/services/return_lines_service.py` (new):
    - `returnable(so)`: per product, invoiced qty (non-cancelled invoices) minus already returned. Per lot, shipped qty (non-cancelled shipments) minus already returned. "Already returned" counts every other non-REJECTED return of the order, drafts included.
    - `check_lines(data)`, applied on create:
      - refuses a product not invoiced on the order
      - refuses a lot not shipped with that product on the order
      - refuses a lot of another product
      - refuses qty <= 0, and a customer other than the order's
      - refuses more than is left, per product and per lot, summed over the lines
      - locks the order row while checking
      - sets the unit price from the invoice, never from the client
  - `endpoints/returns_mgmt.py`:
    - new `GET /returns/returnable?original_so_id=` (sales.view)
    - create checks the lines and refuses a duplicate return number (409)
    - responses carry the line product name and lot number
  - `crud/returns_mgmt.py`: loads the line lots.
  - `cpq_service.verify_credit_note`: a REJECTED return no longer counts as "earlier returns". Approval agrees with the cap.
  - Stock re-entry, quality hold and the credit note are unchanged (`sales_return_service`, on approval).
- **Frontend**
  - `components/sales/ReturnLinesEditor.tsx` (new), used by `dashboard/sales/returns/page.tsx`:
    - one `ScanInput`, resolved by the shared `resolveBarcode`. It reads product barcodes, EAN-13/GTIN, GS1-128 case or lot labels (GS kept), and pallet SSCCs (all or nothing, against the order).
    - hand entry: product / lot / qty / condition, picked from what was sold on the order, or with EntityPicker when there is no order
    - the same refusals and caps as the server, with clear messages; expired lots default to EXPIRED
  - The page sets the customer from the chosen order. It requires at least one line, shows the server's refusal text, and adds "Submit for approval" for DRAFT returns.
  - `components/ui/Modal.tsx`: the overlay now scrolls. On a phone the taller return form was cut off and "Add line" could not be reached; the walk found this.
  - en/sw/tr: 23 staff UI keys and 10 backend refusal keys.

## Tests (raw outputs in this folder)

- **DB tests** (disposable PG on m49-gate-pg:25432, template `m62_tmpl`), `db_results/`: 5/5 files PASS, 17 tests.
  - `test_m52_return_lines_db` (new, 4): returnable figures; every refusal with its exact message; 403 without sales rights; a GS1-128 wedge scan with GS resolved and saved with the invoice price; caps after a return; rejected returns give the quantity back; approval restocks resaleable lines and puts a QUALITY_ISSUE return on hold; a return with no order still checks the lot.
  - Regression: `test_m52_s01_t016_fifo_cogs_returns_db`, `test_m52_s01_t013_integrated_regression`, `test_m45_s01_t014_cpq`, `test_m52_barcode_resolver_db`
- **Full no-DB suite** (`nodb_suite_full.txt`): 2510 passed, 0 failed. The 1110 skips are the DB-gated tests (1106 before, plus the 4 new), run above.
- **Frontend:**
  - `tsc --noEmit` (`tsc.txt`): 0 errors
  - eslint on touched files (`eslint_touched.txt`): clean
  - `test:i18n` (`test_i18n.txt`): 5/5
  - `next build` with NEXT_DIST_DIR=.next-returns (`next_build.txt`): EXIT=0
- **Phone walk at 390x844** (`browser/`): `walk_output.txt`, `walk_results.json`, screenshots.
  - Setup: production build on :3256, backend on :8266, own disposable DB seeded by `walk_seed.py` (POVU synthetic data), and a throw-away user with only sales view/create/edit + inventory view.
  - Wedge scans are typed with GS sent as Ctrl+].
  - Results: refused lot not shipped; refused product not sold; GS1-128 label adds lot A twice; SSCC pallet over the cap refused; hand entry over the lot cap refused, then added; posted body has no client price; saved with 2 lines; detail shows the lots; submitted; a second return sees what is left.
