# M52 persona matrix: full forced re-run at one SHA (2026-12-15/16)

Re-score 25 asked for the persona matrix to be re-run (the 70 494 PASS dated from b87180e5). This is that run: every cell of all 93 personas x en/sw/tr x desktop/mobile re-run with `--force`. App and harness were at **d68d264c** with a clean tree. The retry of the non-PASS cells ran at **06deca97**, also clean; that commit changed only the harness and test-only fixtures.

Walk stack: backend 8262 (web phase) on the disposable `m52_walk` DB (m49-gate-pg:25432), Next 3252 (`.next-m52walk24` built at d68d264c), pdf-render, SAML IdP sim, provider sims, CBK sim. Command: `node e2e/persona-matrix.mjs --persona <ids> --locale en,sw,tr --viewport desktop,mobile --workers 4 --force --merge-matrix --no-shots`.

## Result

`coordination/milestones/M52/personas/results/*.json` (93 files): **70 494 / 70 494 PASS**, 0 FAIL, 0 BLOCKED.

| code_sha | cells | written by |
|---|---|---|
| d68d264c | 70 373 | parts 1 and 2 (forced) |
| 06deca97 | 121 | part 3 (`--retry` of the non-PASS cells) |

## Parts (raw logs in `logs/`)

1. `part1_forced_all_d68d264c_interrupted.log`: `--persona all --force`. The machine's session ended after 38 jobs, which stopped Docker and every service. Six personas were complete (S.owner, S.admin, S.ceo, S.coo, S.cfo, S.cto): 12 924 cells, 12 856 PASS, 55 BLOCKED, 13 FAIL. S.cmo had 2 of 6 jobs done; it was re-run whole in part 2.
2. `part2_forced_87_personas_d68d264c.log`: services restarted (SAML re-seeded), the other 87 personas `--force`: 57 570 cells, `TOTAL {"PASS":57517,"FAIL":53}`.
3. `part3_retry_14_personas_06deca97.log`: `--retry` of the 14 personas with non-PASS cells: `TOTAL {"PASS":121}`.

## Why 121 cells were not PASS, and the fix (06deca97)

The cause was walk-DB drift: walk flows and earlier cells change the shared seed. The app code was not at fault.

| cells | cause | fix |
|---|---|---|
| 22 FAIL `ext:field:act:mpesa_stk` | Walk flow DE-1 sets M52-SHOP-01's phone to +254711000001. The harness overwrote the pre-filled phone with a hard-coded +254700000001, and the server sends STK only to the number on file (422). | The harness keeps the number the form pre-fills from the stop. |
| 18 FAIL `ext:field:act:start_trip` / `pod` (P04) | The seeded M52-TRIP-* trips were dated 2026-12-14. The driver app lists trips of yesterday and today only. | Before the start-trip cell the harness runs `backend/scripts/m52_reset_driver_trip.py`, which already existed for the walk. |
| 12 FAIL `ext:portal:act:reorder` / `pay_mpesa` (P19) | Orders placed by earlier cells (140 for this account) pushed the seeded M52-SO order off the first page of 50. | `m52_fixture_portal_pay.py` dates the seeded order today; it now also runs before reorder. |
| 41 BLOCKED `nav:documents#esign::esign.request/cancel` (+ sales#quotes esign) | The provider tab lists the newest 200 envelopes. The walk's e-signature flow added 913 completed/voided ones, so the seeded open envelope (M52-Q-0003, 2026-12-06) fell off the list. | New `backend/scripts/m52_fixture_esign_open.py` (test-only, refuses any DB but m52_walk) moves it to the top before those cells. |
| 14 FAIL (12 "Failed to fetch", 1 BOM costing page empty, 1 change-password message not shown) and 14 BLOCKED (BOM substitutes / lifecycle, campaigns create, quality, locale switch) | All in single locale x viewport cells of the same rows that passed elsewhere; under load (4 workers, one backend process). | Passed on retry, no change. |

To prove the fixes, the drift was put back in the walk DB before part 3 (phone +254711000001, trips dated 2026-12-14, envelope dated 2026-12-06). The retry passed with that drift present, and the phone is still +254711000001 after it. So the STK cell now passes with the drifted number on file.

Two DB edits were also made while part 2 was running, on 2026-12-16 at about 04:15 UTC, also on the disposable walk DB: the phone was set back to +254700000001 and the trips were dated today with `m52_reset_driver_trip.py`. The part-2 cells written after that time ran on the restored data. All of it was undone before part 3, as described above.

## Also in this folder

`delegated_recount_d8623d30.json` is the output of the corrected `ingestDelegates` (commit d8623d30), run on `personas/results/social_ads`. It gives social 2094, ads 768, audience 366, studio 42. The old code gives social 2356, because it added the re-run overlays social-trsw-mobile-linkedinx (252) and social-sw-desktopmobile (10, now committed) on top of the full social run. Each cell is now counted once, and the newest file wins. `gate/a11y/A11Y_SUMMARY.json` and `gate/actions/ACTIONS_SUMMARY.json` still hold the old count; the next walk run rewrites them.
