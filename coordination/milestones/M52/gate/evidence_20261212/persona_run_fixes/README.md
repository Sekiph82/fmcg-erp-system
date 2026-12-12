# Fixes found by the R23-18 forced persona run (2026-12-12)

The first forced run (started at ae5d5272, stopped after the first jobs) showed per owner job 7 FAIL and 3 BLOCKED. Causes:

1. **M-Pesa analytics 500** (`GET /api/v1/analytics/payments/mpesa`): the recent-failures list read `failure_reason`, which `MpesaTransaction` does not have (the Daraja text is `result_description`). Any FAILED M-Pesa transaction made the endpoint answer 500. Fixed in `analytics.py`; `test_r24_mpesa_analytics_failed_db` FAILs without the fix and PASSes with it.
2. **Quotes list had no way to reach older quotes**: `GET /quotations/` returns the newest 50 and the page had no search, so after 250+ synthetic e-sign quotes the seeded `M52-Q-0001` could not be opened from the list (e-sign request/cancel/view cells BLOCKED). Added `search` (part of quote number or customer name, case-insensitive, `%`/`_` literal) to the endpoint, a search box on the quotes page (en/sw/tr), and the persona driver uses a page's search box when the row it needs is not on screen. `test_r24_quote_search_db` PASS.
3. Environment, not code: the SAML simulator IdP (9440) and the e-sign simulator (9450) were not running and the seed had not been re-run; started and re-seeded before the forced run.
4. Four `Failed to fetch` cells (inventory traceability/serials, production warehouse links, QA governance) passed when run alone; watched in the forced run.

Checks: affected DB files 5/5 PASS (`db_affected_5.log`, `db_results_20261212_131749.*`), no-DB 2510 passed / 1123 skipped (DB-gated), tsc + eslint OK, `next build` OK.
