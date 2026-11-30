# Ads, social and audience re-run, English only (2026-11-30)

Stack: local frontend :3252 (untouched), backend :8262 restarted per phase as `m52_walk_sims.py backend <social|ads|audience>` (DB m52_walk, role erp_app), simulators on 8765/8766, PROVIDER_EGRESS=local. Stack restored afterwards (plain uvicorn, /docs 200, simulators stopped).
Command: `cd frontend; node e2e/social-ads-matrix.mjs --domain <d> --locale en --viewport desktop,mobile --a11y <evidence>/a11y_<run>.json` (axe WCAG 2 A/AA, serious+critical, one scan per distinct page/state).
Counts below are log lines starting with PASS/FAIL/BLOCKED (a cell can print more than once).

| Run | Log | a11y file | PASS/FAIL/BLOCKED | Note |
|---|---|---|---|---|
| social (desktop valid; mobile INVALID) | run_social.log | a11y_run_social.json | 495/34/26 | Mobile half is invalid: desktop+mobile in one process shared the post tag, so mobile found desktop's deleted cards (16 false "no Request approval button"). Driver fixed (tag per viewport). |
| social mobile (valid, replaces the above mobile half) | run_social_mobile.log | a11y_run_social_mobile.json | 366/2/13 | 2 FAIL = TikTok inbox "published" false positive (driver regex matched "not published"), fixed, see next row |
| social TikTok inbox re-run | run_social_tiktok_inbox.log | - | 38/0/0 | card says "delivered as a draft - not published", provider_status SEND_TO_USER_INBOX: product correct |
| social axe states (posts per network, 6 networks) | run_social_a11y_states.log | a11y_run_social_states.json | 248/3/1 | The 3 FAIL + 1 BLOCKED are X `quota_exhausted` (17 posts/day simulated quota used up by my 3rd X pass). Product behaviour is correct; result file moved to results_social_a11y_states_x_quota_exhausted.json and excluded from the matrix merge |
| social listening inbox + moderation (facebook, instagram) | run_social_a11y_inbox.log | a11y_run_social_inbox.json | 16/0/0 | `--mod-only` seeds comments through the simulator |
| social moderation (linkedin, x, youtube, tiktok) | run_social_mod_rest.log | a11y_run_social_inbox2.json | 22/0/0 | clears the earlier BLOCKED comment rows |
| social capabilities tab + X/LinkedIn publish quota row | run_social_caps_quota.log | a11y_run_social_caps.json | 48/0/8 | new `publish_quota_stated` rows PASS; 8 BLOCKED are comment moderation not seeded in this run (covered by the two moderation runs) |
| ads | run_ads.log | a11y_run_ads.json | 162/0/0 | includes new `reporting_sync_shown` (4 providers x 2 viewports) |
| ads-formats, first pass | run_ads_formats_1_driver_option_check.log | a11y_run_ads_formats_1.json | 60/16/0 | INVALID: driver used Playwright isDisabled() on `<option>` (always false) and read the cap-refusal status before it appeared |
| ads-formats, second pass | run_ads_formats_2.log | a11y_run_ads_formats_2.json | 76/0/0 | valid |
| ads-tier (LinkedIn Development tier backend) | run_ads_tier.log | a11y_run_ads_tier.json | 2/0/0 | |
| audience | run_audience.log | a11y_run_audience.json | 122/0/0 | |
| studio | run_studio.log | a11y_run_studio.json | 14/0/0 | |

Matrix (regenerated and merged, English cells): social 698 PASS, ads 232 PASS, audience 122 PASS, studio 14 PASS, 0 FAIL, 0 BLOCKED.
Axe: every page/state PASS except `/dashboard/crm/ads` on the phone viewport (see defects in the report: scrollable-region-focusable).

## After the fix (same day)

Defect found above: `/dashboard/crm/ads` on the phone viewport, axe `scrollable-region-focusable` (serious) on the Performance section.
Fix: `frontend/src/app/dashboard/crm/ads/page.tsx` — the scrolling section is keyboard focusable and named (`tabIndex=0`, `aria-label`).
Re-run after rebuilding the test frontend: `node e2e/social-ads-matrix.mjs --domain axe --path /dashboard/crm/ads,/dashboard/marketing/ads/lifecycle,/dashboard/marketing/ads/campaigns,/dashboard/crm/audiences/sync --locale en --viewport desktop,mobile --a11y ...`
(`--domain axe` is new: log in, open each path, scan; no simulators needed.) Result: 8/8 PASS, including the lifecycle page that the runs above did not scan. Files: `run_axe_after_fix.log`, `a11y_run_axe_after_fix.json`.

Not measured: Kiswahili and Turkish cells (owner decision 2026-11-29: English is enough for ads, social media and audiences; those cells stay PENDING in the matrix), axe on wizard states after a campaign is created, social calendar sub-states. The reporting cell checks that the Performance section is shown after a sync; it does not check that the rows belong to the synced provider.
