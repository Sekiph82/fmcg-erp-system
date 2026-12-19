# Social calendar N+1 fix (2026-12-20)

Found by closure follow-up 9b. The walk DB held 814 social posts after several follow-ups. GET /api/v1/social/posts loaded the
500-row page with one conflict query and one channel lookup per post. That held DB connections long enough to exhaust the pool:
the social backend log has `QueuePool limit of size 5 overflow 10 reached`, 5741 slow requests (3057 on /social/posts) and
38 request timeouts. Unrelated calls failed with 500 (dashboard/my-work, notifications unread-count).

Effects in 9b: social-ads matrix 120 FAIL (mostly "no card after save") and persona en-desktop 32 FAIL / 12 BLOCKED
("empty main region", "seed route empty", sign-out, Ctrl+K). Those cells are re-run in follow-up 9c on the same loaded DB.

Fix: `social_service.conflicts_many()` gives every post's conflict lines from one query (same text as `conflicts()`), and the
list endpoint loads the page's channels in one query.

Test `backend/tests/test_m52_social_calendar_conflicts_batch.py` (DB, M44_DB):
- `conflicts_many()` equals `conflicts()` for every post. Cases: same slot twice, other channel, cancelled, unscheduled, far away.
- the list query count stays flat when 24 more posts are added.
- `db_results_first_attempt_fail.md`: first run failed (9 → 33 queries, one channel lookup per post). Channel preload fixed it.

Also in this change:
- dark theme `.bg-sky-100` override. The social SUBMITTED/PROCESSING badge put #7dd3fc text on sky-100; axe reported
  color-contrast on two 9b pages.
- closure gate script passes Windows paths to node/python (`cygpath -m`). With MSYS_NO_PATHCONV=1 the `/c/...` a11y output
  and the screenshot-copy script path had become `C:\c\...`, so 9b's social a11y files went to the wrong folder and the copy step did not run.

Runs:
- DB (m74_tmpl, disposable DBs): 6 files PASS: new test, M44 social, M45 carry-overs, M48 publish state, M49 studio,
  M52 social state machines. See `db_results.md` and `db_run.log`.
- no-DB backend suite: 2830 passed, 1354 skipped (DB-gated tests skip without a DB), exit 0. See `nodb_tail.txt`.
