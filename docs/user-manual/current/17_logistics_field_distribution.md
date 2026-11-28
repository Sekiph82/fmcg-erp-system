# 17. Logistics, field and distribution

## Purpose
Covers import logistics (shipments, containers, customs documents, arrivals), the fleet register, the mobile Field app (rep day, collections, driver deliveries, outlet audits), Van Sales / mobile POS, the shop POS register, secondary sales (distributor sell-out) and the customer/distributor portal.

## Who can use it
- Staff screens are guarded per module. Route prefixes need any right in these modules: `/logistics` needs `logistics`; `/fleet` needs `fleet` or `logistics`; `/pos` needs `sales` or `stores`; `/secondary-sales` needs `sales`, `stores` or `store_performance`; `/van-sales` needs `sales`, `field` or `logistics`. The Logistics page tabs are shown with `logistics.view`.
- Field app (`/dashboard/field`): no menu permission. It shows only the tabs that fit your login: **My route** (you are linked to an active sales rep record), **My collections** (you are the assigned collector on open dunning cases), **My deliveries** (you are the driver of a trip from yesterday or later), **Outlet audits** (`field.audit`). `field.supervise` adds the **Team** link.
- Van actions (check-in, POS sale, payment, sync, stock): the van's driver, the rep on the van's route, or a user with `field.supervise` or `logistics.edit`. Creating/editing a van, loading stock, approving a reconciliation, fleet-wide reports and AI need `field.supervise` or `logistics.edit` ("Only a supervisor or logistics manager can do this").
- Confirming a collection needs `finance.approve`, and the person who recorded it cannot confirm it.
- Portal users sign in separately at `/portal` (not a staff login); roles OWNER, FINANCE, BUYER, LOGISTICS, VIEWER, CUSTOM.

## Screens
- Logistics: `/dashboard/logistics` with tabs Overview, Shipments, Containers, Arrivals, Documents, Fleet.
- Fleet: `/dashboard/fleet` (Vehicles, Drivers, Trips, Fuel Log, Maintenance, Incidents, Reports & AI).
- Field app: `/dashboard/field`; supervisor view `/dashboard/field/supervisor`.
- Van Sales: `/dashboard/van-sales` (Route Execution, Mobile POS, Van Stock, Reconciliation, Vans, AI Alerts).
- POS: `/dashboard/pos` (plus Sales and Sessions pages).
- Secondary sales: `/dashboard/secondary-sales` (list, Upload Data, Sell-Through Analysis, Dist. Inventory).
- Portal accounts (staff side): `/dashboard/portal`. Customer side: `/portal`.

