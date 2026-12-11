# Backorder handed to production (owner follow-up 2026-12-11)

Owner: in scenario A the open quantity that stock cannot cover must go to the production plan when it can be made:
next week's planned 2000 becomes 2000 + 2900 backorder = 4900, if materials and the plan allow.

## Behaviour (`backend/app/services/backorder_production_service.py`, migration `20270102_0145`)
- On confirm (after reserving free stock) each line's backorder = ordered - max(reserved, shipped) - already handed to
  production. It is added to the product's earliest open PLANNED production order (same warehouse), which grows; with
  no open order a new PLANNED one is made from the approved active recipe (starts tomorrow 06:00, at least one shift,
  longer when the routing's slowest work center needs it).
- Checks before anything changes: recipe materials (per unit x new total x loss) must be free in usable material stock
  after what other open production orders need; when the product has an active routing with work-center capacity, all
  active production orders on those work centers inside the window must fit it. On failure nothing changes and the
  line keeps the reason ("Material ... is short: ...", "Capacity is short: ...", "No approved active recipe ...").
- A grown order that was approved loses its approval (approve again). A product's planning is serialised with a
  transaction lock; a line is never handed twice. Cancelling the sales order takes its quantity back out of a still
  PLANNED production order.
- `POST /sales/orders/{id}/plan-backorder` retries (materials arrived, recipe approved). The order page's
  "Backorder and promise dates" panel shows "Added to production: N", or the reason, and an "Add backorder to
  production" button. ATP then promises from the grown order.

## Tests (`backend/tests/test_r24_order_stock_integrity_db.py`, now 10)
- scenario A: three concurrent confirms -> next week's 2000 grows to 4900 (900 + 1000 + 1000), every order promised
  next week; a second planning pass hands nothing twice;
- scenario B: no recipe -> lines keep "No approved active recipe ...";
- materials short (1200 KG for 1450 KG needed) -> plan stays 2000, reason on the line;
- no open order -> new PLANNED 300; filler then full with a released 30 h run -> not planned, "Capacity is short";
- cancel takes the 1000 back out (3000 -> 2000).

## Runs
- `db_r24_10tests.log`: 10 passed.
- `db_affected_run1_template_not_upgraded.log`: 12 files FAIL with `UndefinedColumn` - the m62_tmpl test template had not
  received migration 20270102_0145 (runner clones the template, it does not migrate it). Template upgraded to head.
- `db_affected_run2.log` / `db_results_run2.md`: 45 files (sales, production, MPS, subscription, quotation, portal,
  Shopify, invoicing, van, connect orders, authz) 45 PASS.
- `nodb.log` 2509 passed, 0 failed; `next_build.log` OK; tsc and eslint clean.

Note: the line's reason text is English (it names materials and work centers); labels around it are translated.
