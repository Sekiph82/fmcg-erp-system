# Ads / social browser matrix, round 2 (2026-12-10/11)

Owner asked: fix the untranslated campaign statuses and make the ads `account_add` cell really add an account
(it passed on a 409 when the account was left over from an earlier run).

## Fixes
- `account_add` now starts from a clean slate: `backend/scripts/m52_fixture_ads_account_reset.py` deletes the
  provider's synthetic ads account rows (guard: DATABASE_URL must name the `m52_walk` DB), the cell requires HTTP 201
  and then reads the account back from `GET /ads/accounts`. Result reasons read e.g.
  `added: 201; account 1001 (POVU Synthetic Meta) listed by GET /ads/accounts` (Meta, Google 4445556666,
  LinkedIn 5001, TikTok 7000000000000000009).
- Remaining untranslated status literals wrapped in `tx()` (19 frontend files, en/tr/sw keys in `staff_ui.json`).
- Real app bug, social calendar: `GET /social/posts` returned the 500 OLDEST posts (`scheduled_at` ascending +
  LIMIT 500). The walk DB held 1243 posts, so a newly saved draft never appeared ("no card after save"). Now the page
  is the 500 most recently created posts, shown by schedule time. DB test
  `backend/tests/test_r23_social_posts_page_db.py` fails on the old code and passes on the fix
  (`logs/db_social_fix.log`, `logs/db_social_prefix.log`).
- Real app bug, social "Submit now": a double click sent a second submit that the server refused with
  "Only an approved post can be submitted", which replaced the success message. The page now runs one request per
  post action at a time. The matrix submit cell was also too loose (the English and Turkish refusal texts contain
  "submitted"/"gönder" and matched); it now requires the exact success message.

## Root causes of the failing first attempts (kept in logs/)
- `g_*` ran while the backend was in the web phase (wrong simulator wiring): mass FAIL/BLOCKED. Re-run per phase.
- TikTok 429 / "System error 50000": one-shot faults queued by the bad run stayed in the ads simulator (it has no
  reset endpoint); the simulator process was restarted and TikTok re-run.
- `h_social` / `i_social_run1_2fail.log`: the posts page bug above, then 2 submit cells (double click) in mobile.sw.

## Tallies (consolidated result files in `personas/results/social_ads/`)
ads 462, ads-formats 300, audience 366, studio 42, ads-tier 6: all PASS, 0 FAIL/BLOCKED/SKIP.
Social: first full run after the posts fix 2092 PASS / 2 FAIL (double click). Second full run (not kept as final):
64 FAIL, all sw submit cells: the card was read before the slower list reload showed the new state; the submit cell
now waits for the submitted state and names the card text on failure. Social card states (exported, submitting,
submitted, processing, unknown, published, failed, pending approval, cancelled, deleted) were still English and are
now translated (`crm/social/page.tsx` + tr/sw keys).

Third full run on the rebuilt frontend (`logs/social_full_run3.log`): 2075 PASS / 14 FAIL / 5 BLOCKED of 2094 cells,
all in mobile.tr / mobile.sw, two test-environment causes:
- LinkedIn: the walk DB had run the matrix twice that day, so the app's own LinkedIn 150 posts/day counter was full and
  the app correctly refused to send ("our own posts.create counter is at 150/150 for today; not sent to the
  provider"). Test-env reset: today's rows of `m49_social_quota_use` deleted on the walk DB only
  (`logs/social_rerun3_quota_reset.log`).
- X comments: the driver built synthetic mention ids as `Date.now() % 1e9`, which wrapped at 14:40 UTC, so the new ids
  were below the channel's since_id cursor and the poll correctly skipped them. Ids are now `Date.now() * 1000 + i`.
Re-run of linkedin + x, mobile, tr + sw (`logs/social_rerun3_linkedin_x_mobile_trsw.log`): 252 cells, all PASS.
Merged into `social-entrsw-desktopmobile.json` (overlay file `social-trsw-mobile-linkedinx.json` kept):
**social 2094 PASS, 0 FAIL / 0 BLOCKED / 0 SKIP**.

No-DB backend suite: `logs/nodb.log` 2509 passed, 0 failed.
