# Persona matrix: BLOCKED cells (G31, 2026-11-30)

Start: audit after G30 (`../rerun_visible_only/audit_after_3.log`): PASS 62005, BLOCKED 2925, ACTION_VISIBLE_ONLY 74, FAIL 0.

Diagnosis: a read-only review of the 90 blocked (row, hint) pairs against the source (classes SEED / DRIVER / PRODUCT / EXPECTED).
Largest causes: action rows on detail pages opened the literal `/…/[id]` URL ("not found"), many hints were pending texts or
headings, plain-button tab bars were never opened, and the seed had no record in the state that shows the control.

Driver (`frontend/e2e/persona-matrix.mjs`):
* Action rows on `[id]` pages open a real record (seeded id in `_ids.json`, else the first one an ALLOW persona finds in its list).
  A DENY row without a real record is BLOCKED: absence on a "not found" page proves nothing.
* Labels are searched inside `main` only (the sidebar text could match: likely false PASS cells on "not found" pages).
* Revealing a hidden control reads only: writes are aborted while rows, panels and tabs are opened; plain-button tab bars are tried too,
  and a click that leaves the page goes back.
* Field `act:mpesa_stk`: the STK button is part of the collection form (route stop and collect tab), so the row is expected for
  reps and collectors (was: moto riders only; `persona_matrix.py`). DENY asserted by the route/collect tabs being absent.
* Portal `act:reorder` / `act:pay_mpesa` DENY: the order is opened first (both buttons live inside an opened order).
* Impersonation: `/api/v1/users/` (trailing slash; the redirect went to another host and lost the session).

Matrix generator (`backend/scripts/persona_matrix.py`): a hint is the first label that names a control (not a pending text such as
"Running AI…", not a heading, label, paragraph or placeholder).

Seed (`backend/scripts/seed_personas.py`): owner, admin, company admin and support admin are company ADMINs (they saw an empty users
list); g31_* steps add a BOM line, an AI recommendation, a conversion profile, a substitution group/substitute/pending request, a fixed
DRAFT recipe with an item and a step, NPD IDEA gates and checklists, a CALCULATED payroll run, PENDING trade/brand spend and campaign,
a calibration instrument, a consumer complaint, an asset, a PM plan and predictions, a proposed posting rule, an editable system config,
an international shipment with an arrival notice, an open WhatsApp conversation and a stock row in the main warehouse with adjust and
transfer allowed in the warehouse scope (delete stays off: flow VO-MV@warehouse_operator proves that refusal).

Incident: the parallel M57 agent wrote its own `stack_env.sh` over this stack's (shared scratch folder); the persona password and the
app role password were reset on the disposable stack and the environment moved to `m52_stack_env.sh`. Nothing outside the disposable
stack was touched.

## Results (2026-12-01)

Audit (`audit_final.log`, after `--prune` of 408 result keys whose matrix row no longer exists: the movement Delete guard became the
backend-computed Reverse of M57.S01.T009): PASS 62005 -> 63196, BLOCKED 2925 -> 1670, ACTION_VISIBLE_ONLY 74 -> 66, FAIL 0, login failures 0.
The 66 left are by design or kept unclicked on purpose: 24 portal M-Pesa repeat refusals, 24 live CBK fetch, 18 irreversible posting-rule proposals.

Flows added or extended (all PASS, en/sw/tr x desktop/mobile, logs flows_1..4.log): VO-RI recipe item remove, VO-RO recipe obsolete,
VO-BA BOM archive, VO-BAI BOM AI run, VO-MP maintenance predictions, VO-TS/VO-BS trade/brand spend approve, VO-IL influencer campaign link,
VO-PRC/VO-PRA payroll run calculate/approve, VO-MV rewritten for the immutable ledger (reverse posts a linked reversal; the operator is not
offered Reverse), VO-IN/VO-NPD/VO-RA/VO-MP/VO-BAI extended to every persona that sees the control. Cells of flows or persona variants no longer
defined are dropped when the actions results are merged.

