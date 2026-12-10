# R23-4..R23-10, R23-17 actions evidence (2026-12-10)

Gate result after this batch: `gate/actions/ACTIONS_SUMMARY.json` cell_status PASS 1092, FAIL 0, BLOCKED 6
(the 6 BLOCKED are LM-3: PWA install, Web Push and phone-camera scan need a real device/browser profile, owner-only).

Every cell keeps its numbered click log, readbacks and screenshots in `gate/actions/<category>.json` (shots are local only).

First full run of the 34 new/changed flows: 988 PASS, 97 FAIL. Root causes fixed (not test tweaks only):
- Product fixes:
  - Communication > Email tab needed `integrations.view`, although the mail API serves every user's own mailbox. Opened to crm/sales/marketing users (COM-1 as sales_manager).
  - Admin > Custom Fields (and every /dashboard/custom-fields route guard) needed `hr.view`, while the API serves company/sales/crm/inventory/procurement/production/hr/finance users. Aligned (CRM-2a as cmo).
  - `crm.approve_all` was referenced by the CRM workflow publish endpoint but defined nowhere, so only superusers could publish a workflow. Defined in seed and granted to cmo (SA-2 as cmo).
  - Dark theme: picker/menu pop-up lists used the translucent glass surface, so buttons below read through the options. Now opaque.
- Flow fixes:
  - Role variants mapped to roles that hold the right. Company-wide CRM (crm.edit_all, quotas, routing, workflows) and publishing (marketing.approve) go to cmo; knowledge-base authoring goes to cto. crm_manager/sales_manager/digital_marketing_manager keep the flows their rights allow.
  - AB-1/AB-2 three-person gate: cto builds and runs, m52_owner publishes and decides. The API refuses a gate decision by the agent owner or the run requester.
  - COM-2: meeting time spread over hours, so earlier runs no longer collide.
  - `pick` step scoped to the listbox and made locale-aware. Catalogue placeholders such as `{total_amount}` match rendered values.
- Stack incident: the 3252 frontend was briefly built without NEXT_PUBLIC_API_URL (logins hung); rebuilt and all affected cells re-run.

Files: `rerun_ab_crm2a_sa2_vssale.log`, `rerun_vssale_locale.log` (raw runner output), `nodb_suite.log` (backend no-DB suite: 2509 passed, 0 failed; skips are the DB-gated tests).
The raw log of the first run was lost when a helper agent emptied the scratch dir; its cells live on in the gate json files and were all re-run.
