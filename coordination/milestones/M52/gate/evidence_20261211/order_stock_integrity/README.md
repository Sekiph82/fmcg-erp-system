# Orders racing for limited stock (owner question 2026-12-11)

Owner scenarios:
- A: stock 100 of a 0.6 L shampoo SKU; three distributors add 1000 each at the same second; 2000 planned next week.
- B: stock 5; ten customers order at the same moment; nothing planned for 10 days.

## Before (read from the code)
- No channel (back office, distributor portal, field app, Shopify import) checked stock on order entry or confirm.
  The only guard was the manual "Allocate" step (all-or-nothing, row-locked).
- A shipment could be made from an unallocated order and its dispatch decremented other orders' reservations.
- Van sales had no lock and clamped stock silently at zero.
- Credit check locked only the order: two orders of one customer confirmed together both passed; confirmed but not
  invoiced orders did not count against the limit.
- No partial allocation / backorder, no available-to-promise, production plans never fed promising; MPS ignored
  confirmed orders without a warehouse.
- Quotation -> order numbers were count+1 (collide when two convert at once); subscription AUTO_CONFIRM wrote
  CONFIRMED directly (skipping credit/discount checks).

## After
- Confirm of an order that names its warehouse reserves the free stock at once (first come, first served); the rest
  stays open as a backorder. Allocate takes `allow_partial` (free stock now, backorder the rest; later allocates top up).
- Stock rows are locked in a fixed order (allocate, dispatch, van) so concurrent requests cannot deadlock.
- Dispatch may use only the order's own reservation plus free stock (422 STOCK_RESERVED_FOR_OTHER_ORDERS otherwise);
  a shipment cannot exceed what the order still has to ship (422 OVER_SHIPMENT), lines are matched to order lines.
- Van sale locks the van stock row and refuses a sale above what the van holds (422 VAN_STOCK_SHORT).
- Credit check locks the customer row and counts open confirmed orders not yet invoiced.
- Available to promise (`app/services/atp_service.py`): free now, open orders ahead in the queue, planned supply from
  open production orders, confirmed production-plan lines and open purchase-order lines; `GET /sales/atp` and
  `GET /sales/orders/{id}/atp` (per line: reserved, backorder, promise date; earlier confirmed orders first).
- Distributor portal catalogue shows "In stock" or "On backorder · next supply <date>" (no stock figures); cart notes
  that backordered items are confirmed by staff and delivered when stock arrives. Sales order page: partial-allocate
  option and a "Backorder and promise dates" panel.
- MPS counts confirmed orders without a warehouse when the company has only one active warehouse.
- Quotation -> order numbering serialised with a transaction lock and skips taken numbers; subscription AUTO_CONFIRM
  goes through the normal confirm (a refusal leaves the order DRAFT with a warning in the generation log).

## Tests
`backend/tests/test_r24_order_stock_integrity_db.py` (disposable PostgreSQL from m62_tmpl, ECO_DB=1), 7 tests:
- scenario A: three concurrent confirms -> 100 reserved once, 2900 backorder; promise from next week's 2000 in
  confirmation order, the last in the queue cannot be promised;
- scenario B: ten concurrent confirms -> exactly 5 reserved (5 ALLOCATED, 5 CONFIRMED), no promise date;
- shipment cannot take another order's reservation; shipment cannot exceed the order;
- partial allocation keeps the backorder, tops up, cancel releases it;
- two concurrent confirms of one customer cannot both use the same credit;
- two concurrent van sales cannot sell more than the van holds.

Runs: `db_affected_run1_with_fails.log` (first run: 3 test-code errors in the new file, and
test_m52_s01_t006_authz sold from an empty van, now refused by design - the test loads the van first);
`db_affected_run2.log` 10/10 files PASS; `nodb.log` 2509 passed, 0 failed; `next_build.log` OK; tsc and eslint clean.
The two SERVICE_REQUIRED files in run 1 (MQTT, SMTP) are unrelated name matches; they run in the full suite.
