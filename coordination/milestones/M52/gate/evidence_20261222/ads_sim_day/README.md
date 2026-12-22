# Ads simulator report day (gate 28, 7f00aaff)

`backend/tests/provider_sim/ads_app.py` reads `SIM_ADS_DAY1` (the gate script sets it to two days before the run); without it the
fixed days 2026-11-21/22 of the unit tests stay.

- `db/`: the 14 test files that use the ads simulator, on disposable DBs from `m58d_tmpl`: 14/14 PASS. Run before the commit, so the
  end line shows `ads_app.py` modified on top of d31fef9a; that change is exactly what 7f00aaff commits.
- `nodb_ads_tests.log`: the same 14 files without a DB at d37de154 (clean tree, includes 7f00aaff): 104 passed, 58 skipped (DB-gated).