Product defects found and fixed here: no confirmation before recipe obsolete, recipe item/step removal and BOM archive; influencer tabs showed
raw keys in every locale; trade/brand spend Approve was shown for the edit right while the API needs the approve right (marketing, brand and
trade managers got 403). Handed to M57 and fixed there (8a97d2ef): NPD project create answered 500 on a project-code collision; 31 reference
generators used small random ranges.

Remaining BLOCKED 1670: 792 DENY rows with no ALLOW sighting of the label yet (they follow the ALLOW rows), 758 labels not found (records in
other states, controls behind further clicks), 120 controls disabled until a form is filled, 48 runtime-expression guards, 42 guards without a
label, 36 field van DENY rows and 6 van ALLOW rows (van load/sell flow not scripted), 12 public pages that need a portal session.

Tests: backend no-DB suite 2359 passed / 0 failed (nodb_suite.log, on the code merged with M57 up to 54d6bd7); frontend next build exit 0,
eslint 0 errors on the changed files, i18n 5/5; stack DB migrated to 20261208_0099 before the runs.

## Step 2 (2026-12-03, after rebase onto M57 47b2f3dd)

Audit (`audit_step2g.log`, after `--prune`): PASS 64933, BLOCKED 1445, ACTION_VISIBLE_ONLY 66 (unchanged, by design), FAIL 0, login
failures 0; 66474 applicable cells, 30 without result (pre-existing: POS till session/sell, ESS leave/request and add-in authorize rows of
the special personas P08/P09/P17 have no driver handler yet; the same 30 were open at 47b2f3dd). Runs: `run_11_after_rebase.log` (73 staff
personas, retry), `run_12_fixes.log`, `run_13_special.log` (actions, all flows), `flows_10..15*.log`.

Product defects found by the rebased matrix and fixed here (both from M57 screens):
- `/dashboard/security/ecosystem-sync`: every `users.view` holder without `products.view` got a 403 from the pending-proposals list. The
  list and its section now load only for `products.view` (the right the API asks for).
- `/dashboard/quality/packaging-specs`: the page guard admits own-scope quality readers (read_only_auditor) but the three read endpoints
  asked for plain `quality.view` and answered 403. Reads now use the quality module guard (view, view_all, view_own_scope); writes unchanged.
  Test `backend/tests/test_m52_packaging_specs_read_scope.py` (fails without the fix, passes with it).

Test-harness fixes: flow setups also run the extra steps (VO-TS trade-spend fixture: the legacy register takes no new entries since M57 E8,
`backend/scripts/m52_fixture_trade_spend.py` inserts one pending entry per cell); the driver-trip reset dates the trip today (the driver app
lists recent trips only); HR-1 waits for the run page before Calculate; payroll periods drawn from a wider year range (409 period clashes);
testid clicks wait 15 s. Trade-spend detail page: legacy Edit/Delete removed with a read-only notice pointing to TPM.

Tests: backend no-DB suite 2408 passed / 995 skipped / 0 failed; frontend `tsc --noEmit` exit 0, eslint 0 errors on changed files, next
build exit 0. Stack DB migrated to head before the runs.

Remaining BLOCKED 1445: 618 DENY rows with no ALLOW sighting yet, labels not found after opening rows (maintenance create, quality gate
configure, logistics, e-sign request/cancel, NPD edit), 48 runtime-expression guards, 42 disabled until a form is filled, van flow.

## Step 3a (2026-12-03): the 30 cells without a result

