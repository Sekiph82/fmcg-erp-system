# Unpriced products emptied the portal and field catalogues (found by the walk, 2026-12-13)

Symptom: walk flow LG-2 (shop portal order) failed in all 6 cells: the portal showed "No products found".

Cause: the portal catalogue took the first 50 active products by name, and only then dropped those without a price. The field catalogue did the same with the first 60. Walk runs had added unpriced products whose names sort first, so page 1 held no orderable product. The field app's offline price copy would have been empty in the same way.

Fix (`portal_self.catalog`, `field_app.catalog`): price first (with the per-request pricing cache), then page. `has_more` now counts priced products.

| File | What it shows |
|---|---|
| `db_test_without_fix.txt` | `test_m52_catalog_unpriced_db.py` (70 unpriced products named before 1 priced) with the fix reverted: FAIL. |
| `db_tests_touched.txt` | With the fix: that test plus the portal, field, supplier portal, approval inbox, authz, tenancy and CONNECT order DB files: 15/15 PASS. |
| `nodb_targeted.txt` | Backend tests without DB for portal/field/catalog/pricing. |
| `walk_LG-2_PR-1_desktop_en.log` | Walk rerun on the walk stack after the fix: LG-2 and PR-1 PASS. |
