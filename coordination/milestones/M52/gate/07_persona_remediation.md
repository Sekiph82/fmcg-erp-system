# M52 persona gate: remediation of the run-2 failures

Input: `coordination/milestones/M52/personas/results/*.json` (PASS 53,838, FAIL 1,298, BLOCKED 5,765, ACTION_VISIBLE_ONLY 353).
Everything below was found by reading code and screenshots only. Nothing was run (no driver, tests, servers, docker). The coordinator reruns the affected cells once.

Categories: (a) app defect, (b) driver false positive, (c) matrix generator expectation, (d) seed or fixture.

## FAIL groups

| Count | Reason | Cat | Root cause | Fix |
|---|---|---|---|---|
| 338 | empty main region | b | `checkAllow` read the main region once after a capped `networkidle`. The screenshots show `Loading...` (10 chars, under the 15-char floor). Pages: `[id]` routes, `/dashboard/field` (shows `Loading…` until `/field/me` answers), shop-floor, helpdesk. The same cells PASS in other locales, so it is timing. | `persona-matrix.mjs` new `decided()` waits up to 20 s for the access-denied state or real content (`LOADING_RE`, `isBlank`). Used in `checkAllow`. |
| 221 | route rendered for a DENY row | b | `checkDeny` judged right after settle. `RequirePermission` returns `null` while auth loads, so the page was blank (empty text, 197 cells). Where the denial appeared a moment later, its text was read after the `access-denied` count (24 cells, all with `data-testid="access-denied"`, sw/en strings such as `Ufikiaji Umekataliwa`). | `checkDeny` now waits with `decided()` before judging; a still-blank page after 20 s is PASS with note "no data shown". Real content still FAILs. 6 of the 24 were P05 `nav:my-hr` (see c below). |
| 160 | access-denied shown for an ALLOW row | d + a | 82 cells: field personas (P01-P07), `nav:field` / `ext:field:home` (`self.field_app` false). 78 cells: `marketing/ecommerce/stores`, `#ecommerce`, `#ads`, `#trade-spend` (see below). | field: seed fix. Marketing: app fix. |
| ~82 of 160 + 36 + 17 | field flag false, menu lacks `/dashboard/field`, route/stop BLOCKED (96 "no route stop") | d | `link_staff()` created `SalesRep`, `SalesRoute`, `RouteStop`, `Van`, `DeliveryTrip`, `DunningCase`, `FleetDriver` without a company. Their models declare no `company_id`, so the insert default `app_default_company_id()` pins the rows to the platform company. The persona works in POVU-KE and sees none of them under row-level security, so `/auth/me` (`auth.py:352 _work_links`) reported `field_app=false`. `Employee`/`Customer`/`Warehouse` already set `company_id`, which is why ESS (P09) worked. | `seed_personas.py` `link_staff()` ends with `UPDATE ... SET company_id = POVU-KE` for those tables (7 statements). |
| 78 (+ the nested ones below) | access-denied inside the page of a role that holds the view right | a | `RequirePermission` is the full-page 403. It was used around single buttons: `ecommerce/stores/page.tsx:37` (`stores.create`) printed "Access Denied" in the header for every role with only `ecommerce.view`. Same pattern in 13 more places. | 14 nested `RequirePermission` became `PermissionGuard` (renders nothing) in 12 files: marketing `ads` page + `[id]`, `brand-spend` page + `[id]` (2), `ecommerce/stores`, `influencers` page + `[id]` (2), `social-media` page + `[id]`, `surveys`, `trade-spend` page + `[id]` (2). |
| 134 | control "Futa" visible and enabled | b | sw "Futa" is the translation of Delete, Clear and Del; the driver matches by substring, so "Futa Vichujio"/"Clear" filter buttons counted. Same class: tr "Onayla" = Approve/Confirm/Acknowledge (8 cells), sw "Utawala" = Administration/Governance (6). | `actionRow()` in the driver: a locale word shared with other English labels (`sameWord()`) turns the would-be FAIL into BLOCKED "the en run decides". |
| 4 (+2) | control "Kenya Payroll" / "Kenya Bordrosu" | c | `guards_in()` took the next `tx()` after `const canCreatePayroll = hasPermission(...)`, which is the page `<h1>`. | Generator: a guard on a `const x = ...` line gets no hint (row becomes BLOCKED "no label"). |
| 66 | API answered 409 (`portal-self/orders/<other>`) | d | A portal request runs in the company of the `portal_users` row; `_customer()` (`portal_self.py:80`) reads the linked `Customer` under that company's RLS. `PortalAccount`/`PortalUser` defaulted to the platform company, the `Customer` is in POVU-KE, so every call answered 409 "not linked to an active customer". The 404 the row expects was never reached. | `seed_portal()` updates `portal_accounts` and `portal_users` into POVU-KE. This probably also explains portal ALLOW rows that passed only because they tolerate 4xx; check on rerun. |
| 48 + 42 + 24 + 18 + 12 | foreign realm route rendered (`/supplier`, `/portal?tab=...`) | b | These are `action_denied` rows (place order, reorder, submit claim, acknowledge PO, propose ETA, upload). Their `route` is the page that HOLDS the control. The driver treated them as "foreign realm routes" and failed because the (correct) page rendered. | `partnerRow()` handles `type=action_denied`: opens the page (and tab), checks the control is absent or disabled (portal labels from `portal.json` via `ptr()`, supplier labels are English-only). Supplier ack/ETA controls exist only with a PO opened; absence is checked on the list view (weak, noted). |
| 30 | foreign realm route rendered `/supplier?tab=payments` | b | The Payments branch tested `row.type === "route"`; the rows are `denied`. They fell to the generic branch. | Branch no longer checks `type`. |
| 17 | FAIL with empty reason, P05 `check_in/shelf_check/take_order/collect_at_stop` | b | Fleet driver DENY check failed on any `button[aria-expanded]`; the driver's trip list has expandable rows. | DENY now checks that the "My route" label and `[role=tab]` stop modes are absent (`fieldRow`). |
| 14 | `GET /crm/lead-forms` 403 (brand_manager, digital_marketing_manager; `nav:crm`, `#landing`) | a | `crm/landing/page.tsx:24` called an endpoint that needs `crm.view`/`crm.view_all` (`crm_pipeline.py:765`) from a tab opened by `marketing.view`. | Call only when `hasExactPermission` of one of the two. |
| 14 | `GET /chatter/stats` 403 + uncaught (ceo, coo, payroll_officer) | a | Tab opens on `hr.view`; `/chatter/stats` takes `users.view`/`roles.view`/`roles.edit` (`chatter.py:30`). `Promise.all` also dropped the feed and left an unhandled rejection. | `chatter/page.tsx`: stats only with one of those rights, catch, "No data yet." instead of an endless "Loading…". |
| 6 + 3 + 3 (+ ~15 tab cells) | `crm-engagement`, `email-campaigns`, `email-campaigns/segments` 403 | a | Tabs `engagement` and `email-campaigns` were opened by `marketing.view|crm.view_all`; backend takes `crm.view`/`crm.view_all` (`crm_engagement.py:17`, `crm_pipeline.py:1265`). | `crm/page.tsx:228,230` tab permission `crm.view|crm.view_all`. **Product decision**: marketing-only roles (brand_manager, digital_marketing_manager) lose these two CRM tabs; the alternative is to grant them `crm.view` in `seed.py`. I did not widen backend rights. |
| 36 | `/analytics/{finance,inventory,procurement,production,sales}` 403 (read_only_auditor, company_admin, scoped_finance_manager) | a | `require_permission` accepts the code or `_all` only (`access_control.py:156`); the frontend `hasPermission` also accepts `_own_scope`, so scoped roles opened the page and the data calls 403'd. Same for `qms/calibration` (2 cells). | Generator `EXACT_PAGES` makes the generated `RouteGuard` entry exact for 5 report pages + `qms/calibration` (`routeGuards.generated.ts` regenerated) and the matrix expectation exact. |
| 27 | `shop-floor/live-queue`, `machine-ops/operators`, `machine-ops/machines` 403 (read_only_auditor, shop_floor_operator) | a | The Terminal tab is shown to line-scoped roles (`shop-floor/page.tsx:194`) but the terminal fetched the aggregate queue and the machine/operator lists, which need `production.view` (`shop_floor.py:40`, `machine_operator.py:41`). The `#overview/#queue/#downtime/#handover` rows are the same load: those tabs are hidden for scoped roles and fall back to Terminal. | `shop-floor/terminal/page.tsx`: queue only with `production.view` or a chosen line; operators/machines only with `production.view`. |
| 6 | P05 `nav:my-hr` renders data (DENY) and menu "extra /dashboard/ess" | c | The seed links an `Employee` to the fleet-driver login, so `/auth/me` correctly reports `my_hr=true`. The matrix assumed no employee link. | Generator: fleet_driver flags `field_app` + `my_hr`. |
| 4 | global:menu "missing ..." (P09, P10, P12; all entries) | b | Sidebar read before `/auth/me` built it. | Wait for the first sidebar link (attached) first. |
| 1 | P07 `ext:field:tab:route` "only tab" | b | Same load race. | `decided()` before reading tabs. |