## Main tasks
**Rep day (Field app, My route)**
1. Open `/dashboard/field`. The header shows Visited, Sold today and Target.
2. Tap a stop; it offers Call and Directions (a Google Maps link, opened in a new tab).
3. **Check in**: pick the result (Visited, no order / Ordered / Shop closed / Credit hold / Could not find shop), optional notes and outlet photo, **Save visit**. GPS is taken from the device when allowed.
4. **Shelf** needs a check-in first. **Order**: search products, enter quantities, pick delivery date and payment (Cash, M-Pesa, Credit), **Send order**. Prices come from the server; the order is saved as a DRAFT sales order for sales staff to confirm.
5. **Collect**: choose the open invoice, method (Cash, M-Pesa, Cheque), amount, M-Pesa code or cheque number, **Record collection**. The screen gives a collection number to hand to the customer as receipt. Finance confirms it later. For M-Pesa you can also **Send M-Pesa request to phone** (only to the customer's registered number).

**Driver day (My deliveries)**: **Start trip** (PLANNED or LOADING), open a stop, enter "received by", draw the customer signature, add up to 10 JPG/PNG photos, **Deliver** (GPS attached if allowed). Delivery creates the proof of delivery and cuts the invoice at delivery (emailed to the shop). **Not delivered** records a reason. **Finish trip** works only when every stop has a result ("N stop(s) still have no result").

**Finance confirmation**: Finance opens the collection (Receivables) and confirms; cheques must first be recorded as deposited and are confirmed only after the bank clears them. Confirming posts a payment on the invoice.

**Van sales**: Van Stock to load stock; Route Execution for visits (check-in, check-out, missed); Mobile POS for sale, return, exchange or credit; Reconciliation for the daily close-out, approved by a supervisor.

**Portal (shop or distributor)**: tabs Order, Promotions, Orders, Statement, Claims, Support, Feedback, Points. Opening an order shows a tracking timeline (received, confirmed, preparing, on the way, delivered) and an estimated arrival; for M-Pesa orders a **Pay with M-Pesa** button sends a prompt to the account's registered phone. Placed orders become DRAFT sales orders (source DISTRIBUTOR); credit limit is checked when staff confirm.

## Statuses
- Delivery trip: PLANNED, LOADING, IN_TRANSIT, COMPLETED, CANCELLED. Trip stop: PENDING, DELIVERED, PARTIAL, FAILED, RESCHEDULED.
- Collection: PENDING (awaiting finance), DEPOSITED (cheques), CONFIRMED, cancelled/bounced by finance.
- Van: ACTIVE, INACTIVE, ON_ROUTE, IN_REPAIR. Van visit: PLANNED, CHECKED_IN, COMPLETED, MISSED, SKIPPED. Van reconciliation: OPEN, SUBMITTED, APPROVED, DISCREPANCY.
- Import shipment: DRAFT, BOOKING_CONFIRMED, CARGO_LOADED, IN_TRANSIT, ARRIVED_PORT, CUSTOMS_HOLD, CUSTOMS_CLEARED, OUT_FOR_DELIVERY, DELIVERED, CANCELLED. Container: EMPTY, LOADING, LOADED, IN_TRANSIT, AT_PORT, CUSTOMS_HOLD, RELEASED, RETURNED. Customs document: DRAFT, SUBMITTED, APPROVED, REJECTED.
- Secondary sales upload: PENDING, VALIDATED, PROCESSED, REJECTED.

## Rules that refuse actions
- Not a rep: "You are not set up as a field sales rep. Ask your sales manager to link your login." Customer not on your route: "This customer is not on your route."
- Delivery date in the past: "The delivery date cannot be in the past." A product may appear once per order.
- Collection amount above the invoice's open balance (including collections awaiting confirmation) is refused; an M-Pesa collection needs the confirmation code; the same M-Pesa code cannot be recorded twice.
- Delivering a stop twice is impossible: a resend returns the existing proof ("duplicate"), and a stop already delivered/failed refuses with "This stop is ...". Delivery needs the trip started ("Start the trip first.").
- Every retryable field action carries a client reference, so a resend never creates a second record; a reference already used by another user is refused ("Duplicate reference.").
- Photos and signatures must be JPG or PNG and pass the malware scan.
- POS: only one open register session per user ("You already have an open session. Close it first."); a sale needs an open session and at least one line; a sale cannot be voided twice.
- Portal: only OWNER/BUYER place orders, only OWNER/BUYER/LOGISTICS submit claims; at most a daily number of support tickets.

## Offline behaviour (verified)
Only Van Sales POS keeps work offline: unsent sales and payments wait in this browser (local storage, key per van) and go up with **Sync now** through the van sync; every item has an offline id, so a resend is skipped as a duplicate and nothing is booked twice. The rest of the Field app needs a connection. The service worker never caches API data and never queues ERP writes.

## Simulator vs live
- Maps: only a "Directions" link to Google Maps is built in; there is no in-app map, routing or carrier integration. Order ETA is a straight-line estimate (distance times 1.3 road factor at about 30 km/h, 25 km/h for motorbikes, 10 minutes per stop), not live traffic.
- M-Pesa (STK request, portal and POS payments): works against the Daraja simulator in development (`MPESA_ENV` sandbox or a local override URL); live Safaricom needs production credentials and activation.
- GPS comes from the device browser; no external telematics feed.
- Shipments, containers and customs documents are manual records kept by staff; no live carrier, port or customs-authority feed.
