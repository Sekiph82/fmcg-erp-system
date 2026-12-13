# Field catalog pricing (perf kit finding), 2026-12-13

Finding (backend/perf/profile_driver.py smoke, 3-6 users): GET /field/catalog p50 0.8-1.0 s, p95 up to 2.3 s.
Cause: 60 products priced one by one; each resolve_price re-read the product-independent price-list headers
(customer, assignment, promo, default) and ran an unused unit-cost/margin check: ~6 queries per product.

Fix: resolve_price(..., margin=False, cache=dict) reads the candidate headers once per request; unit_price skips margin;
field catalog passes one cache. The price-list resolve endpoint and CPQ keep the margin check.

Measured with prof_catalog.py on m52_perf (60 products, first customer, no matching price lists):
- before: 360 queries, 970 ms
- after:    4 queries, 197 ms (includes first-call warm-up)

Tests:
- test_m52_field_catalog_pricing_db.py: cached prices == per-product prices (customer list, tier, promo, selling-price
  fallback), fewer queries (5 products: 24 -> 15), resolve endpoint keeps margin_pct. PASS (db_results_20261213_100841.md;
  100755 and 100822 are the two earlier attempts whose query-count bound was wrong; prices were equal in both).
- pricing-related DB files 8/8 PASS (pricing_db_files_9.txt; the 9th line is the first attempt of the new test).
- no-DB suite: 2527 passed, 1 failed (the new 422 text was missing from backend_messages.json; added; catalogue test 4 passed).
