# P-5 field pilot support: per-screen timing on the phone, 2026-12-14

Kenya deployment plan P-5: the field app measures each screen on the rep's phone and the supervisor reads the result; a
pilot runbook says how to run the pilot (`docs/FIELD_PILOT_RUNBOOK.md`). The pilot itself runs in Kenya (owner).

## What was built

* Phone (`frontend/src/lib/field_timing.ts`): each field screen is timed from opening until its data is on screen (`app_open`
  when the page itself was loaded, else `field_open`; `route`, `order`, `collect`, `collector`, `trips`, `audits`) and each
  send with network (`send_visit`, `send_order`, `send_collection`). With it: KB and requests from the browser's resource
  timing, the network type / downlink / RTT the phone reports (Android Chrome; iPhone reports none), and whether the screen
  came from the copy on the phone. Kept on the phone (at most 200) and sent in batches of 50: every minute, when the app is
  hidden, when the network returns.
* Server: table `field_screen_timings` (migration 20270103_0146), `POST /api/v1/field/timings` (own timings only; future or
  older than 60 days skipped; bad network/screen name or >50 refused), `GET /api/v1/field/timings?days=` for `field.supervise`
  (per screen and network: count, phones, median, 90th percentile, average KB/requests, count over the guide 4G 3 s / 3G 8 s /
  2G 20 s; saved-copy screens counted apart). Daily step `field_timing_retention` drops rows older than 60 days.
  Field API answers carry `Timing-Allow-Origin` for the configured front-end origins only, so the phone can read byte sizes.
* Supervisor page (`/dashboard/field/supervisor`): new "Phone speed" table, in English, Kiswahili and Turkish.

## Found and fixed on the way

* Dashboard screens in Kiswahili/Turkish (from the P-3 change, language file loaded on demand): the screen tree was re-keyed
  when the language file arrived, so anything typed or selected before that was lost (walk run 6: COM-1, SV-2, MK-1 sw cells
  and others could not find the control they had just set). Now the dashboard shows "Loading…" until the file is there and is
  keyed by the language whose file has arrived (`shownLocale()`); a later switch keeps the current screen until the new file
  arrives. The login, portal and supplier pages only re-render (no remount), so they were not affected.
* Exchange rates page on a phone (VO-FX a11y, axe `scrollable-region-focusable`): the two rate tables were cut off with no
  way to scroll; each is now a labelled, keyboard-focusable horizontal scroll region.
* Walk harness: VO-IN and VO-WL change one shared record and were documented "run with --workers 1" but had no cross-worker
  lock (now `inbox-assign`, `wh-links`); a failed setup sign-in in the a11y runner was kept, so the next cells of that worker
  called the API signed out (401) — it is now dropped and retried. Walk DB test data: 606 synthetic payroll runs (year >= 2100)
  removed again (the reports page lists the newest 500); two pending test collections on `M52-INV-OFFLINE-1` cancelled (each
  offline run collects 350 of 1000); synthetic public-chat sessions aged by 2 hours (5 new chats per hour per connection).
* `e2e/m52-field-offline.mjs` counts queued work only (the timing upload is a separate POST).

## Tests

| check | result | file |
|---|---|---|
| new DB test `test_m52_field_screen_timings_db.py` + touched field/daily-step DB files | 5/5 PASS | `db/db_results_20261214_091135.md` |
| authz DB + brand-context DB (fixture and scan changed) | 2/2 PASS | `db/db_results_20261214_094438.md` |
| no-DB suite | 2527 passed, 1 failed (new login-only routes not yet in the reviewed fixture), 1132 skipped (DB-gated) | `nodb_suite.log` |
| no-DB re-run of the two changed files after the fixture review | 11 passed, 2 skipped (DB-gated, run above) | `nodb_rerun_after_fixture.log` |
| migration up / down / up on a copy of the template | OK | (command output in session) |
| frontend tsc, eslint (changed files), unit tests 32/32, next build | OK | |
| real Chromium, emulated 3G: phone timings, upload, supervisor table in Kiswahili | PASS | `e2e/result.json`, screenshots |
| offline field run (visit/order/collection queued, sent in order, portal receipt) on the new build | PASS | `offline_build20/`, `offline_build20.log` |
| Kiswahili offline reload keeps the language | PASS | `../slownet/field_offline_sw_build20.log` |

Brand scan: the generated per-language catalogue copies (`frontend/src/lib/i18n/messages/split/`, gitignored) are skipped;
their source `staff_ui.json` is still scanned.
