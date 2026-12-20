# Ad campaign list N+1 fix (2026-12-20)

**Problem.** `GET /api/v1/ads/campaigns` serialised each campaign tree with its own queries: child nodes, account, controls (twice),
approvals and mutations, about five per campaign. The M52 walk DB grew to 110+ trees after repeated follow-ups. Campaign card
waits on the ads pages then timed out in follow-ups 9c/9d (see `closure_c6dd04f7/README.md`).

**Fix.** `ads._preload()` loads the list's accounts, controls, child nodes, approvals and mutations in five queries.
`_tree_out()` takes them instead of querying per tree. Single-tree endpoints are unchanged.

**Test.** `backend/tests/test_m52_ads_campaign_list_batch.py` (DB, M48_DB):
- every listed tree equals the single-tree serializer. The trees cover a submitted (paused) tree with mutations, a pending
  approval and a plain draft.
- a non-member still gets an empty list.
- the query count stays flat when 8 more campaigns are added.

**Runs.**
- DB (m74_tmpl, disposable DBs): 10 files PASS: the new test, M44 ads, M48 Meta/Google/LinkedIn/TikTok, M49 ads lifecycle,
  M49 studio, M52 creative formats, M52 social calendar batch (`db_results.md`, `db_run.log`).
- no-DB backend suite: 2830 passed, 1355 skipped (DB-gated), exit 0 (`nodb_tail.txt`).
