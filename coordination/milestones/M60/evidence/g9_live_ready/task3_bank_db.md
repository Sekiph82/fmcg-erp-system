# DB-gated test run 20261216_130608

SHA `8f019b1ea422e1c8d37010a0ca94ec814d29c078` (end `8f019b1ea422e1c8d37010a0ca94ec814d29c078`), tree_dirty start True / end True, template `m63_tmpl`, container `m49-gate-pg`

| file | flags | db name | status | summary / reason |
|---|---|---|---|---|
| test_m17_s02_t003_bank_statement_import_db.py | M17_S02_T003_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t003_7d2ec08c6076bbdf1db62f95 | PASS | 1 passed, 1 warning in 12.59s |
| test_m17_s02_t004_label_dispatch_db.py | M17_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t004_7c42c026f770e9a98a57fb35 | PASS | 1 passed, 1 warning in 16.39s |
| test_m17_s02_t005_graphql_db.py | M17_S02_T005_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t005_1c7ccfcd7728d7e2e346ed35 | PASS | 1 passed, 1 warning in 13.26s |
| test_m17_s02_t005_mqtt_db.py | M17_S02_T005_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t005_4d16b965ead5d6cac24cddc6 | SERVICE_REQUIRED | MQTT_TEST_BROKER_URL: MQTT broker (Mosquitto), e.g. mqtt://127.0.0.1:51883 |
| test_m17_s02_t005_shopify_db.py | M17_S02_T005_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t005_7d28a64c5102668e1ada1131 | PASS | 1 passed, 1 warning in 11.31s |
| test_m60_bank_sync_db.py | ECO_DB | m48r_588c21436716f8ebfe3f | PASS | 1 passed, 1 warning in 11.28s |

TOTAL files=6 PASS=5 SERVICE_REQUIRED=1
