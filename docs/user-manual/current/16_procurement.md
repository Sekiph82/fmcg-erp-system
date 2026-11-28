# 16. Procurement

## Purpose
Buy materials: purchase requisitions (PR), RFQs, purchase orders (PO), blanket agreements, goods receipt (GRN), supplier payments, supplier master and qualification, shortage-driven suggestions, supplier portal, and 3-way invoice matching. Example: raw materials and the POVU 750 ml HDPE bottle from a POVU demo supplier.

## Who can use it
Module rights `procurement.*` (view, create, edit, approve, `_all` / `_own_scope` variants). Reading needs `procurement.view`; creating or changing needs a write right; approvals need `procurement.approve` (or `approve_all`) in the record's scope.
- Staff supplier-portal administration: read = `procurement.view`, change = `procurement.edit`; granting portal sign-ins also involves `partner_portal.manage_access`.
- Suggestions: `procurement`, `mrp` or `planning`. Supplier payments on a PO and invoice match approval touch finance rights (`finance.post`, `finance.approve`).
- You cannot approve or reject your own purchase request ("You cannot approve or reject your own purchase request."), except a superuser.
- Suppliers log in to the portal with their own accounts (not ERP users). Portal roles: OWNER, SALES, LOGISTICS, FINANCE, QUALITY, VIEWER. Acknowledge or propose ETA: OWNER, SALES, LOGISTICS. Upload documents: all except VIEWER. See payment status: OWNER and FINANCE, and only if the account was granted payment visibility. Prices are shown only if the account was granted price visibility.

## Screens (Dashboard prefix)
- Procurement `/procurement` tabs: Purchase Requests, Purchase Orders, RFQ, Deliveries, Suppliers, Blanket Agreements, Reorder Policies, Suggestions, Subcontracting; PO detail `/procurement/orders/[id]`.
- Suppliers `/suppliers` (create, active/inactive, qualification decision, preferred supplier, governance).
- Procurement suggestions `/procurement-suggestion` (runs, suggestions, groups, supplier compare, supplier prices, reports).
- Supplier portal (staff side) `/supplier-portal`: Onboard Supplier, accounts and their users, purchase orders per account, ETA, documents, invoices, payment, activity, reports.
- Invoice match `/invoice-match` (matches, blocked, duplicates, review queue, tolerance rules, reports).

## Main tasks
1. **PR.** New PR (lines with material, qty, unit, estimated cost). Submit, then a different approver Approves or Rejects (a rejection needs a reason; submitting requires at least one line). Statuses DRAFT, PENDING_APPROVAL, APPROVED, CONVERTED, REJECTED, CANCELLED.
2. **PO.** Convert an approved PR to a PO (PO no, supplier, order date, expected delivery, currency), or create a PO directly. Approve (DRAFT to APPROVED), then Mark Ordered (ORDERED). Approval is refused when the supplier is not qualified or approved for the PO dates (the supplier's block reason is shown, HTTP 409). Approval rules (approver user or role) can be configured. Cancel is allowed from DRAFT, APPROVED or ORDERED.
3. **RFQ.** Invite suppliers, record bids (a submitted bid cannot be changed), score the evaluation matrix, propose an award, approve or reject it by an assigned approver. The RFQ status is server-controlled; awards need an approved award proposal. An expired bid cannot be awarded and one award must use one currency.
4. **Supplier portal acknowledge / ETA.** Staff release the PO (APPROVED, ORDERED, PARTIALLY_RECEIVED or RECEIVED POs are visible). The supplier signs in to the portal, opens its PO, Acknowledges with a response (ACCEPTED, ACCEPTED_REVISED_ETA, PARTIALLY_ACCEPTED, REJECTED) and may Propose ETA. Staff review ETA proposals (ORIGINAL, REVISED, APPROVED, REJECTED) and uploaded documents.
5. **GRN.** On the PO, Record Receipt (received, accepted and rejected qty; received date). Post the GRN (DRAFT to POSTED; posting twice is refused "GRN already posted") to create stock movements, then Post inventory valuation. Valuation needs accounts mapped and, for foreign-currency POs, a saved exchange rate. PO statuses: DRAFT, APPROVED, ORDERED, PARTIALLY_RECEIVED, RECEIVED, CANCELLED. Incoming QC can start from the GRN (guide 15).
6. **3-way match.** Invoice match compares supplier invoice, PO and GRN. Overall results: FULLY_MATCHED, MATCHED_WITHIN_TOLERANCE, PARTIAL_MATCH, QUANTITY_MISMATCH, PRICE_MISMATCH, MISSING_PO, MISSING_GRN, DUPLICATE_SUSPECTED, BLOCKED, APPROVED_EXCEPTION, REJECTED, PENDING_REVIEW. Mismatched invoices are blocked; a reviewer Reviews, Approves exception (needs `finance.approve`) or Rejects. Tolerance rules are configurable.
7. **Payment.** On the PO, Record Payment (payment status pending, partially_paid, paid); recording on a cancelled PO is refused. Supplier-invoice payment lives in Finance.
8. **Suggestions.** Run a procurement suggestion run, adjust or approve suggestion lines, and convert the groups to PRs. MRP suggestions (guide 13) also convert to PRs.

## Rules that refuse actions
- Own-PR approval (above). Blanket-agreement releases cannot exceed the remaining commitment or fall outside validity; they must keep the agreement's terms. Accepted receipts against a BPA cannot exceed the PO quantity or agreement commitment.
- Portal: a supplier sees only POs of its own supplier account in released statuses; other POs return "Purchase order not found". A fully received PO cannot be responded to. Past delivery dates, rejection without a reason and a revised-ETA response without a date are refused. Wrong role: "Your portal role cannot ...".
- Portal acknowledge is idempotent: a repeat response from the same account for the same PO updates the one existing response instead of creating another.
- Portal uploads are scanned: an infected file is rejected ("The file was rejected by the malware scanner."); staff can download only CLEAN files. If no ClamAV host is configured, files stay NOT_SCANNED and are not downloadable by staff.
- Duplicate PO number: 409.

## Simulator vs live
- Working in the app: the whole PR to PO to GRN to payment record chain, RFQ, BPA, portal sign-in with e-mail and password, ETA and document workflows, invoice matching, tolerance rules.
- Portal invitations and password links depend on the e-mail connector; when it is not activated, staff can create a password link through the portal API (`/supplier-portal/users/{id}/password-link`; a button for it was not verified).
- Staff-side AI panels (portal, suggestions, invoice match) give recommendations that a person must accept.
- Supplier e-invoicing, EDI and supplier bank payment execution are not part of procurement; paying a supplier is recorded, not sent to a bank from this screen.
