# DB-gated test run 20261216_155148

SHA `9fb6d3750bb8a55ba15d9e8656517ceec28cdeda` (end `9fb6d3750bb8a55ba15d9e8656517ceec28cdeda`), tree_dirty start False / end False, template `m65_tmpl`, container `m49-gate-pg`

| file | flags | db name | status | summary / reason |
|---|---|---|---|---|
| test_m36_s05_t003_integration_console_db.py | M36_S05_T003_DISPOSABLE_TEST_DATABASE | fmcg_m36_s05_t003_dd4d7f686671629a04c42b0a | PASS | 2 passed, 1 warning in 13.89s |
| test_m51_s01_t006_images.py | M51_DB | m48r_f896e26ea8cd5a0519eb | PASS | 6 passed, 1 warning in 14.97s |
| test_m52_s01_t006_authz_db.py | M52_DB | m48r_52009795e25f5a09a485 | PASS | 9 passed, 86 warnings in 42.36s |
| test_m52_s01_t017_tenancy_db.py | M52_T017_DB | m48r_ac2b679a628789213886 | PASS | 46 passed, 131 warnings in 397.55s (0:06:37) |
| test_m56_textback_db.py | ECO_DB | m48r_eacfcab1b14fe55e2196 | PASS | 6 passed, 103 warnings in 41.37s |
| test_m60_bank_sync_db.py | ECO_DB | m48r_31c4de6389a3a754ca79 | PASS | 1 passed, 1 warning in 11.56s |
| test_m60_g1b_db.py | M60_DB | m48r_16f3b74c978929f5e7d1 | PASS | 5 passed, 1 warning in 21.05s |
| test_m60_integration_migrations_db.py | M60_DB | m48r_402e330f68e2fb0a813a | ERROR | prep SQL failed: ERROR:  invalid input value for enum integrationprovider: "CRM"
LINE 1: ...etry_count, reference) VALUES (gen_random_uuid(), 'CRM', 'SY...
                                                             ^ |
| test_m60_integration_platform_db.py | M60_DB | m48r_e5a808c49db21956039a | PASS | 11 passed, 6 warnings in 19.82s |

TOTAL files=9 ERROR=1 PASS=8
