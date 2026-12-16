# M60 G10b (dealer M-Pesa, Protomaps map, dealer screen checks): test summary

- No-DB backend suite: 2730 passed, 1268 skipped (DB-gated), 0 failed.
- Disposable-DB run (template = m66_tmpl brought to head 20270121_0260), 27 files, all PASS: test_m60_g10b_dealer_mpesa_db (7), test_m60_g10_dealer_model_db (4),
  test_m60_g10_dealer_routing_db (2), tenancy test_m52_s01_t017_tenancy_db (46, including the stamp-back-and-upgrade re-run of the migration), m54_connect_* (11 files),
  m52/m57 M-Pesa files, portal files, payment links, card payments, POS completion. Raw reports: db_results_*.md / .json.
- Message catalogue test (no DB), CONNECT path rules, route allow-list tests: pass.
- Frontend: tsc --noEmit clean, eslint clean on the touched files. CONNECT app: tsc --noEmit clean.
- Frontend i18n unit test: its "would_wrap" count (24) is in crm / developer / integrations / marketing files that this task did not touch.
- Browser + phone check (browser/): headless Chromium 1366x768 and 375x812, base map with and without the PMTiles file: 0 failed checks in both runs
  (results_with.json, results_without.json); screenshots are lean JPEGs.
