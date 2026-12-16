# AI per-user manual runs per day back to 50 (b9c831d2, 2026-12-16)

Re-score 25 noted that acf76aa9 raised the default `user_manual_runs_per_day` from 50 to 200 and cited an owner request that is not recorded anywhere. No such request was found. The walk does not need the higher cap, because the test-only fixture `m52_age_ai_runs.py` moves earlier walk runs to yesterday before the agent flows. The default is back to 50, and admins can still change it in AI governance. The walk DB stores no override (`ci_settings.agents` holds only the cost limits), so the default applies there.

| check | code | result | file |
|---|---|---|---|
| AI agent DB tests (8 files, disposable DBs from m63_tmpl) | bac32076 + the one-line change (= b9c831d2's app code) | 8 / 8 files PASS (96 tests) | `db_ai_agents.log`, `db_results_20261216_085808.*` |
| backend no-DB suite | same | 2528 passed, 0 failed (1133 DB tests skipped without a DB, as always) | `nodb_suite.log` |
| walk flows AI-3, AB-1@cto, AB-2@cto, AI-5, AI-5b@cto (actions, 3 locales x 2 viewports, backend restarted on the new code) | b9c831d2, tree clean | 30 / 30 PASS | `walk_ai_flows_actions.log` |

The walk run also rewrote `gate/actions/ACTIONS_SUMMARY.json` with the corrected delegated count from d8623d30: social 2094, ads 768, audience 366, studio 42.
