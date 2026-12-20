# M52 closure gate (persona walk) at c6dd04f7, with follow-ups 1..8 to 46dbf1a7 (2026-12-17..19)

Script `coordination/milestones/M52/gate/scripts/m52_closure_gate.sh` (walk stack: provider simulators, TLS media, CBK stand-in,
pdf-render sidecar, Mailpit, SAML IdP simulator, local Brand Vault, Next production build, disposable Redis, backend as the
non-superuser `erp_app` role with RLS on). Disposable database `m52_walk` on `m49-gate-pg` (127.0.0.1:25432) only; synthetic POVU
data; `PROVIDER_EGRESS=local`. Never the dev DB/Redis, never the `fmcg-erp-system-*` or `povu-*` containers.

Logs: `gate.log` (the full gate), `followup_gate.log` (follow-ups 1..8, each starts with `candidate <sha> tree_dirty=[...]` and ends
with `end tree_dirty=[...] <sha>`). Results live where the drivers write them: `personas/results/` (persona matrix, social/ads/
audience), `gate/actions/`, `gate/a11y/`, `gate/layout/`, `personas/SOCIAL_ADS_MATRIX.{json,md}`.

## Final state

| Part | Result | Code of the last run of each cell |
|---|---|---|
| Persona matrix (screens x controls x persona x en/sw/tr x desktop/mobile) | **73950 / 73950 PASS**; without result 0, orphan keys 0 (`personas/results/_audit` output in `followup_gate.log` line 225) | c6dd04f7 (full forced run, persona results deleted first) and the follow-ups for the cells they re-ran; the 276 cells of the recipe detail page and the portal reorder / M-Pesa and field start-trip actions were re-run forced in follow-up 8 (see below) |
| Social / ads / audience matrix | **3270 / 3270 PASS** (`SOCIAL_ADS_MATRIX.json`) | follow-ups 1..4 (every effective cell; none is left from the c6dd04f7 run) |
| Scripted action flows (en/sw/tr x desktop/mobile) | **1422 / 1422 PASS** + 10 DELEGATED (proved by the social/ads matrix) | 1410 at e2886ad9, HR-1 (6) at c9f0fdf7, AI-1 (6) at 1b652e29; every cell `tree_dirty=false` |
| Accessibility (axe + contrast, en/sw/tr, desktop/mobile) | **1458 / 1458 PASS** + 10 DELEGATED, en/sw/tr | en 474 at e2886ad9, HR-1/VO-PX (10) at c9f0fdf7, sw/tr and AI-1 (974) at 1b652e29; every cell `tree_dirty=false` |
| Layout at 390 px | **406 pages, 0 offending** (`gate/layout/LAYOUT_390.json`) | e2886ad9 |

## Runs

| Run | Candidate (tree clean at start and end) | What ran | Result |
|---|---|---|---|
| Gate | c6dd04f7 | everything; persona results deleted first | matrix PASS 73164, AVO 30, BLOCKED 420, FAIL 126; actions FAIL 120; a11y FAIL 16; layout 0 offending; social/ads PASS 2568, BLOCKED 342, PENDING 324, FAIL 36 |
| Follow-up 1 | 4e0c516a | cells of the screens/flows fixed in d9499673 and 4e0c516a (1374 matrix, 192 action/a11y cells dropped first), then every non-PASS cell twice, all social/ads/audience phases | matrix FAIL 12, BLOCKED 204, AVO 54; social/ads FAIL 27, BLOCKED 1, PENDING 2 |
| Follow-up 2 | a9c04147 | cells of the a9c04147 screens/flows (2256 matrix, 48 action/a11y dropped), non-PASS twice, facebook tr desktop, meta sw mobile, all audience | matrix AVO 38 only; social/ads FAIL 32 (all audience) |
| Follow-up 3 | 9398038c | non-PASS flows, new flows VO-PLV / VO-CLR, non-PASS matrix cells, all audience | **matrix 73950 PASS**; social/ads FAIL 24 (audience syncs of an earlier simulator run) |
| Follow-up 4 | db9c7a18 | all audience | **social/ads 3270 PASS** |
| Follow-up 5 | e2886ad9 | every action and en a11y cell forced, layout | actions 1421 PASS + 1 FAIL (HR-1 mobile.en), a11y 1341 PASS + 1 FAIL (VO-PX), layout 0 offending |
| Follow-up 6 | eea48a38, then c9f0fdf7 | HR-1 actions and HR-1/VO-PX a11y, forced | at eea48a38 HR-1 6 FAIL (end check of the new marker match); at c9f0fdf7 **actions 1422 PASS, a11y 1342 PASS** |
| Follow-up 7 | 1b652e29 | a11y sw/tr forced; AI-1 actions and a11y on the ads-phase backend | **a11y 1458 PASS, actions 1422 PASS** |
| Follow-up 8 | 46dbf1a7 | (re-score 26 findings) persona cells of `recipes/[id]` (and its subpages), portal reorder / M-Pesa, field start trip, forced; audit | **810 PASS; audit 73950 / 73950 PASS** |

