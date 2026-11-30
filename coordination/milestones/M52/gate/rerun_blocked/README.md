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
