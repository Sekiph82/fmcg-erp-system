# CPQ and finance (current behaviour)

## Purpose
Quote-to-cash and accounting: quotations with discount approval, price lists, dynamic pricing, e-signature, contracts, recurring orders, collections and card/M-Pesa payments, general ledger, bank reconciliation, dunning, commissions, expenses, fixed assets, dimensions, tax/eTIMS, 3-way invoice match and landed cost.

## Who can use it
Permission codes actually checked (superuser always passes):
- Quotes: `sales.edit` / `sales.create` to change; `sales.approve` or `crm.edit_all` to approve a discount; CPQ settings and templates: sales managers only.
- Finance (journals, budgets, costing, periods): `finance.view / create / edit / approve / configure / export / post`; M-Pesa reconciliation: `mpesa.reconcile_payment`, `mpesa.view_transactions`.
- Bank reconciliation, Bank API: finance module access.
- Payment links: `sales.create` or `finance.create` to create; refund request `finance.create` or `finance.edit`; going live and refund decisions `finance.approve`.
- E-signature: `esign.view / request / sign / cancel / admin`.
- Invoice match and landed cost: `finance.view / edit / approve / configure / post`.

## Screens
| Area | Where |
|---|---|
| Quotations, share links | Sales > Quotes (`/dashboard/sales/quotes`) |
| Price lists (approval queue, compare, margin, import) | `/dashboard/price-lists` |
| Dynamic / AI pricing | `/dashboard/dynamic-pricing` |
| Contracts | `/dashboard/contracts` |
| Recurring orders (templates, pause/skip, billing, generation log) | `/dashboard/recurring-orders` |
| Collections (cash, cheque, M-Pesa) | Sales > Collections |
| Payment links (card checkout) | Panel on a Sales invoice page |
| Finance hub: Accounting (journal, ledgers, trial balance, P&L, balance sheet, period closing, controls), Budget, Cashbook, Costing, Receivables, VAT returns (VAT3), Exchange rates, Posting rules, M-Pesa reconciliation, eTIMS | `/dashboard/finance/...` |
| Bank reconciliation (accounts, import, statements, rules, open items) | `/dashboard/bank-reconciliation` |
| Dunning (policies, cases, work queue, credit holds, aging) | `/dashboard/dunning` |
| Commissions (rules, targets, transactions, payouts) | `/dashboard/commissions` |
| Expenses (claims, advances, approval queue, categories, policies) | `/dashboard/expenses` |
| Fixed assets, Dimensions, Tax & Regulatory, 3-way match, Landed cost | `/dashboard/fixed-assets`, `/dimensions`, `/tax`, `/invoice-match`, `/landed-cost` |
| E-signature (internal signature requests) | `/dashboard/esign`; provider keys under Integrations > Provider keys |

## Main tasks
**Quote to signature.** Create a quote (at least one product line). "Send" (DRAFT only). Customer accepts (SENT only); then convert to a sales order (ACCEPTED only) or make a contract. Discounts above the configured levels need approval, level by level, each by a different approver holding the level's permission; "The person who set the price cannot approve it." A sales order cannot be confirmed or a quote sent while discount approval is open. Share links can be created and revoked. Signature: either the internal e-signature request, or a DocuSign / Acrobat Sign envelope from an approved quote or an approved/active contract (status is polled; webhooks only trigger a re-read).
**Order to cash.** Confirm a sales order (credit check), invoice it, record a collection. Collections: cash, cheque (deposit first, confirm only after bank clearance; bounce allowed before confirmation) and M-Pesa (needs the confirmation code). Finance confirms and reconciles; confirmation posts to the ledger.
**Card payment.** On an invoice: "Create payment link", send the shown link (shown once). The customer pays on the hosted page (Pesapal; Flutterwave adapter also present); the card number never enters the ERP. Use "Register IPN URL", then "Request live" and a different finance user "Approve live" to leave sandbox. Refunds: request, then a finance approver decides.
**M-Pesa.** Customer payments, status query and retry under Integrations > M-Pesa; reversal through the Daraja Reversal API (needs initiator credentials, otherwise refused); reconcile bank-side matches under Finance > M-Pesa Reconciliation (Manual Match, Mark as Exception).
**Journals and periods.** Journal DRAFT -> post -> reverse. Posting is refused to control accounts, inactive accounts and closed/locked periods. A period must be closed before it is locked. Budgets: DRAFT -> approved by someone other than the requester -> LOCKED.
**Bank reconciliation.** Import a statement file, "auto-match", manual or split match, adjustments, then close -> lock (reopen allowed before lock).
**Dunning.** Policies with levels, run overdue detection, cases, send reminder, promise-to-pay, dispute, apply/release credit hold.
**Expenses.** Claim -> submit -> manager approval -> finance approval -> pay (or reject/return).
**eTIMS.** Finance > eTIMS: submit an invoice to KRA, retry or cancel a submission.

