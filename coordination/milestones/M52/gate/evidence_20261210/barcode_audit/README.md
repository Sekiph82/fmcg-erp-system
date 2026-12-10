# Barcode audit: shop floor, raw materials, sales (2026-12-10)

Scope: every place a barcode is read, resolved or printed, in three areas:
- **process**: shop floor and production
- **raw materials**: receipt, putaway, transfer, count, pick, consumption
- **sales**: van/POS and dispatch

Target: one backend resolver, one client resolver and one scan field. Nothing missing, broken, unconnected or duplicated.

Commits:
- `d1f28b36`: backend resolver, symbols, separator, tests, catalogue
- `4e8b342a`: frontend
- the evidence commit that adds this folder

## Verdict on the earlier claims

| Claim | Real state in the code |
|---|---|
| M37.S04 shop-floor scan flow + 25 kg bag-target fix | Present. Covered by `test_m37_s04_barcode_material_flow_db` (PASS) and `test_m48_s01_t014_scan_flows` (PASS). |
| Warehouse screens without scan (M37.S04.T008) | Already ticked in TASKS.md, remediated by M48.S01.T014: warehouse floor pick/putaway, GRN and dispensing have ScanInput. Gaps this audit still found and fixed: shipment dispatch, QC, and the picker on van POS / returns / holds / traceability had no scan path. |
| iPhone camera missing | Not true. `BarcodeScanButton` uses the native `BarcodeDetector`, else the bundled `barcode-detector` ponyfill (zxing-wasm, served from `/_next/static/media/zxing_reader.*.wasm`, no CDN). Proven below on a browser with no native detector. iOS Safari still needs **HTTPS** for `getUserMedia`. |
| Next.js security-gate build failure | Not reproducible. Next 16.4.6 (`M37.S04.T009` ticked; 16.4.2 → 16.4.6). `next build` EXIT=0 (`next_build.txt`). `npm audit --omit=dev`: 0 vulnerabilities (`npm_audit_omit_dev.txt`). No upgrade needed. |
| M38 resolver duplicates the shop-floor one | True, and worse: there were **six** resolvers (see the table). Merged into `app/services/barcode_resolver.py`. |

## Audit table: backend entry points (line numbers before = `d1f28b36^`, after = `d1f28b36`)

| Entry point | Before | After | Status before → after |
|---|---|---|---|
| `material_barcode_flow_service.resolve_code` (shop floor) | :75, own lot/material/GS1 lookup | :33, delegates to `barcode_resolver.resolve` | duplicate → shared |
| `shop_floor` `GET /barcodes/resolve`, `/scan-consume`, dispense | :961 / :1057 / :1021 | same lines | via the service above → shared |
| `wms` `/scan/location` | :233, own query | :233, `find_locations` | duplicate → shared |
| `wms` `/scan/lot` | :264, exact lot only | :266, resolver (GS1 label works) | GS1 not understood → shared |
| `wms` `/scan/product` | :299, barcode/SKU only | :302, resolver (GTIN-13/14, GS1) | duplicate → shared |
| `wms` `_item_matches` (M38 pick/putaway matcher) | :1267, string compare, **lot never checked** | :1266 `_scan_item`, resolver + lot check | wrong-lot pick accepted → refused |
| `wms` `_scan_location` | :1252 | :1256, `find_locations` | duplicate → shared |
| `wms` scan-confirm / scan-execute | :1272 / :1328 | :1280 / :1335 | GS stripped by sanitizer → kept |
| `pos` `/pos/scan` | :758, own GS1 parse | :758, resolver | duplicate → shared |
| `integrations` `/barcode/scan` (`barcode_service.scan_barcode`) | :128, registered labels only | :106, label, else resolver | partial → shared |
| `integrations` `/barcode/generate` (`barcode_service._build_svg`) | :42, **fake look-alike SVG bars** | :42, real Code 128 / QR SVG | not scannable → real symbol |
| `gs1` `/scan/decode` (`gs1_service.parse_gs1_string`) | :117, **GS stripped first: lot swallowed (17) expiry; `]C1` gave {}** | :107, `barcode_resolver.parse_gs1` | broken → fixed |
| `gs1` `/scan/dispatch-validate` | :633, generic product name, GTIN-13 vs 14 mismatch, SSCC ignored | :633, resolver: names the product, GTIN forms, SSCC contents, expiry/hold warnings | broken → fixed |
| `gs1_service._generate_barcode_b64` | :182, GS1 = Code 128 **without FNC1**, parens stripped; EAN-13 from first 12 digits of GTIN-14 | :147, real GS1-128 (FNC1 start + separators), EAN-13 only with valid check digit | invalid symbols → valid |
| `gs1_service._generate_svg_barcode` | :215, fake fallback | removed | fake → gone |
| SSCC serial (`generate_sscc`) | :171, company prefix cut to 7 digits | :127, whole 7–12 digit prefix, error when range used up | wrong SSCC → correct |
| `input_sanitizer._CONTROL_RE` | :40, **removed GS (0x1D) from every JSON body** | :41, keeps GS | every raw GS1 scan posted to scan-confirm/scan-consume/dispense/GRN broken → fixed |
| `van_sales` `/vans/{id}/pick/product` | :187, name/SKU search only | :187, resolver (barcode, GTIN, GS1 label) + `scan_match` | van driver could not scan → can |
| `lookup` exact (`/lookup/*?exact=true`) | :95 | :95, unchanged | generic id lookup; the pickers try it first, then the resolver |
| **new** `GET /api/v1/barcodes/resolve` (`endpoints/barcodes.py`) | — | :35 | one route for every screen; stock, production, sales, quality or label view right; 403 otherwise |

