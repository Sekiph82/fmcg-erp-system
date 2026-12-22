# M52 closure gate 28 (persona walk) at 326bd590 (code 60639749), with follow-ups 12 and 13 to 7f00aaff (2026-12-22)

Same script and stack as `closure_279593b9/README.md` (`gate/scripts/m52_closure_gate.sh`; disposable `m52_walk` on
`m49-gate-pg` 127.0.0.1:25432, recreated from `m58d_tmpl` at the start of the gate; disposable Redis; synthetic POVU data;
`PROVIDER_EGRESS=local`; never the dev DB/Redis or the `fmcg-erp-system-*` / `povu-*` containers). The candidate 326bd590 is
the evidence commit on top of code 60639749 (the Nairobi route-day fix found by the gate-28 DB suite); every result file was
rewritten by this run.

Logs: `gate.log` (the full gate, 01:40..20:06), `followup_gate.log` (follow-ups 12 and 13 on the same walk database, each between
its `candidate <sha> tree_dirty=[]` and `end tree_dirty=[] <sha>` lines). Follow-up scripts: `followup12.sh`, `followup13.sh`.
The DB suite, no-DB suite and frontend checks of this gate are in `../evidence_20261222/db_full_g28/`.

## Final state

| Part | Result | Code of the last run |
|---|---|---|
| Persona matrix (screens x controls x persona x en/sw/tr x desktop/mobile) | **73950 / 73950 PASS** (73948 + the 2 retried rows) | 326bd590 |
| Social / ads / audience matrix | **3270 / 3270 PASS** (`personas/SOCIAL_ADS_MATRIX.json`), social/ads a11y **204 PASS** | social, dmm, ads at 7f00aaff; ads-formats and studio in follow-up 12 (candidate f331ec58; HEAD moved to d31fef9a during that run, a driver-only commit, so those cells are tied to the run window, not one SHA); audience and ads-tier at 326bd590 |
| Scripted action flows (en/sw/tr x desktop/mobile) | **1494 / 1494 PASS** | 326bd590; COM-1 (6 cells) and delegated AD/AU/SO at 7f00aaff |
| Accessibility (axe + contrast) | **1530 / 1530 PASS** | 326bd590; COM-1 (6 cells x personas) at 7f00aaff |
| Layout at 390 px | **702 pages, 0 offending** (`gate/layout/LAYOUT_390.json`) | 326bd590 |
| DB suite / no-DB / frontend | 417 files: 415 PASS + 2 fixed (7/7 covering files PASS at 60639749); no-DB 2835 passed; tsc 0, eslint 0 errors | see `evidence_20261222/db_full_g28/README.md` |

Every start and end line is `tree_dirty=[]`. Action, a11y and `_flows.json` cells carry `tree_dirty=false`; persona and social/ads
cells carry no tree field (persona cells carry `code_sha`), so their code state is the clean start/end lines of the run they fall in.

## Runs

| Run | Candidate | What ran | Result |
|---|---|---|---|
| Gate | 326bd590 | everything | matrix 73948 PASS + 2 FAIL (retry 2 PASS); actions 1494 PASS; a11y 1529 + 1 FAIL (COM-1 mobile.sw); layout 0; social/ads 2598 PASS, 342 BLOCKED, 312 PENDING, 18 FAIL |
| Follow-up 12 | f331ec58 (end d31fef9a) | social, dmm, ads, ads-formats, studio; COM-1 actions + a11y forced; delegated actions | social driver stopped on a held file; social/ads 2606 PASS, 339 BLOCKED, 307 PENDING, 18 FAIL; COM-1 1 FAIL each in actions and a11y |
| Follow-up 13 | 7f00aaff | social, dmm, ads; COM-1 actions + a11y forced; delegated actions | **social/ads 3270 / 3270, actions 1494 / 1494, a11y 1530 / 1530** |

## What the follow-ups fixed (cause, then the change)

- **342 BLOCKED / 312 PENDING / 6 FAIL in social (403 on the persona company)**: since re-score 27 item 2 the persona company is
  no longer the default company, and the walk's social phase overlaid the simulator credentials only onto the default company.
  The web, ads, audience and social phases now apply the simulator keys per company (`scripts/m52_walk_sims.py`, f331ec58).
- **Social driver stopped in follow-up 12** (`errno -4094` opening `social-enswtr-desktopmobile.json`, Windows held the file):
  the social/ads driver writes its result and a11y files with up to 20 retries (`social-ads-matrix.mjs`, d31fef9a).
- **12 FAIL, Meta / LinkedIn `reporting_sync_shown`**: the ads simulator answered insights for the fixed day 2026-11-21, which fell
  out of the app's 30-day performance view on 2026-12-22, so no campaign showed (Google / TikTok would have followed a day later).
  Not a product defect. The simulator keeps the fixed days for the unit tests and reads `SIM_ADS_DAY1` when set; the gate script
  sets it to two days before the run (`tests/provider_sim/ads_app.py`, `m52_closure_gate.sh`, 7f00aaff). The 14 ads DB test files
  pass with the change (14/14 on disposable DBs from `m58d_tmpl`; no-DB 104 passed; logs in `../evidence_20261222/ads_sim_day/`).
- **COM-1 a11y FAIL in the gate, COM-1 actions + a11y FAIL in follow-up 12**: first, the step waited for the text "connected",
  which "Not connected" also contains, so it went on before the connection was stored; it now re-reads the connection list until
  the cell's mailbox address is there (f331ec58). Follow-up 12 then showed the second cause: the mail simulator's next mailbox
  address is one global value, and the owner and sales_manager cells ran in parallel workers, so one stored the other's address.
  COM-1 now takes the lock `google-mail-sim` and its cells run one at a time (7f00aaff).
- **2 matrix FAIL**: PASS on the gate's own retry, no change.

Changes after 60639749 are test drivers, the provider simulator, the walk helper and the gate script only (`frontend/e2e/*.mjs`,
`backend/tests/provider_sim/ads_app.py`, `backend/scripts/m52_walk_sims.py`, `m52_closure_gate.sh`); no product code changed, so
the frontend checks of 60639749 stand. The follow-ups ran on a fresh Next build of their own candidate.

## Corrections after re-score 28 (`../28_rescore_c8830fdb.json`)

- The table above first credited ads-formats and studio to 326bd590; their timestamps put them in follow-up 12 (fixed above).
- The evidence commit c8830fdb staged only tracked files, so 18 new thumbnails (M58-GATE@hr_manager, actions and a11y) were left
  out, and the COM-1 thumbnails were still those of the gate run (COM-1 mobile.sw a11y had none). `m52_shot_thumbs.py` was run
  again after follow-up 13 and its output committed: 4921 copies; every one of the 4518 screenshot references in `gate/a11y` and
  `gate/actions` has its thumbnail.
- Re-score 28 also found that rider performance counted fraud alerts by the UTC day; fixed in d37de154
  (`../evidence_20261222/rider_fraud_day/README.md`).
- `personas/matrix.json` was left all PENDING by the follow-ups' matrix regen (the results files were complete). The gate script now
  merges the results back after the regen in a follow-up (`scripts/m52_matrix_merge.py`); merged now: 73950 PASS, 792 NOT_APPLICABLE,
  the same as at b24beba8.
- The tree_dirty sentence above was corrected: persona and social/ads cells carry no tree field.