## BLOCKED groups (5,765)

| Count | Reason | Cat | Note |
|---|---|---|---|
| 543 | login failed: 2FA code refused (owner 451, admin 57, company_admin 31, scoped_finance 4) | b | One persona's 6 jobs share a TOTP secret; the server accepts a code once and the old loop had 4 attempts. Fix: per-secret queue + own 30 s window per job, 6 attempts (`TOTP_QUEUE`, `TOTP_LAST`). The queue is per process: do not run two driver processes on the same persona. The 2FA challenge session must live >3 min (not checked). |
| 2,455 | no ALLOW run has shown this label yet | b (cascade) | The owner/admin ALLOW runs were the ones that failed 2FA, so no sighting was recorded in `_actions_seen.json`. Rerun owner first; most should resolve. |
| 1,410 | no label or data-testid next to the guard | c (accepted) | Listed in MATRIX.md "action guards without label" (25 distinct guard sites after regeneration). Not fixed: needs `data-testid` on each control; walk by hand. |
| 1,090 | label not found on the screen | residual | ALLOW action control not visible: behind a dialog/row selection, data-dependent (`m52-*` testids, "History" buttons, empty lists). Not classified per control. |
| 114 | needs seeded stop/trip data and a submit | residual | By design (never auto-submitted). |
| 96 | no route stop (seed route empty) | d | Fixed by the field seed fix. |
| 18 | impersonation target not found through /users | b | `limit=200` list; now `?search=m52_field_rep_foot`. |
| 12 | portal-session pages for public personas | design | Covered by portal personas. |
| 2 + 1 | no language switcher / disabled | residual | |