## Audit table: frontend scan points (after `4e8b342a`)

| Screen | Field | Status before → after |
|---|---|---|
| Warehouse floor pick / putaway (`warehouse-floor/page.tsx:89,91,127,129`) | ScanInput | had scan; GS separator lost, lot not checked → kept + checked |
| Goods receipt (`procurement/orders/[id]/page.tsx:522,523`, resolver :131,:150) | ScanInput ×2 | item code only, supplier GS1 label not read, scan Enter **submitted/reloaded the GRN form** → label sets lot + expiry + qty, form safe |
| Dispensing / material scan (`shop-floor/dispensing/page.tsx:65`, `MaterialScanPanel.tsx:62`) | ScanInput | had scan → same, via `lib/barcode` |
| Shipment dispatch (`sales/shipments/[id]/page.tsx` → `delivery/ShipmentScanPanel.tsx:49`) | ScanInput | **none** → scan to pick / load check, refuses wrong lot, product, expired, hold |
| QC inspection (`quality/page.tsx:215`) | ScanInput | **none** → lot/supplier label fills lot, batch, item |
| POS (`pos/page.tsx:332,471`, `pos/sales/page.tsx:88`) | BarcodeScanButton + `/pos/scan` | had scan → backend now the shared resolver |
| Van POS product (`van-sales/pos/page.tsx:170`, not edited) | EntityPicker | **no camera, barcode/GS1 not matched** → camera by default + van pick endpoint resolves the scan |
| Inventory receipt/issue/transfer (`inventory/page.tsx:321,371,416`), material-flow returns/reservations, shelf-life holds/validation, traceability, batch lots, costing, pricing … | EntityPicker (product/material/lot/location) | plain code only, camera only where opted in → camera by default, GS1/GTIN through the resolver, button no longer covers the field on a phone |
| Crates (`delivery/Crates.tsx:93`), attendance reader (`hr/attendance-reader/page.tsx:65`) | BarcodeScanButton | crate/badge codes, not item barcodes: unchanged |
| Integrations barcode page (`integrations/barcode/page.tsx:46`) | `/integrations/barcode/scan` | backend now shared |

## Not fixed (needs a decision or another owner)

- **Sales return creation has no line entry at all** (`lines: []`), so there is nothing to scan into. Building it is a feature, not a barcode fix.
- `van-sales/returns` is a redirect. Van returns live in the van POS page (not edited per brief). Its product picker gets the scan through EntityPicker; no change to that page is needed.
- `gs1 /scan/dispatch-validate` has no screen calling it. It stays an API; the UI dispatch check is the new ShipmentScanPanel.
- DataMatrix: the pdfme lot-label template already prints `gs1datamatrix`. The backend images are GS1-128, EAN-13, Code 128 and QR. No backend DataMatrix encoder was added.

