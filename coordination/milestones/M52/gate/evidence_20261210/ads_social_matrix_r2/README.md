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
Social: first full run after the posts fix 2092 PASS / 2 FAIL (double click); full re-run with the click guard and
the stricter submit cell recorded in `logs/j_social.log` when it finishes.

No-DB backend suite: `logs/nodb.log` 2509 passed, 0 failed.
