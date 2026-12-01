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