## Tests

- **Unit (no DB)** — `unit_tests.txt`: 26 passed.
  - `test_m52_barcode_resolver_unit` (15): check digits; all scanner forms; regression where the lot swallowed (17); weights, counts, dates; GS1-128 codewords (FNC1 start + separator); EAN-13 validity; no fake renderer; long SSCC prefix; sanitizer keeps GS
  - `test_m52_backend_message_catalog`
  - `test_m52_s01_t006_authz_inventory`
- **Full no-DB suite** — `nodb_suite_full.txt`: 2510 passed, 0 failed (1106 DB-gated tests skip without a database). The first run had 1 failure, `test_every_backend_text_is_in_the_catalogue`: four new refusal texts had no sw/tr entries. They were added to `backend_messages.json`.
- **DB tests** (disposable PostgreSQL on m49-gate-pg:25432, template m62_tmpl), results in `db_results/`:
  - `095115`: 8/8 PASS. Files: `test_m52_barcode_resolver_db`, `test_m17_s02_t004_label_dispatch_db`, `test_m37_s04_barcode_material_flow_db`, `test_m38_s06_scan_pick_putaway_db`, `test_m48_s01_t014_scan_flows`, `test_m56_document_templates_db`, `test_m56_pos_cashup_db`, `test_m56_pos_completion_db`.
  - `095532`: 3/3 PASS. Files: `test_m52_s01_t006_authz_db`, `test_m59_van_day_end_db`, `test_m54_connect_van_map_db`.
  - The first resolver DB run (09:41) failed two cases and was removed from this folder after the fix: GS stripped by the sanitizer, and the test user lacked the POS right. `094419` is the green rerun.
- **Labels decoded by an independent decoder** (zxing-wasm, the same engine the phones use) — `label_decode/`, 12/12 match, EXIT=0:
  - GS1-128 lot (`]C1`, GS separator present), SSCC, net weight
  - EAN-13 (`]E0`)
  - Code 128 prepared lot
  - QR
- **Frontend checks:**
  - `tsc --noEmit`: 0 errors
  - eslint on touched files: clean
  - `test:i18n`: 5/5
  - `i18n-report`: exit 0
  - `next build` (NEXT_DIST_DIR=.next-barcode): EXIT=0
- **Browser, phone viewport 390×844** — `browser/`, `walk_output.txt`: 10/10 PASS, EXIT=0.
  - Setup: production build on :3254 with this change. Backend on :8264, own disposable DB seeded by `walk_seed.py` with POVU synthetic data and throw-away users holding only the rights each step needs.
  - Wedge scans are typed with GS sent as Ctrl+]. The camera is Chromium's fake device playing a GS1-128 case label (`make_camera_video.py`, frame in `camera_frame.png`).
  - Results:
    - `01`: pick refuses the GS1 label of the wrong lot ("Wrong lot: scanned FG-2612-B, this task is lot FG-2612-A.")
    - `02`: camera decodes the GS1-128 label with `window.BarcodeDetector` undefined (the iPhone path: zxing-wasm ponyfill)
    - `03`: right lot confirmed
    - `04`: GRN supplier label `(10)…(17)…(3103)…` sets lot and expiry; a product not on the PO is refused
    - `05`: QC lot label fills the lot
    - `06`: shipment refuses the wrong lot
    - `07`: GS1 label and SKU scans pick both lines (2/2)
    - `08`: EntityPicker resolves a GS1 label to the lot, with its camera button
  - Two real bugs were found by this walk and fixed in `4e8b342a`:
    - the ScanInput `<form>` nested inside the GRN/QC forms reloaded the page on Enter
    - the EntityPicker camera button covered the whole input on a phone

## Owner-only (real hardware)

- A real label printer (ZPL/TSPL) printing the GS1-128 / SSCC labels, scanned back by a handheld.
- A handheld keyboard-wedge scanner: configure it to send FNC1 as GS, either Ctrl+] or the GroupSeparator key, and to send an Enter suffix. The fields keep the GS (shown in the walk).
- An Android phone camera, and an iPhone over **HTTPS** (Safari blocks the camera on plain http).
