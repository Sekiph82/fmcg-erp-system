# 13. Manufacturing / MES

## Purpose
Plan and run production: BOMs and recipes, MPS/MRP planning, production orders and work orders, shop-floor operator terminal, scan-based material dispensing and consumption, plus maintenance, kanban, co-packing, subcontracting, NPD and utilities. Example used below: POVU 2-for-1 dish soap, 750 ml HDPE bottle.

## Who can use it
Access is checked by module rights (`module.action`, with `_all` / `_own_scope` variants). Reading needs any right in the module group; changing needs a right other than view/export; approve/release-type actions need an approval-level right.
- Production, work orders, planning, shop floor, MPS: `production.*`, `production_execution.*`, `planning.*`, `shop_floor.*`, `mps.*`. Operator sessions on the shop floor use `shop_floor.view_own_scope` / `production.view_own_scope`.
- MRP: `mrp.*` (or the production group). BOM: `bom.view/create/edit/export/ai`. NPD: `npd.*` (advance needs `npd.advance`). Co-packing: production or procurement. Kanban: production group or `inventory`.
- Dispensing (weigh and label raw material): `wms.edit`, `inventory.edit` or `production.edit`; otherwise "Warehouse or production edit permission is required for dispensing."
- Machine/operator pages (`/machine-ops`): view = `production.view`; changes = `production.edit`; approval steps = `production.approve`.
- A production order cannot be approved by its creator ("The order creator cannot approve the same production order").

## Screens (sidebar, Dashboard prefix)
- Production `/production` (plans, orders, work centers, routing, scheduling, WIP, OEE, downtime, labor, costing, variance, waste/yield, batch lots, reports).
- Production Execution `/production-execution` (order list, order detail with genealogy, work-order queue).
- Shop Floor `/shop-floor` (dashboard, Operator Terminal, Material Dispensing, Work Center Queue, Downtime Board, Shift Handover, supervisor view).
- Machine Ops `/machine-ops`; BOM `/bom`; Recipes `/recipes`; MPS `/mps`; MRP `/mrp`; Planning `/planning`; Co-packing `/copacking`; Subcontracting `/subcontracting`; NPD `/npd`; Maintenance `/maintenance`; Kanban `/kanban`; Material Flow `/material-flow`; Materials `/materials`; Utilities `/utilities`; Utility Management `/utility-management`.

## Main tasks
**Build the master data.** BOM: create, add lines, then use Advance: DRAFT, UNDER_REVIEW, APPROVED, RELEASED (releasing supersedes the earlier released BOM of the same product). Recipes: DRAFT, APPROVED, OBSOLETE (approve / obsolete / duplicate actions).

**Plan.** MRP: run a forecast and an MRP run (QUEUED, RUNNING, COMPLETED, FAILED). Suggestions start DRAFT; approve (or reject), then Convert. A PROCUREMENT suggestion becomes a Purchase Requisition; a PRODUCTION suggestion becomes a production order. Converting an unapproved suggestion is refused ("Suggestion must be APPROVED before converting"). MPS plans can be generated from MRP, capacity-checked, approved and released.

**Run an order (Production Execution).**
1. New Order (product, planned qty, batch no; blank batch is auto-generated). Status DRAFT, then PLANNED.
2. Approve (a second person), then Release. Release is refused until approval is recorded.
3. Add work orders (steps) and materials; Issue Material (Return is also available).
4. Start the order; start each work order. A step with a dependency cannot start until the earlier step is complete.
5. Pause / Resume; Complete each work order (refused if required in-process QC checkpoints have not all passed); then Complete the production order (refused until all work orders are completed) and Close it.
6. Split (quantities must sum to the planned qty), Merge (same product, UOM, BOM, routing), Rework (only from a completed or closed order). Genealogy and Batch Record are on the order.

**Shop floor.** The operator opens a session on the terminal (machine and work center are checked against the work-order assignment and operator qualifications), starts a work order, updates quantities, logs scrap, downtime, notes, calls for help, triggers a QC checkpoint, and finishes. Supervisors approve handovers and record overrides.

**Dispense and consume with scan.** Material Dispensing lists released orders with raw-material lines. Scan or enter the warehouse source lot, enter the weighed quantity by hand, and issue: a prepared-lot label is produced (reprint available). At the machine, scan the prepared lot or lot to consume it against the work order.

## Statuses
- Production order (execution): DRAFT, PLANNED, RELEASED, IN_PROGRESS, PAUSED, COMPLETED, CLOSED, CANCELLED.
- Classic production plan order: PLANNED, RELEASED, IN_PROGRESS, COMPLETED, CANCELLED.
- Work order (execution): PENDING/READY, IN_PROGRESS, PAUSED, COMPLETED.
- Prepared/lot quality: RELEASED, QUARANTINE, PENDING_INSPECTION, QC_HOLD, BLOCKED, REJECTED, REWORK_PENDING.
- Breakdown: OPEN, IN_REPAIR, RESOLVED. PM task: PENDING, IN_PROGRESS, COMPLETED, OVERDUE, SKIPPED. Asset: ACTIVE, IDLE, UNDER_MAINTENANCE, DECOMMISSIONED.
- NPD stages: IDEA, CONCEPT, DEVELOPMENT, PILOT, LAUNCH, LAUNCHED; advancing is refused while gates are unapproved.

## Rules that refuse actions
- Invalid status jump: "Cannot transition order from X to Y".
- Planning changes after approval are locked; cancel and recreate to change approved scope.
- Scan-consume refusals: "Lot ... is in quarantine"; "Lot ... expired on ..."; "... is not in this operation's recipe"; "Prepared lot ... was already consumed" / "dispensed for a different work order"; "Unknown barcode".
- Dispense refusals: wrong material for the lot, quarantined or expired lot, weighed quantity outside tolerance ("re-weigh before issuing").
- Scan-consume needs an Idempotency-Key; reusing a key with a different payload is rejected, a repeat of the same request does not consume twice.
- Shop-floor actions need the production order IN_PROGRESS and an active operator session assigned to that work order.

## Simulator vs live
- Working in the app: all screens above; barcode resolve for material, lot, prepared-lot and GS1 codes; label printing over raw TCP (ZPL/TSPL, private network addresses only); MQTT-to-IoT ingest bridge (enabled by `MQTT_BROKER_URL`; at-most-once delivery) and `/iot/ingest` API (`iot.ingest` right).
- Not built: no direct PLC/OPC-UA/Modbus drivers (OPC-UA needs an edge gateway publishing to MQTT); no electronic scale integration (weight is typed in); scanners work as keyboard input.
- Machine and utility connectors have been exercised only against local test data and simulators in development; verify with your own broker, printers and devices before go-live.
- Several AI panels (production, MPS, kanban, shop-floor) are recommendation lists reviewed by a person; they do not act on their own.