## Changed files

Backend/seed/matrix: `backend/scripts/seed_personas.py`, `backend/scripts/persona_matrix.py`.
Regenerated by the generator: `coordination/milestones/M52/personas/matrix.json` (statuses reset; `results/` untouched), `MATRIX.md`, `frontend/src/lib/routeGuards.generated.ts`.
Driver: `frontend/e2e/persona-matrix.mjs`.
App: `frontend/src/app/dashboard/chatter/page.tsx`, `crm/landing/page.tsx`, `crm/page.tsx`, `shop-floor/terminal/page.tsx`, and 12 marketing pages (`ads`, `ads/[id]`, `brand-spend`, `brand-spend/[id]`, `ecommerce/stores`, `influencers`, `influencers/[id]`, `social-media`, `social-media/[id]`, `surveys`, `trade-spend`, `trade-spend/[id]`).
Static checks: `python -m compileall` on both scripts, `node --check` on the driver, `npx tsc --noEmit`, `npx eslint --quiet` on the 16 touched TS files, `npm run test:i18n` (5/5): all clean. No new UI strings (existing `tx()` entries reused).

## Rerun

The seed changes apply to the persona DB, so re-seed first (from `backend/`, same env as before). On a DB that already holds the old rows the seed finds them only if its role bypasses RLS (a superuser does; a non-superuser would insert duplicates in the platform company, then the UPDATE would hit the per-company unique keys): prefer a fresh disposable DB.

```
cd backend && python scripts/seed_personas.py && cd ..
# owner and admin first: they record the ALLOW sightings that DENY action rows need
node frontend/e2e/persona-matrix.mjs --retry --workers 3 --persona S.owner,S.admin,S.company_admin,S.scoped_finance_manager
node frontend/e2e/persona-matrix.mjs --retry --workers 3 --persona M52.S02.T045.P01,M52.S02.T045.P02,M52.S02.T045.P03,M52.S02.T045.P04,M52.S02.T045.P05,M52.S02.T045.P06,M52.S02.T045.P07,M52.S02.T045.P08,M52.S02.T045.P09,M52.S02.T045.P10,M52.S02.T045.P12,M52.S02.T045.P14,M52.S02.T045.P18,M52.S02.T045.P19,M52.S02.T045.P20,M52.S02.T045.P21,M52.S02.T045.P22,M52.S02.T045.P23,M52.S02.T045.P24,M52.S02.T045.P25,M52.S02.T045.P26,M52.S02.T045.P27,M52.S02.T045.P28,M52.S02.T045.P30,M52.S02.T045.P31,M52.S02.T045.P32,M52.S02.T045.P33,M52.S02.T045.P34,M52.S02.T045.P35,M52.S02.T045.P36
node frontend/e2e/persona-matrix.mjs --retry --workers 3 --persona S.ceo,S.coo,S.cto,S.cfo,S.cmo,S.brand_manager,S.digital_marketing_manager,S.marketing_manager,S.trade_marketing_manager,S.field_marketing_agent,S.read_only_auditor,S.shop_floor_operator,S.payroll_officer,S.data_manager,S.factory_manager,S.procurement_manager,S.procurement_officer,S.production_manager,S.production_supervisor,S.quality_manager,S.warehouse_manager,S.finance_manager
```

(Use the same environment variables as `run_stack.md`. `--retry` redoes every cell that is not PASS or ACTION_VISIBLE_ONLY, which is also right for cells whose matrix expectation changed. The matrix was regenerated, so merge back with `--merge-matrix` at the end as before.)

## Left, with reasons

- 1,410 + 1,090 BLOCKED action rows (no label / not on screen): need per-control `data-testid`s or seeded data; owner decision whether to cover by hand.
- Supplier ack/ETA DENY check only proves absence on the PO list (the controls exist only inside an opened PO).
- Marketing-only roles lose the CRM Campaigns/Engagement tabs (decision above).
- The seed company fix assumes the seed DB role bypasses RLS; the pattern (tenant tables without a `company_id` attribute on the model) may also affect other `seed_data_fixtures` records (BOM, documents, ...), which the persona sessions already resolved, so they were not changed.
- Nothing was run: every fix above is unverified until the rerun.
