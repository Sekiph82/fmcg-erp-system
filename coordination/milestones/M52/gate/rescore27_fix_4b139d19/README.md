# Re-score 27 software points: targeted walk at 4b139d19 (2026-12-21)

Owner go 2026-12-21 ("Yes, close them"). Walk stack of `gate/scripts/m52_closure_gate.sh` (simulators, web-phase backend, Next
production build, disposable PG on m49-gate-pg, fresh `m52_walk` from the migrated template, synthetic POVU data only). The working
tree carried the fixes below (code state recorded in `_flows.json` and `LAYOUT_390.json`: sha 4b139d19, tree_dirty true, dirty paths
listed); they are committed right after this run.

| File | What |
|---|---|
| `gate.log` | default company, connector-switch audit, PILOT/RETEST matrix **before any action** (204/204 PASS), flows, all actions **1494/1494 PASS**, a11y M58-GATE + LM-3 **1530/1530 PASS** (axe 0, contrast 0), layout |
| `matrix_pilot_retest_before_actions.json` | the 204 `recipes/pilot` + `shelf-life/retest-queue` cells, run on a fresh DB before the action walk |
| `flows_rerun.log` | second fresh DB + fresh seed, all public flows forced: **84/84 PASS** (incl. signed_media_url) |
| `nodb_suite_tail.log` | backend no-DB suite: 2833 passed, 1360 skipped, 0 failed |

First run of this walk (kept out of the repo, superseded): actions 1482 PASS / 12 FAIL. Causes and fixes:

- M58-GATE (6): every step passed; the strict network collector counted the scan answer the `loseAnswer` step drops on purpose. The
  flow now allows exactly `FAILED POST /api/v1/attendance-gate/scan net::ERR_FAILED`.
- CRM-6 (6): the prospecting agent ranks open leads matching "POVU"; it used to find the leads the public lead-form flow had just
  submitted on the same walk DB (an order dependency of the same kind as point 3). The seed now holds its own open lead
  `M52-LEAD-DUKA` in POVU-KE.
- Flows were skipped in that run (no `--force`); forced, `signed_media_url` failed 6/6: the seed signed the URL itself and the
  signing limit is 900 s, so the flow only passed when it ran within 15 minutes of the seed. The seed now creates a public CMS media
  item and the flow asks `POST /api/v1/public/media-files/member/{id}` for a fresh URL when it runs (the production path).

Re-score 27 points:

1. Perf ~10 s pause: probes `backend/perf/net_stall_probe.py` (TCP asyncpg + Redis every 100 ms) and `net_stall_inside.sh`
   (in-container loop over the unix socket) added; perf runs 27 and 28 at ab98c701 (`coordination/milestones/M52/perf/RESULTS.md`):
   25 users and recovery 8 of 8 classes in both runs, no pause, probes 0 slow round trips (worst 16 ms), integrity 29 of 29.
2. The seed no longer makes the persona company the default (the first company stays default; the walk backend gives every
   company the simulator keys) and switches the Gmail/warehouse connectors on through the audited `set_enabled` path.
3. PILOT/RETEST cells: seeded records (`g36_matrix_records`) and run before any action, 204/204 PASS.
4. STT: two-party synthetic call fixture (`backend/scripts/make_dialogue_fixture.py`), clean/G.711/AMR-NB, evidence
   `gate/evidence_20261221/stt_dialogue/`. A real recorded human call stays an owner item.
5. `_flows.json` and `LAYOUT_390.json` carry code_sha / tree_dirty (start and end state for the layout run).
6. Transient failures now record their cause: 2FA attempts keep the login-verify status/body or network failure per attempt;
   the SV-3 chat waits report never sent / network failure / sent with no answer after N s.