## Statuses
- Quotation: DRAFT, SENT, ACCEPTED, REJECTED, EXPIRED, CONVERTED.
- Internal signature request: PENDING, SIGNED, DECLINED, EXPIRED. Provider envelope: CLAIMED, SENT, DELIVERED, COMPLETED, DECLINED, VOIDED, CANCELLED, EXPIRED, UNKNOWN, FAILED, INVALIDATED.
- Payment link: ACTIVE, PAID, TEST_PAID, REVOKED. Card payment: PENDING, COMPLETED, FAILED, INVALID, REVERSED, EXPIRED. Test payments show TEST_SETTLED and never reach collections or the ledger.
- Journal: DRAFT, POSTED, REVERSED, VOID. Budget: DRAFT, APPROVED, LOCKED. Fiscal year: OPEN, CLOSING, CLOSED, LOCKED.
- Expense claim: draft, submitted, manager_approved, finance_approved, rejected, paid, cancelled.
- eTIMS: DRAFT, READY, PENDING, SUBMITTED, ACCEPTED, REJECTED, RETRY_PENDING, CANCELLED, FAILED, ERROR.

## Rules that refuse actions
- "Credit limit exceeded. Limit: ..., Outstanding: ..., Order: ..., Available: ..." when confirming an order.
- Collections: "Currency mismatch", "The amount is more than the invoice's open balance (including collections awaiting confirmation).", "The invoice does not belong to this customer.", "The invoice is not open." KES and USD are kept separate.
- Quotes: "Only DRAFT quotes can be sent", "Only SENT quotes can be accepted", "Only ACCEPTED quotes can be converted to Sales Orders", "Cannot revise a converted quote". Approvals cannot be given while acting as another user.
- Invoice match: exceptions need a justification; duplicate-suspected invoices must be resolved first; missing-source, blocked or overbilled lines cannot be exception-approved.
- Landed cost: goods receipts must be posted before allocation; posting needs an open accounting period.
- Real card money needs LIVE environment, the live switch (`CARD_PAYMENTS_LIVE_ENABLED`) and two finance people.

## Simulator vs live
No payment, signature or tax account exists yet. Everything below is tested only against local simulators or documented contracts:
- **Pesapal, Flutterwave, M-Pesa Daraja (incl. reversal):** simulator-tested; success, pending, decline, late callback and refund each settle once; callbacks are only hints, the status is re-queried. Needs the owner's credentials to go live.
- **DocuSign, Acrobat Sign:** simulator only (SIMULATED mode); LIVE needs `ESIGN_LIVE_ENABLED`, owner activation and credentials. Internal e-signature works in the app.
- **KRA eTIMS:** the built-in connector is a simulation (always answers accepted); real use needs `ETIMS_API_URL`, PIN, branch and device serial.
- **Bank API:** demo data only. Real bank statements via file import work.
- Ledger, collections, cheques, dunning, commissions, expenses, fixed assets, dimensions, invoice match and landed cost run fully in the app.
