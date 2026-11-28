# 14. Stock / warehouse

## Purpose
Hold stock by warehouse, lot and bin; receive, put away, pick and move it; count it; track shelf life; trace lots forward and backward; run recalls. Example: POVU 2-for-1 dish soap, 750 ml (SKU M52-DS-750).

## Who can use it
Access follows module rights (`module.action`, with `_all` / `_own_scope`). Any right in the module group lets you read; a right other than view/export lets you change; approve/release-type routes need an approval-level right.
- Inventory and stock movements: `inventory.view/create/edit`. Warehouses: `warehouses.create/edit/delete` (reading also open to `inventory` and `wms`).
- WMS (zones, bins, putaway, picking, counts): `wms` or `inventory` rights. Cycle count: `cycle_count`, `inventory` or `wms`.
- Shelf life: `shelf_life`, `inventory` or the quality group. Containers: `logistics`, `procurement` or `inventory`.
- Traceability: view = `traceability.view_all` or `quality.view`; record events = `quality.create/edit`; start a recall = `traceability.recall_initiate`; close a recall = `traceability.recall_close`; regulatory export = `traceability.regulatory_export`.
- Picking and putaway tasks assigned to someone else cannot be confirmed by another user ("This task is assigned to someone else").

## Screens (Dashboard prefix)
- Inventory `/inventory` (stock, lots, Receive Stock, Issue Stock, Transfer Stock, Adjust Stock, Movements) with `/inventory/serials` and `/inventory/valuation`.
- Warehouses `/warehouses`; WMS `/wms` (zones, locations/bins, quarantine, handling units, pick waves, `/wms/picking`, `/wms/replenishment`, `/wms/counts`, `/wms/reports`).
- Warehouse floor `/warehouse-floor` (mobile-style task screen for pickers and putaway operators).
- Putaway `/putaway` (tasks, `/putaway/rules`, execute page); Movements `/movements`.
- Cycle count `/cycle-count` (plans, tasks, entries, variances, reports); Shelf life `/shelf-life` (near-expiry, expired, lot aging, FEFO config, customer rules, retest queue, bulk hold, disposition, shipment and production validation).
- GS1 `/gs1` (barcodes, labels, SSCC, print queue, scan); Containers `/containers`; Traceability `/traceability` (search, forward, backward, genealogy, recalls, mock recall, regulatory, templates).

## Main tasks
**Receive.** Goods come in through a procurement GRN (see guide 16) or Receive Stock on the Inventory page (product, warehouse, quantity, optional lot and expiry). A putaway task is then created or added; the suggested bin comes from putaway rules.

**Put away by scan.** On Warehouse floor open the putaway task, scan the item and the target bin, confirm. The bin must be in the task's warehouse and not blocked. Scanning a bin other than the suggested one needs a reason ("Why a different bin?"). A task already completed or cancelled is refused, and a repeated scan on the same task cannot execute twice (the task row is locked).

**Pick (FEFO) by scan.** Open the picking task, scan bin, scan item, enter quantity, Confirm pick. Rules: wrong bin ("Wrong location: pick from ..."); wrong item; more than requested; less than requested needs a short-pick reason. FEFO: picking a later-expiry lot while an earlier unexpired, unblocked lot exists is refused ("FEFO: an earlier-expiry lot is available...") unless an override reason is given by a user with inventory or quality approval rights; the override is written to the FEFO audit log. Picking tasks move PENDING, IN_PROGRESS, PICKED, PACKED (or CANCELLED); packed or cancelled tasks are locked. A parcel invoice can be printed from the task.

**Dispatch.** Packing records and pick waves are on `/wms`; delivery documents are covered in the logistics guide. Picking and putaway scans are the scan-based steps; dispatch itself is a normal form action.

**Move and adjust.** Issue Stock, Transfer Stock between warehouses, Adjust Stock (reason required, new quantity cannot be negative). Every change writes a stock movement.

**Cycle count.** Create a plan, Generate tasks, count by scanning the item (a count against the wrong item, a closed task or a negative quantity is refused; an item cannot be counted twice on one task). Variances become pending adjustments; an approver uses Approve or Reject on the Variances screen. Approval posts the stock adjustment (the adjustment expense and inventory accounts must be mapped, otherwise 422). The WMS stock count has a separate flow: DRAFT, IN_PROGRESS, PENDING_APPROVAL, APPROVED (or CANCELLED).

**Quarantine.** In WMS use Quarantine to block stock of a lot or whole warehouse and Release to unblock. Blocked stock is excluded from FEFO ranking and bin suggestions.

**Trace and recall.** Search by lot; Forward follows a lot downstream, Backward follows it upstream to its inputs; Genealogy and a lot timeline (exportable). Recall: create (draft, under_review, active, contained, in_progress, completed, closed, cancelled), calculate scope, contain stock, add actions, build customer impact and notify, record returns, then Close. Mock recall and recall templates are available. Blockchain anchoring and the public QR verification page are present as features.

## Statuses
Putaway task: PENDING, IN_PROGRESS, COMPLETED, CANCELLED. Picking: see above. Stock count: see above. Lot quality release: UNRELEASED, QUARANTINED, ON_HOLD, RELEASED, REJECTED, REWORK, SCRAPPED. Recall action: pending, in_progress, completed, cancelled, overdue.

## Rules that refuse actions
- Issue or transfer beyond available stock: 422 "Cannot issue X units of '...' from '...'. Only Y available." No setting to allow negative stock was found in the code.
- Reversing a movement that would make stock negative is blocked.
- Valuation (`/inventory/valuation`) reports FIFO, weighted average or standard cost per item mapping; GRN valuation posting needs inventory and GRNI account mappings and a saved exchange rate for foreign-currency POs.
- Deleting a stock record or warehouse is permission-checked and can be refused when it is in use; warehouses can be deactivated or merged instead.

## Simulator vs live
- Working in the app: all screens and APIs above; scan endpoints (bin, lot, product) accept a code typed or entered by a keyboard-type scanner; GS1 parsing and label rendering; label printing over TCP 9100 (ZPL or TSPL) to private-network printers.
- Not built: no native handheld app or camera-scan driver was verified; no RFID or weighing-scale integration.
- The data-warehouse export simulator in the test tree is unrelated to physical stock.
- Recall customer notification is recorded in the app (Notify on the customer-impact list); whether a message is actually delivered depends on the activated messaging connectors (see the integrations guide).
