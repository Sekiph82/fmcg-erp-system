# Two requests at the same moment (found by the 3-worker walk run, 2026-12-13)

The full action walk (3 workers) logged two 500s in the backend log:
- `POST /api/v1/crm/leads`: duplicate key on `crm_records_lead_code_key`. Two leads saved at the same moment both read the same highest LD- code.
- `POST /api/v1/finance/accounting/posting-rules/approve`: duplicate key on `uq_system_configs_company_key`. Two approvals both created the `finance.posting_rules_mandatory` setting.

Fix: a transaction advisory lock, one per code prefix (`crm_pipeline_service._next_code`) and one per approval (`posting_rules_catalog.approve`). The second request waits for the first to commit, then reads the new state.

| File | What it shows |
|---|---|
| `db_race_test_without_fix.txt` | `backend/tests/test_m52_code_races_db.py` (6 leads at once, 3 approvals at once) with the fix reverted: 2 failed. |
| `db_tests_race_fix.txt` | With the fix: the race test plus the CRM pipeline, routing, contacts, teams, order-to-cash, invoicing, payroll GL and close-out DB files: 10/10 PASS. |
| `nodb_suite_full.txt` | Backend suite without DB: 2528 passed, 0 failed. One no-DB run serves both `code_races/` and `field_offline/` (the two files are byte-identical copies, md5 1c107599...; noted 2026-12-19 after re-score 25/26). |