The gate's end line shows dc0de549: baaab99f and dc0de549 (driver and walk-seed scripts only: `frontend/e2e/*.mjs`,
`backend/scripts/m52_*`, `persona_matrix.py`; no application code) were committed while the gate ran; the flows they add
(quote signer code, SDS review, Brand Vault sync) PASS in the final results. Every action/a11y cell was later re-run forced (follow-ups 5..7), so none keeps a gate-time stamp.

**The clean-tree lines of `gate.log` prove nothing.** At c6dd04f7 the script's `dirty()` ran git from a path MSYS did not convert and
failed (`fatal: not a git repository` right before each `tree_dirty=[]` line); fixed in 4e0c516a, and `followup_gate.log` has no such
line. The driver's own stamp in `gate.log` says `tree_dirty=true` at dc0de549: the d9499673 fixes were being written while the gate
ran. The backend and the Next build were started from the c6dd04f7 tree at the gate's start, but the persona cells the gate's retry
wrote last (portal reorder / M-Pesa, field start trip) and the recipe detail page (its `formulabChain.ts` changed in d9499673) were
re-run forced on clean code in follow-up 8. The 7 covering DB files ran again on the clean tree at 46dbf1a7: 7/7 PASS
(`postgate_fixes/db_clean_46dbf1a7/`, `code: 46dbf1a7... tree_dirty=False`).

Follow-up 2's end line shows `?? backend/scripts/m52_fixture_claim_flag.py`: the file was written while that run was going and is
used only from follow-up 3 on (VO-CLR); nothing in follow-up 2 loaded it.

## What the follow-ups fixed (cause, then the change)

- **403 on screens that offered more than the API allows** (d9499673): the frontend accepted `_own_scope` grants where the API
  requires the plain right. Claims flags, pilot limits/measurements/verdict and SDS review use `hasExactPermission`; the
  integration console reports `can_sync=false` for sync targets the user may not run.
- **M60 N3 default company** (4e0c516a): only the default company falls back to the `.env` provider settings; the personas'
  company was not the default, so social routes were MANUAL and ads/audience credentials empty. The walk seed makes the persona
  company the default.
- **M60 G1b connectors off by default** (4e0c516a): the seed turns Gmail and the cloud warehouse export on for the walk company
  (`connector_enabled.<PROVIDER>`); Google Calendar stays off so the "Turn on" control is proven.
- **Pilot detail for own-scope viewers** (a9c04147): limits and the order detail load only with plain `production.view`.
- **Seed records the screens need** (a9c04147): a consented won deal (conversion uploads), an open claim flag (Resolve).
- **Driver**: lot picked on the retest queue, Brand Vault "Connection" tab opened, numbered field labels translated,
  quote signer field awaited, new proof flows VO-RCN (reconciliation run), VO-PLV (pilot detail read), VO-CLR (claim resolve).
- **Audience simulator** (9398038c, db9c7a18): the walk never set conversion targets (earlier PASS came from rows left in an older
  database); simulator ids added. The simulators keep audiences in memory, so syncs of an earlier run point at objects that no
  longer exist and their delete answers "not found": the seed closes those test syncs, and the driver removes its own earlier syncs.
- **Gate script** (e2886ad9): action and a11y steps now run with `--force`; before, cells kept results stamped with older or
  dirty-tree code (1218 action and 1270 a11y cells), which follow-up 5 replaced.
- **HR-1 row marker** (eea48a38, c9f0fdf7): the random payroll year 8909 also matched an older run number PR-438909, so the flow opened
  another flow's approved run; the marker must now start a word. VO-PX a11y (follow-up 5) met a 409 "Payroll run for 2/2690 already
  exists": its random month/year matched a run of an earlier walk; the forced re-run passed.
- **Gate script** (1b652e29): a11y in en, sw and tr (it ran English only, so 852 sw/tr cells kept results of 8230a044 and 116 sw/tr
  cells had never run), and AI-1 (mock-provider notice) on the ads-phase backend, which the gate never ran.

## Backend, DB and frontend checks for this code