Driver handlers added (`frontend/e2e/persona-matrix.mjs`): P17 add-in `route:authorize` (consent page, Allow, one-time code shown), P09 ESS `act:apply_leave` and
`act:submit_request` (form, submit, success message and the new row in the list), P08 POS `act:open_session` and `act:sell_and_close` (open a register, sell
one product for cash, close it again: the till is left closed so reruns work; run P08 with `--workers 1`, one user has one till).
Product defect fixed: both ESS pages (`/dashboard/ess/leave`, `/dashboard/ess/requests`) had no error handling in `handleCreate`, so a refused request (for example
"You already have a leave request for these dates.") showed nothing. They now show the backend message in a red alert.
Result (`audit_step3a.log`, `run_14_special.log`, `run_14_ess.log`): all 30 cells PASS en/sw/tr x desktop/mobile; audit PASS 64963, BLOCKED 1445, ACTION_VISIBLE_ONLY 66, FAIL 0, without result 0.
Checks: frontend `tsc --noEmit` and eslint on both pages clean; no-DB backend suite 2413 passed, 996 skipped, 0 failed (no backend change in this step).

## Step 3b (2026-12-04): reducing BLOCKED cells caused by driver or seed

Driver (`frontend/e2e/persona-matrix.mjs`): `--screen` takes a comma list; every reveal attempt reloads the page first; the tab-bar loop covers 16 buttons and reloads if a
dialog was left open; a last attempt clicks a row's own View/Details/Open button; `ROW_OPEN` gained `select` (pick a status filter), IoT ingest/threshold, predictive
maintenance REVIEWED and packaging-spec card clicks; new `CHECK` for `expr:lifecyclePermission` (derives the next-step button from the persona's `bom.edit` row).
Product defect fixed: the BOM next-step button label was not translated (`tx(nextAction)`).
Generator hints: `data-testid="m52-..."` added to the guarded containers (e-sign view/admin, ecosystem-access create form, ecosystem-sync proposals, conversion audit,
BOM archive/delete, NPD edit/pilot/advance, recipe obsolete/delete/approve, packaging-spec create/approve, IoT ingest/configure, quality gate configure, inventory transfer). Matrix regenerated: 66516 applicable cells (+42 for ecosystem-sync `products.view`).
Seed (`backend/scripts/seed_personas.py`, idempotent, run twice): predictive-maintenance rows without a Machine row (OPEN and REVIEWED), the proposed posting rule is a real catalog
event, and `g31_imports` (FormuLab release with DRAFT recipe, PackLab packaging spec DRAFT with one designed dimension, two service accounts).
Runs: `run_16..18_allow` (en/desktop on the touched screens), `run_20_new` (en/desktop) and `run_21_new_all` (all locales, desktop and mobile) for the packaging-spec, formula-release and
ecosystem-sync screens: 178 PASS, 0 BLOCKED. `run_19_full` (all screens, all locales) was stopped on purpose: about 3 jobs per 10 minutes, 270 jobs; its 6 finished jobs are logged.
Audit (`audit_step3b.log`): applicable 66516, with result 66516, without result 0, PASS 65391, BLOCKED 1027, ACTION_VISIBLE_ONLY 98, FAIL 0.

Remaining BLOCKED 1027 (38 distinct rows) and why:
- Fixed on en/desktop but not re-run in sw/tr/mobile (the full pass was cut for time): `bom.edit`, `lifecyclePermission`, `npd.advance/pilot/edit`, `bom.archive/delete`, `recipe.obsolete/delete`,
  `maintenance.create/review_prediction`, `iot.ingest/configure`, `users.edit`, `audit.view`, `finance.approve`. A `--retry` over those screens finishes them (about 15 min per persona job).
- By design or seed that needs more than a fixture: `inventory.delete` (owner/COO hold no warehouse delete scope, flow VO-MV proves the refusal), `inventory.transfer_all`, e-sign request/cancel/admin/view on quotes and
  documents (need provider envelopes), logistics arrivals view/create (need a shipment with local costs), `van_stock` (van load/sell flow not scripted, 42 cells), `/portal` and `/kb/members` (portal session, 12 cells),
  `my-hr hr.view`, `quality.view_all|gate_configure` (hint is text, not a testid), `procurement#suppliers quality.view`, `substitutes quality.approve` (disabled until a reason is typed).

## Step 3c (2026-12-04): fixed rows re-run in sw/tr and on mobile

Stack: m52_walk upgraded to alembic 20261230_0121, `erp_app` role re-ensured, backend restarted, frontend rebuilt (`.next-m52walk`) from HEAD.
Command (frontend/): `node e2e/persona-matrix.mjs --persona all --locale en,sw,tr --viewport desktop,mobile --retry --workers 3 --screen "::bom.edit,::expr:lifecyclePermission,::npd.advance,::npd.pilot,::npd.edit,::bom.archive,::bom.delete,::recipe.obsolete,::recipe.delete,::maintenance.create,::maintenance.review_prediction,::iot.ingest,::iot.configure,::users.edit,::audit.view,::finance.approve"`
Log: `run_22_retry_locales.log` (340 cells: PASS 299, ACTION_VISIBLE_ONLY 28, BLOCKED 13; one S.owner en/mobile 2FA refusal was re-run alone, PASS). Audit: `audit_step3c.log`.
Audit result: applicable 66516, with result 66516, without result 0, PASS 65691, BLOCKED 699, ACTION_VISIBLE_ONLY 126, FAIL 0 (before: BLOCKED 1027, PASS 65391, ACTION_VISIBLE_ONLY 98).

Newly classified by design (12 cells, not a defect): `maintenance#predictive` `maintenance.create` for S.maintenance_technician and `maintenance.review_prediction` for S.factory_manager.
The "create work order" button sits inside nested guards that need BOTH `maintenance.review_prediction` and `maintenance.create`; each of these personas holds only one, so the button is never shown to them.

All 699 remaining BLOCKED cells are the by-design list of step 3b: `inventory.delete` (18), `inventory.transfer_all` (128), e-sign request/cancel/view/admin on quotes and documents (need provider envelopes),
logistics arrivals/shipments create and view, `van_stock` (42), `/portal` and `/kb/members` (12), `my-hr hr.view` (12), `quality.view_all` on quality and gates (text hint, not a testid),
`procurement#suppliers quality.view` (6), `substitutes quality.approve` (5), `integrations.provider_keys` (2), `campaigns.approve` (1), plus the 12 nested-guard cells above.

## Step 3d (2026-12-05): DENY cells re-run after their ALLOW label was recorded

Cause: DENY cells only count as proven when an ALLOW persona has already shown the same control (`results/_actions_seen.json`); the
`inventory.transfer_all` and quote e-sign DENY cells had run before their ALLOW runs, so they stayed BLOCKED.
Command (frontend/, via `g32_run2.sh` env): the 33 personas with such cells, `--screen "nav:inventory::inventory.transfer_all,nav:sales#quotes::esign."`,
en/sw/tr x desktop/mobile, `--retry`. Log `run_23_deny_retry.log`: PASS 386, BLOCKED 36. Audit `audit_step3d.log`: applicable 66516, with result 66516,
without result 0, PASS 66077, BLOCKED 313, ACTION_VISIBLE_ONLY 126, FAIL 0 (before: BLOCKED 699, PASS 65691).

Remaining 313 BLOCKED (by row): van_stock DENY rows proven by the absent tab (42); logistics arrivals view/create and shipments create need a shipment with
local costs in the seed (68); e-sign request/cancel/admin on quotes and documents need an approved document snapshot or are configured on Documents > E-sign
(the admin control lives there: 42 PASS) (109); `inventory.delete` (18, no warehouse delete scope by design, flow VO-MV proves the refusal);
quality gate container hint on quality and gates (32); `my-hr hr.view` (12); `/portal`, `/kb/members` (12, portal personas cover them);
maintenance nested guard (12, by design, step 3c); supplier quality section (6); substitutes approve (5, disabled until a reason is typed);
provider keys (2); campaign approve (1). None is a FAIL; the seed-dependent ones need `backend/scripts/seed_personas.py` records (shipment with local costs,
approved quote snapshot), which is left unchanged here.

## Step 3e (van_stock DENY via the van-sales POS), 2026-12-05

The 42 van_stock DENY cells are now checked directly: a DENY persona opening `/dashboard/van-sales/pos` must be redirected or shown
the access denial (`frontend/e2e/persona-matrix.mjs`, `act:van_stock` DENY branch). `run_24_van_deny.log`: 6 personas x 3 locales x
2 viewports = 36 PASS (P01, P02, P04-P07); re-run with `--force` after tightening the check so a redirect alone does not count: the denial must show. The 6 cells of P03 (ALLOW, flow not scripted) stay BLOCKED. `audit_step3e.log`:
PASS 66113, BLOCKED 277, ACTION_VISIBLE_ONLY 126, FAIL 0.

## Step 3f (My HR "AI Insights" DENY via the guarded page), 2026-12-05

No persona with `hr.view` may open My HR, so the label can never be seen by an ALLOW run. The DENY row is now checked on the guarded
page itself: no "AI Insights" link on `/dashboard/ess`, and `/dashboard/ess/ai` shows the access denial (`persona-matrix.mjs`,
`nav:my-hr|AI Insights`). `run_25_myhr_deny.log`: P05 and P09 x 3 locales x 2 viewports = 12 PASS. `audit_step3f.log`:
PASS 66125, BLOCKED 265, ACTION_VISIBLE_ONLY 126, FAIL 0.

## Step 3g (logistics arrivals and shipments cells reached by the driver), 2026-12-05

The 68 logistics cells were not a seed gap: the controls exist for the seeded shipment M52-ISHP-0001 (no clearance record), the driver just never reached them.
`persona-matrix.mjs` ROW_OPEN gained `pickFirst` (select the first shipment in `#arrival-shipment-selector`) and three rows: arrivals `logistics.view`
(then the "Local Costs & Payments" tab), arrivals `logistics.create` (the "Open Clearance" button is in the "Customs Clearance (KRA)" tab), shipments
`logistics.create` (click the row's "View POs & containers", translated per locale; the old reveal loop matched only English `^View`, so sw/tr and mobile failed).
No app change, no seed change. Stack: m52_walk upgraded to alembic 20261231_0140, personas re-seeded, `erp_app` role re-ensured, backend restarted.
Command (frontend/): `node e2e/persona-matrix.mjs --persona owner,coo,ceo,cto,data_manager,logistics_officer --locale en,sw,tr --viewport desktop,mobile --retry --workers 3 --no-shots --screen "nav:logistics#arrivals::logistics.view,nav:logistics#arrivals::logistics.create,nav:logistics#shipments::logistics.create"`.
Log `run_26_logistics.log` (the first attempt was cut by a laptop shutdown; the log is of the rerun, which finished PASS 46, BLOCKED 1, then S.owner en/desktop arrivals view re-run alone: PASS).
All 68 cells PASS. `audit_step3g.log`: PASS 66193, BLOCKED 197, ACTION_VISIBLE_ONLY 126, FAIL 0 (before: PASS 66125, BLOCKED 265), without result 0.

## Step 3h (one retry pass over every remaining BLOCKED cell), 2026-12-05

`--retry`, all locales and viewports, `--workers 3`, `--no-shots`, over the 16 personas that held BLOCKED cells (`run_27_retry_blocked.log`: PASS 69, BLOCKED 128).
The 69 that passed were flaky (slow first load, quality-gate and similar rows). `audit_step3h.log`: PASS 66262, BLOCKED 128, ACTION_VISIBLE_ONLY 126, FAIL 0,
without result 0 (before: PASS 66193, BLOCKED 197). No driver change in this step.

Remaining 128 by reason:
- By design (not a defect): `inventory.delete` 18 (no warehouse delete scope, flow VO-MV proves the refusal); maintenance create 6 + review_prediction 6 (nested guard needs both rights, step 3c);
  `/portal` 6 and `/kb/members` 6 (need a portal session, covered by the portal personas); van_stock P03 6 (ALLOW, van load/sell flow not scripted).
- Need provider or seed state: e-sign cancel/request on documents 36 and on quotes 24, e-sign admin on quotes 12 (need provider envelopes or an approved quote snapshot; the admin control lives on Documents > E-sign);
  `quality.approve` on substitutes 1 (disabled until a reason is typed and a substitute is in review); `campaigns.approve` 1 (needs a campaign in a state that shows Approve);
  supplier `quality.view|quality.view_all` section 6 (needs a supplier record with quality data).
- Real driver gaps that are a small ROW_OPEN entry: none found; each remaining group needs seed data or a provider simulator, not a click path.

## Step 3i (e-sign and seed-state cells), 2026-12-05

Cause found by opening the screens: the quote e-sign panel was on screen but its Send button was disabled (no provider ready, no provider ticked, no signer), and no open envelope existed for Cancel.
Seed (`backend/scripts/seed_personas.py`, step `g32_esign`, idempotent): simulated DocuSign config (local host 127.0.0.1:9450, synthetic key and secrets, nothing is ever sent), SENT quotation
M52-Q-0003 with one POVU line, and one open SENT envelope `m52-sim-envelope-1` for it. Driver (`persona-matrix.mjs`, ROW_OPEN `check` and `fills`, run after the clicks): quotes `esign.request` ticks the
provider radio and types a signer on M52-Q-0001; quotes `esign.cancel` opens M52-Q-0003 and types the cancel reason; documents `esign.cancel` types the reason (its input sat beyond the 12 inputs of the generic fill);
supplier `quality.view|quality.view_all` first clicks the row's CAPA button; `campaigns.approve` cleared in the retry.
Runs: `run_28_esign_seed.log` (ALLOW personas, PASS 23, BLOCKED 37, ACTION_VISIBLE_ONLY 17) and `run_29_deny_retry.log` (second pass once ALLOW sightings were recorded, PASS 1, BLOCKED 84).
`audit_step3i.log`: PASS 66288, BLOCKED 84, ACTION_VISIBLE_ONLY 144, FAIL 0, without result 0 (before: PASS 66262, BLOCKED 128, ACTION_VISIBLE_ONLY 126). Documents e-sign cancel is ACTION_VISIBLE_ONLY (destructive label, not clicked).

Remaining 84 by reason:
- By design, the control is not on that screen: quotes `esign.admin` 12 (ProviderConfig lives on Documents > E-sign, where `esign.admin` PASSES), documents `esign.request` 18 (the Providers tab lists envelopes and has no send form; send is in the quote Share dialog, where it PASSES).
- By design, as in step 3h: `inventory.delete` 18, maintenance create 6 and review_prediction 6 (nested guard), `/portal` 6 and `/kb/members` 6 (portal session), van_stock P03 6 (flow not scripted).
- Open, not investigated: supplier `quality.view|quality.view_all` 6, all S.read_only_auditor (every other persona passes); the CAPA section is not shown to the auditor on the suppliers screen.

## Step 3j (supplier CAPA cells for S.read_only_auditor), 2026-12-05

Investigated, no code change: the read-only auditor holds `quality.view_own_scope`, not `quality.view`/`quality.view_all`. The suppliers screen shows the CAPA button and section only for `quality.view|quality.view_all` (`procurement/suppliers/page.tsx` canViewCapa), and the API agrees: `GET /qms/corrective-actions` with a supplier filter needs `quality.view` or `quality.view_all` and otherwise returns only non-supplier CAPAs (`qms.py` list_corrective_actions). Screen and API are consistent; the matrix generator counted `view_own_scope` as holding `quality.view`, so these 6 cells expect ALLOW where the product correctly denies. Classified by design (expectation mismatch). All 84 remaining BLOCKED cells are now by design: none is a product defect or a driver gap.
