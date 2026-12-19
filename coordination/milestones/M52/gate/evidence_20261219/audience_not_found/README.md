# Audience sync: a delete answered "not found" counts as deleted (owner decision 2026-12-19)

Problem (M52 closure README, open question): a sync whose audience was removed on the platform outside the ERP answered
"not found" to delete and stayed open, and the same segment could not be set up again on that account.

Owner decision 2026-12-19: "bulunamadi yanitinda kayit otomatik silinmis sayilsin".

Change: `audience_sync_adapters.remote_gone()` recognises only the providers' not-found answers (Meta HTTP 400/404 "does not exist",
LinkedIn HTTP 404, Google RESOURCE_NOT_FOUND / HTTP 404, TikTok "not found"); `delete_sync` then closes the sync with
`provider_status = "deleted (not found at the provider)"`, keeps the provider's words in `last_error` and in the audit row
(`not_found_at_provider`). Every other refusal (permission, auth, rate limit, provider error) still stops the delete. A LinkedIn
predictive audience already gone no longer stops the delete of its parent segment. Meta's "does not exist" also covers a missing
permission; accepted by the owner's decision.

Tests (code is the uncommitted change, committed together with this folder):
- `tests/test_r26_audience_remote_gone.py` (no DB): 6 not-found answers count as gone, 9 other refusals do not.
- `tests/test_m49_s01_t011_audience_lifecycle.py::test_r26_delete_of_an_audience_already_gone_at_the_provider` per provider
  (meta, google, linkedin, tiktok), on the simulator with the new `"gone"` control: re-create refused while the row is open,
  delete 200 + DELETED + provider words + audit row, then the same segment is set up again (201).
- DB: `run.log`, `db_results_*.json/md` on `m74_tmpl`: t011 13 passed, t012 2, t013 26, M60 integration platform 17; all PASS.
- No-DB suite: `nodb_suite.txt` 2826 passed, 1353 skipped (DB files), 0 failed.