The full gate on frozen df4ea414 (2026-12-17, `coordination/milestones/M60/evidence/n_audit_20261217/n020_gate/`): DB suite 414 files
on `m74_tmpl` (ClamAV included): 413 PASS + 1 FAIL (`test_m51_s01_t010_storage`, S3 InvalidAccessKeyId after a moto restart, an
environment fault), the M51 files re-run at the same SHA 10/10 PASS, no-DB 2811 passed / 0 failed, frontend tsc/eslint/unit/build clean, CONNECT build clean,
migration parity clean. Application code changed since df4ea414 in 6 files (54 lines): `integrations.py`,
`integration_console_service.py`, and the claims, pilot and SDS pages plus `formulabChain.ts`. For that change
(`postgate_fixes/`): the 7 covering DB files on `m74_tmpl` all PASS, no-DB 2811 passed / 0 failed, frontend unit 42/42, tsc clean,
eslint clean, next build exit 0; those DB tests ran on the uncommitted change (their log lists it as dirty) before it was committed as
d9499673. At 46dbf1a7 (clean): `postgate_fixes/tsc_46dbf1a7.txt` exit 0 and `eslint_46dbf1a7.txt` (every frontend/src file changed since
df4ea414) exit 0. a9c04147 (pilot page): next build in follow-ups 2..8 exit 0.

## Open question for the owner (answered 2026-12-19)

A sync whose object was removed on the platform outside the ERP answered "not found" to delete and stayed. The owner decided that
"not found" counts as deleted. This is implemented in 9e87991e and the audience domain re-ran in follow-up 9b.

## Follow-ups 9a..9d (2026-12-19..20, re-score 26 gaps): same walk DB, which kept growing

| Run | Candidate | What ran | Result |
|---|---|---|---|
| 9a | b6e76dc6, then 55d5f33a | nine M60 action flows (M60-DN, KB, CP, HS, HA, IC, MP, DA, DC) en/sw/tr x desktop/mobile | at b6e76dc6: 10 FAIL (partial catalogue keys in HS/DC, DC delete control); at 55d5f33a **actions 1488 PASS** |
| 9b | 55d5f33a | a11y M60 forced; layout over every page and subpage; persona en-desktop forced with screenshots; every social/ads/audience domain with axe; AI-1; delegated; screenshot copies | a11y **1524 PASS**; layout **702 pages, 0 offending**; persona 73906 PASS, **32 FAIL, 12 BLOCKED**; social/ads 3138 PASS, **120 FAIL, 12 BLOCKED**; social a11y 201 PASS, **2 FAIL**; screenshot copies **did not run** |
| 9c | 42531141 | persona en-desktop non-PASS cells (twice); every social/ads/audience domain with axe; AI-1; delegated; copies | persona **73950 / 73950 PASS**; social/ads 3247 PASS, **16 FAIL, 7 BLOCKED**; social a11y **204 PASS**; actions 1488 PASS, a11y 1524 PASS; 5179 screenshot copies (31.6 MB) |
| 9d | 24a07e49 | social Instagram mobile, ads, ads-formats (full driver logs in `sa9d_*.log`) | social/ads 3253 PASS, **15 FAIL, 2 BLOCKED**; social a11y **247 PASS** |

Causes found and fixed:
- **9b: the social calendar list exhausted the DB pool** (42531141). Because the follow-ups reuse one walk DB, it held 814
  social posts. `GET /social/posts` ran one conflict query and one channel lookup per post. The social backend log shows
  `QueuePool limit of size 5 overflow 10 reached`, 38 request timeouts and 500s on unrelated endpoints. The persona and social
  failures of 9b came from this. The fix and its tests are in `gate/evidence_20261220/social_calendar_batch/`.
- **9b: dark-theme `bg-sky-100`** had no override (42531141). The social SUBMITTED/PROCESSING badge failed axe color-contrast.
- **9b: gate paths** (42531141). With `MSYS_NO_PATHCONV=1` the `/c/...` arguments became `C:\c\...`. The social a11y JSON went to
  the wrong folder and the screenshot-copy script was not found.
- **9c: driver waits** (24a07e49). The ads "Save controls" status was read while the save was still running. The Instagram inbox
  was opened before "Poll now" answered. Submit enablement was waited for 10 s.

Still open after 9d: 17 social/ads cells.
- 12 Instagram mobile (sw/tr) create/approve/schedule cells. These passed in 9c.
- ads desktop.en: create_paused_draft for meta and tiktok, one submit_mutation, and pause/resume BLOCKED.

The walk DB then held 1107 social posts and 110+ ad campaign trees, from about ten repeated runs. The calendar answers 500 posts
per load and more than half of its requests took over 0.5 s. The ads campaign list made about five queries per campaign. That
list is batched in the next commit. These results are kept as a stress record. The closure is re-run as a full gate on a fresh walk DB.
