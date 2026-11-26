# M52.S01.T006 authorization review (2026-11-27)

Evidence: `backend/scripts/authz_inventory.py` (real app route table) -> `route_inventory.json`, `route_inventory_summary.md`.
Tests: `backend/tests/test_m52_s01_t006_authz_inventory.py` (static), `backend/tests/test_m52_s01_t006_authz_db.py` (DB, flag `M52_DB`).

## Method
Every APIRoute is classified: public (PUBLIC_ROUTES), realm (portal/supplier), permission dependency (explicit, router-level or
module baseline guard), body check, helper check, or login-only. Flags are candidates; each was read by hand.

## Confirmed defects fixed
| Where | Defect | Fix |
|---|---|---|
| `van_sales.py` (all van routes) | Van data (van, stock, visits, sales, reconciliations, summary report) readable, and van admin (create/edit van, load stock, approve reconciliation, fleet reports, AI run/ack) callable, by any user holding a sales/field/logistics right; no audit trail | Per-van check (driver, route rep, `field.supervise`, `logistics.edit`) on reads/actions; manager-only for admin, fleet reports, AI; list shows own vans only; day-log GPS list own-only unless `field.supervise`; audit entries (module `van_sales`) for every change |
| `search.py` | Global search returned customers, suppliers, orders, invoices, POs, materials to any signed-in user | Category returned only with a right in the owning module |
| `audit.py` `/audit/export` | Export needed only `audit.view` | Needs `audit.export` (or `auditor.export`) |
| `payroll_ke.py` `/etims/submit`, `/shif-tiers`, `/shif-tiers/seed-defaults` | State-changing on `payroll_ke.view` | `payroll_ke.create` |
| `integrations.py` `/marketplace/{code}/test` | Writes a plugin event on `integrations.view` | `integrations.edit` |
| `utilities.py` `/number-series/next/{module}` | Consumes a document number on `utilities.view` | `utilities.manage` |
| `report_builder.py` `PATCH /ai/recommendations/{id}` | Changes a recommendation on `reports.view` | `reports.edit` |
| `calendar.py` `DELETE /bookings/{id}`, `POST /bookings` | Any user cancelled anyone's booking; `booked_by` came from the body | Booker or calendar admin only (404 otherwise); `booked_by` set from the session |
| `data_sync.py` `GET /data-sync`, `/quality` | Source URLs, mappings, run history for any user | CRM view_all/edit_all or superuser |

## Reviewed and cleared
- Unauthenticated, not public: none (static test). Public routes all exist in PUBLIC_ROUTES.
- Mutating on a view-only router right: 15 left, all reviewed (handler `_need(EDIT|APPROVE)` in cms/cms_layout, compute-only POSTs in bom/gs1, own-default set in companies); pinned in the static test.
- Signed callbacks: M-Pesa (3 routes) `verify_mpesa_callback`; WhatsApp `verify_meta_signature`; Twilio signature; Africa's Talking URL secret; Meta social signature; Pesapal IPN is unsigned by design and trusts only a server-side `GetTransactionStatus` answer.
- Impersonation: `users.impersonate` or superuser, privilege ceiling (no rights gained), no superuser target, no nesting, approvals/passwords/2FA blocked while acting as another user, every start audited.
- Agent tools: every data tool calls `_need` for the owner's rights; write tools only create approval requests (`pat_service.decide` needs a different person with `crm.edit_all`); `kb_search`/`brand_context` return approved help/brand text only. MCP tools run as the token's user with the same checks.
- M47 audit items (approvals, chatter, service desk, calendar events, calendar privacy) are already fixed in the code.
- The 174 remaining login-only routes: self-service (own notifications, devices, 2FA, ESS, own meetings, own calendar subscriptions, own tokens), or helper-checked (`_account_for`, `_thread_for`, `_job`, `_conv`, `_record`, `_manage`, `_admin_mailbox`, `require_access`, `_my_*`, `_collect_scope`, `_rep_or_403`, `_perm`). Pinned in `tests/fixtures/m52_t006_reviewed_login_only.json`.
- Export routes on a view right with no `.export` permission defined in the role seed (utility CSV exports, traceability timeline export, custom-object export): left; the module has no export action to require. Custom-object export is record-scoped (`cos.visible`) and column-masked.

## Deferred
- **Row-level company isolation of business data.** `company_id` exists on 47 mapped models (sales orders, purchase orders, CRM records, payroll, ...), but only `/companies` and branches check `UserCompanyAccess`; no other route filters by the caller's companies, and `users` has no company binding. This is a tenancy design decision (one organisation with several companies today), not a one-line fix; the inventory lists the models and routes (`company_scope_not_visible_in_handler`, 226 routes). Prospecting (`m50_*`) and service-QA (`sa_*`, `kb_gap_proposals`) tables carry no `company_id` and, with CRM records unscoped as well, adding it alone would not isolate them; no migration 0084 was created.
- Low items left: any user can create e-mail templates and call scripts; `calendar/shifts` lists every shift; `/sensitive-data/policy`, `/platform-depth/status` expose configuration flags only.
