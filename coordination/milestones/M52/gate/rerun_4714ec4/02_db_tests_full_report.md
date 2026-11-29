# DB-gated test run 20261129_023330

SHA `4714ec495a2c37e27f999ac1e5ac8b4616b271f9`, template `m52_tmpl`, container `m49-gate-pg`

| file | flags | db name | status | summary / reason |
|---|---|---|---|---|
| test_bom_explosion_nested_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s03_t001_88405a5b3d8a2296d6f4a285 | PASS | 1 passed in 5.08s |
| test_document_storage_pipeline.py | M01_S02_T005_DISPOSABLE_TEST_DATABASE | fmcg_m01_s02_t005_d573510676130eb6c57c18fc | PASS | 18 passed in 6.34s |
| test_esign_user_signatures_db.py | ESIGN_SIG_DISPOSABLE_TEST_DATABASE | fmcg_esign_sig_ff888d225b1fa4c511a70726 | PASS | 1 passed, 75 warnings in 20.47s |
| test_m02_refresh_token_rotation.py | M02_DISPOSABLE_TEST_DATABASE | fmcg_m02_t004_3faa6dd1e998d6b3a877f005 | PASS | 15 passed in 17.97s |
| test_m02_security_runtime.py | M02_DISPOSABLE_TEST_DATABASE | fmcg_m02_t005_c3570f12c5ec2bc719f82c77 | PASS | 1 passed, 75 warnings in 20.67s |
| test_m03_master_duplicate_detection.py | M03_DISPOSABLE_TEST_DATABASE | fmcg_m03_t001_c84ad46dfeaec679a4430c34 | PASS | 4 passed in 5.84s |
| test_m03_master_lifecycle.py | M03_DISPOSABLE_TEST_DATABASE | fmcg_m03_t002_4df7b20e611932c808168c6b | PASS | 5 passed, 1 warning in 5.05s |
| test_m03_master_referential_integrity.py | M03_DISPOSABLE_TEST_DATABASE | fmcg_m03_t005_72d94f371098c4659c8bce35 | PASS | 2 passed, 1 warning in 4.85s |
| test_m03_master_stewardship.py | M03_DISPOSABLE_TEST_DATABASE | fmcg_m03_t004_7c46a53468cb519352bf110a | PASS | 23 passed in 6.15s |
| test_m03_recipe_version_effective_dates.py | M03_DISPOSABLE_TEST_DATABASE | fmcg_m03_t003_b0df5b1c5a864c64f7c6facb | PASS | 10 passed in 5.75s |
| test_m05_s03_t001_reservation_integrity_db.py | M05_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m05_s03_t001_41a1cb071265bd7ec9b21c29 | PASS | 9 passed in 6.66s |
| test_m05_s03_t002_transaction_integrity_db.py | M05_S03_T002_DISPOSABLE_TEST_DATABASE | fmcg_m05_s03_t002_b849c3dc5599c3ef636d7ef6 | PASS | 7 passed, 11 warnings in 7.71s |
| test_m05_s03_t003_stock_concurrency_db.py | M05_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m05_s03_t003_4602a65446769856bbe47966 | PASS | 5 passed, 12 warnings in 7.09s |
| test_m06_s03_t001_three_way_match_db.py | M06_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m06_s03_t001_7ccd6f2fd41627237b63ac1f | PASS | 5 passed, 9 warnings in 7.31s |
| test_m06_s03_t003_supplier_performance_db.py | M06_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m06_s03_t003_faf44f0e69f810550433dd5a | PASS | 3 passed in 4.94s |
| test_m07_s03_t001_order_to_cash_db.py | M07_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m07_s03_t001_6303e95bc0d6bbf7b477eb27 | PASS | 2 passed in 6.44s |
| test_m08_s03_t001_transition_guards_db.py | M08_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m08_s03_t001_19cd6564055643a17f4605e4 | PASS | 15 passed, 11 warnings in 6.62s |
| test_m08_s03_t002_production_inventory_atomicity_db.py | M08_S03_T002_DISPOSABLE_TEST_DATABASE | fmcg_m08_s03_t002_d49d907b152254aef5af9dbc | PASS | 5 passed, 11 warnings in 6.50s |
| test_m08_s03_t003_qc_finance_closure.py | M08_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m08_s03_t003_b478a66bc5a96ef1382e92c6 | FAIL | 1 failed, 25 passed, 11 warnings in 8.15s |
| test_m09_s02_t004_bom_version_effective_governance_db.py | M09_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m09_s02_t004_5ae07a629b6ac66779be55e1 | PASS | 2 passed in 4.78s |
| test_m10_s02_t004_lot_hold_release_transaction_db.py | M10_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m10_s02_t004_f8964e72df33ce59ed023247 | PASS | 2 passed in 5.09s |
| test_m13_landed_cost_posting.py | M13_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m13_s03_t001_4bdd01c40b5e71b1db606770 | PASS | 12 passed in 10.79s |
| test_m13_period_close_rehearsal.py | M13_S03_T004_DISPOSABLE_TEST_DATABASE | fmcg_m13_s03_t004_cc2059a8c8806d328cbd615e | PASS | 5 passed in 6.60s |
| test_m17_s02_t003_bank_statement_import_db.py | M17_S02_T003_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t003_cb35bdf1548d15f1f0e26519 | PASS | 1 passed in 4.86s |
| test_m17_s02_t004_label_dispatch_db.py | M17_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t004_c2d1233bb28ce32dabc88b8e | PASS | 1 passed in 9.13s |
| test_m17_s02_t005_graphql_db.py | M17_S02_T005_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t005_8b6d94a3a60cf0d7d5e953f7 | PASS | 1 passed in 5.28s |
| test_m17_s02_t005_mqtt_db.py | M17_S02_T005_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t005_6952e2f3db6fea3e8c305a70 | PASS | 1 passed, 26 warnings in 5.78s |
| test_m17_s02_t005_shopify_db.py | M17_S02_T005_DISPOSABLE_TEST_DATABASE | fmcg_m17_s02_t005_8ad2e4fa36045c9918a454ba | PASS | 1 passed in 5.32s |
| test_m19_s02_t002_company_isolation.py | M19_DISPOSABLE_TEST_DATABASE | fmcg_m19_s02_t002_c2ff3c13b0e8e34db28d6c8c | PASS | 1 passed, 75 warnings in 20.29s |
| test_m20_auth_transaction_boundary.py | M20_DISPOSABLE_TEST_DATABASE | m48r_1c85367df0db792b2134 | PASS | 1 passed, 2 warnings in 5.91s |
| test_m20_postgres_scenario_savepoint.py | M20_DISPOSABLE_TEST_DATABASE | m48r_37df5804c47fc3f42f60 | PASS | 1 passed in 5.03s |
| test_m20_s01_t001_v03_mps_remediation.py | M20_DISPOSABLE_TEST_DATABASE | fmcg_m20_ni54sq_d8fd743812fabbe24305302f | PASS | 6 passed in 6.33s |
| test_m20_strict_findings.py | M20_DISPOSABLE_TEST_DATABASE | m48r_93f31eb2653b2774dafe | PASS | 2 passed in 5.11s |
| test_m20_v03_acceptance.py | M20_DISPOSABLE_TEST_DATABASE | fmcg_m20_zxrvml_bd7dd2fc49bb3ab3e4ab9c30 | PASS | 20 passed, 75 warnings in 32.51s |
| test_m21_s01_t002_conversion_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s01_t002_ec913b55ca0f83db85df8706 | PASS | 1 passed in 4.88s |
| test_m21_s01_t003_package_components_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s01_t003_30d361d9ada20c4e393db921 | PASS | 1 passed in 4.79s |
| test_m21_s01_t004_profile_versions_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s01_t004_4163aacaeefff766e202f1e4 | PASS | 1 passed in 4.81s |
| test_m21_s02_t001_expected_yield_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s02_t001_2b2536c52be6e6fd9257c2bb | PASS | 1 passed in 4.67s |
| test_m21_s02_t002_loss_categories_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s02_t002_b651d8c477f2ac542df9b9b0 | PASS | 1 passed in 4.66s |
| test_m21_s03_t002_multi_output_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s03_t002_46af75e3db37a9cfa08c64d0 | PASS | 1 passed in 4.76s |
| test_m21_s03_t003_substitution_governance_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s03_t003_8b490c164c02bc02cf96a939 | PASS | 1 passed in 5.06s |
| test_m21_s05_t002_mps_mrp_integration_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s05_t002_a059924e7c002bac1f8dae79 | PASS | 1 passed in 5.08s |
| test_m21_s05_t003_costing_integration_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s05_t003_ed84b2fb3523622f200bf7ed | PASS | 1 passed in 4.81s |
| test_m22_s02_t001_routing_sequence_db.py | M22_S02_T001_DISPOSABLE_TEST_DATABASE | fmcg_m22_s02_t001_d2e0a45d9411a2a5c08b4adf | PASS | 2 passed in 4.92s |
| test_m22_s02_t002_work_order_split_merge_db.py | M22_S02_T002_DISPOSABLE_TEST_DATABASE | fmcg_m22_s02_t002_984e72a8c122dca82e08fbe2 | PASS | 2 passed in 5.05s |
| test_m22_s02_t003_partial_backorder_db.py | M22_S02_T003_DISPOSABLE_TEST_DATABASE | fmcg_m22_s02_t003_13eb09e8064b40d8febb532e | PASS | 4 passed, 11 warnings in 5.77s |
| test_m22_s02_t004_work_order_rework_db.py | M22_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m22_s02_t004_3c46fba4e5749b2dfe8aca87 | PASS | 3 passed in 5.13s |
| test_m22_s03_t001_subcontract_work_order_link_db.py | M22_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m22_s03_t001_3808bc1b7c0d706e2b83b323 | PASS | 2 passed in 5.17s |
| test_m22_s03_t002_work_order_predecessors_db.py | M22_S03_T002_DISPOSABLE_TEST_DATABASE | fmcg_m22_s03_t002_a6c14ec1f44067342afd460d | PASS | 5 passed in 5.48s |
| test_m22_s03_t003_material_release_gate_db.py | M22_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m22_s03_t003_4b66e3da168fbf7c52ce86bd | PASS | 6 passed in 5.72s |
| test_m22_s03_t004_mps_schedule_linkage_db.py | M22_S03_T004_DISPOSABLE_TEST_DATABASE | fmcg_m22_s03_t004_d5c1ed23375a120be11304fc | PASS | 3 passed in 5.06s |
| test_m22_s04_t001_lifecycle_state_db.py | M22_S04_T001_DISPOSABLE_TEST_DATABASE | fmcg_m22_s04_t001_1adb5d08405bf12992dc85a2 | PASS | 2 passed in 4.86s |
| test_m22_s04_t003_cross_module_transaction_db.py | M22_S04_T003_DISPOSABLE_TEST_DATABASE | fmcg_m22_s04_t003_95f644d99dde86d36f0c6a9c | PASS | 2 passed in 5.51s |
| test_m23_s03_t003_execution_idempotency.py | M23_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m23_s03_t003_4bf9aef4b70bb2879a62f774 | PASS | 8 passed, 14 warnings in 5.63s |
| test_m23_s04_t003_shop_floor_integration_db.py | M23_S04_T003_DISPOSABLE_TEST_DATABASE | fmcg_m23_s04_t003_d0dd00cfc02926bf3cf0f76d | PASS | 3 passed, 14 warnings in 4.94s |
| test_m24_s01_t001_material_reservation_db.py | M24_S01_T001_DISPOSABLE_TEST_DATABASE | fmcg_m24_s01_t001_52fa34e423c5a47e542a738f | PASS | 9 passed, 16 warnings in 6.66s |
| test_m24_s02_t001_material_issue_db.py | M24_S02_T001_DISPOSABLE_TEST_DATABASE | fmcg_m24_s02_t001_23b060bfb6080bb3ae9c4275 | PASS | 5 passed, 18 warnings in 6.18s |
| test_m24_s02_t002_actual_consumption_db.py | M24_S02_T002_DISPOSABLE_TEST_DATABASE | fmcg_m24_s02_t002_61017f262d474183814342e3 | PASS | 3 passed, 15 warnings in 5.63s |
| test_m24_s02_t003_material_return_db.py | M24_S02_T003_DISPOSABLE_TEST_DATABASE | fmcg_m24_s02_t003_35775936a4b7f1d86d44c7c2 | PASS | 3 passed, 18 warnings in 5.74s |
| test_m24_s02_t004_material_scrap_db.py | M24_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m24_s02_t004_10230874a77c3a86cbc428a8 | PASS | 3 passed, 19 warnings in 5.85s |
| test_m24_s03_t001_wip_location_db.py | M24_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m24_s03_t001_14fc3c3f3847ddf4fceb0d52 | PASS | 3 passed, 13 warnings in 5.53s |
| test_m24_s03_t002_bulk_transfer_db.py | M24_S03_T002_DISPOSABLE_TEST_DATABASE | fmcg_m24_s03_t002_359fb26aba64eb154fa8bc33 | PASS | 3 passed, 16 warnings in 5.63s |
| test_m24_s03_t003_finished_goods_receipt_db.py | M24_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m24_s03_t003_46c09ba5a070047efc8e8a01 | PASS | 4 passed, 18 warnings in 5.79s |
| test_m24_s03_t004_packaging_genealogy_db.py | M24_S03_T004_DISPOSABLE_TEST_DATABASE | fmcg_m24_s03_t004_85a59e82b7ed7204a4b71e1a | PASS | 2 passed, 13 warnings in 5.07s |
| test_m24_s04_t001_atomic_posting_db.py | M24_S04_T001_DISPOSABLE_TEST_DATABASE | fmcg_m24_s04_t001_627d98ba3c7db316958d06b6 | PASS | 2 passed, 13 warnings in 5.31s |
| test_m24_s04_t002_genealogy_db.py | M24_S04_T002_DISPOSABLE_TEST_DATABASE | fmcg_m24_s04_t002_02ede1f9c56458f44a79c0db | PASS | 2 passed, 13 warnings in 5.77s |
| test_m24_s04_t003_reversal_guards_db.py | M24_S04_T003_DISPOSABLE_TEST_DATABASE | fmcg_m24_s04_t003_fa581640f296e301d65b47c0 | PASS | 2 passed, 13 warnings in 4.74s |
| test_m25_s01_t001_shipment_linkage_db.py | M25_S01_T001_DISPOSABLE_TEST_DATABASE | fmcg_m25_s01_t001_f7c8f1b4825f49f1ad21 | PASS | 1 passed, 75 warnings in 15.64s |
| test_m25_s01_t002_shipment_ownership_db.py | M25_S01_T002_DISPOSABLE_TEST_DATABASE | fmcg_m25_s01_t002_a360923bfcb5b2005b9d | PASS | 1 passed, 75 warnings in 16.58s |
| test_m25_s01_t003_customs_milestones_db.py | M25_S01_T003_DISPOSABLE_TEST_DATABASE | fmcg_m25_s01_t003_f0eadfc76bccb41a50e7 | PASS | 1 passed, 76 warnings in 16.31s |
| test_m25_s01_t004_receipt_closure_db.py | M25_S01_T004_DISPOSABLE_TEST_DATABASE | fmcg_m25_s01_t004_0a7001ef94328ff58753 | PASS | 1 passed, 76 warnings in 15.87s |
| test_m25_s02_t002_volume_migration_db.py | M25_S02_T002_DISPOSABLE_TEST_DATABASE | fmcg_m25_s02_t002_ab754a87cf98948cb300 | PASS | 1 passed in 0.87s |
| test_m25_s02_t003_landed_cost_actuals.py | M25_S02_T003_DISPOSABLE_TEST_DATABASE | fmcg_m25_s02_t003_b3ceedcbb7161647db79 | ERROR | prep downgrade 20261029_0038 failed: ^^^^^^^^
  File "C:\Users\sekip\Desktop\fmcg-erp-system\backend\alembic\env.py", line 232, in do_run_migrations
    context.run_migrations()
  File "<string>", line 8, in run_migrations
  File "C:\Users\sekip\AppData\Local\Programs\Python\Python312\Lib\site-packages\alembic\runtime\environment.py", line 946, in run_migrations
    self.get_context().run_migrations(**kw)
  File "C:\Users\sekip\AppData\Local\Programs\Python\Python312\Lib\site-packages\alembic\runtime\migration.py", line 623, in run_migrations
    step.migration_fn(**kw)
  File "C:\Users\sekip\Desktop\fmcg-erp-system\backend\alembic\versions\20261202_0089_m52_tenancy_fixes.py", line 134, in downgrade
    T.downgrade_preflight(bind)   # a downgrade through 0088 must not start (and half-finish) when 0088 would refuse
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\sekip\Desktop\fmcg-erp-system\backend\app\db\tenancy.py", line 322, in downgrade_preflight
    raise RuntimeError("Cannot downgrade 20261202_0088: these business keys exist more than once across companies, so the original "
RuntimeError: Cannot downgrade 20261202_0088: these business keys exist more than once across companies, so the original global uniqueness cannot be restored. Merge or rename the duplicates (or keep the per-company keys by not downgrading) and run again. Nothing was changed. Keys: mpesa_reversals.mpesa_reversals_mpesa_transaction_id_key, mpesa_reversals.mpesa_reversals_originator_conversation_id_key, sms_opt_outs.ix_sms_opt_outs_phone |
| test_m25_s02_t004_currency_rates.py | M25_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m25_s02_t004_a6a9dea8ecc9d941059a | ERROR | prep downgrade 20261029_0038 failed: ^^^^^^^^
  File "C:\Users\sekip\Desktop\fmcg-erp-system\backend\alembic\env.py", line 232, in do_run_migrations
    context.run_migrations()
  File "<string>", line 8, in run_migrations
  File "C:\Users\sekip\AppData\Local\Programs\Python\Python312\Lib\site-packages\alembic\runtime\environment.py", line 946, in run_migrations
    self.get_context().run_migrations(**kw)
  File "C:\Users\sekip\AppData\Local\Programs\Python\Python312\Lib\site-packages\alembic\runtime\migration.py", line 623, in run_migrations
    step.migration_fn(**kw)
  File "C:\Users\sekip\Desktop\fmcg-erp-system\backend\alembic\versions\20261202_0089_m52_tenancy_fixes.py", line 134, in downgrade
    T.downgrade_preflight(bind)   # a downgrade through 0088 must not start (and half-finish) when 0088 would refuse
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\sekip\Desktop\fmcg-erp-system\backend\app\db\tenancy.py", line 322, in downgrade_preflight
    raise RuntimeError("Cannot downgrade 20261202_0088: these business keys exist more than once across companies, so the original "
RuntimeError: Cannot downgrade 20261202_0088: these business keys exist more than once across companies, so the original global uniqueness cannot be restored. Merge or rename the duplicates (or keep the per-company keys by not downgrading) and run again. Nothing was changed. Keys: mpesa_reversals.mpesa_reversals_mpesa_transaction_id_key, mpesa_reversals.mpesa_reversals_originator_conversation_id_key, sms_opt_outs.ix_sms_opt_outs_phone |
| test_m25_s03_t001_inventory_valuation.py | M25_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m25_s03_t001_7b17c8c9712281eb76f1bd7a | PASS | 16 passed in 8.64s |
| test_m25_s03_t002_landed_cost_variance_posting.py | M25_S03_T002_DISPOSABLE_TEST_DATABASE | fmcg_m25_s03_t002_34ebb9dac486e109ee271ba5 | PASS | 8 passed in 7.73s |
| test_m25_s03_t003_landed_cost_reconciliation.py | M25_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m25_s03_t003_db53691e96607d5c8c4f53f8 | PASS | 8 passed in 11.89s |
| test_m27_s01_t001_gate_definition_db.py | M27_S01_T001_DISPOSABLE_TEST_DATABASE | fmcg_m27_s01_t001_3a15c1c3d3213a528718087a | PASS | 7 passed, 7 warnings in 14.13s |
| test_m27_s02_t001_receiving_gate_db.py | M27_S02_T001_DISPOSABLE_TEST_DATABASE | fmcg_m27_s02_t001_b46e22bec1ab73cdd3238679 | PASS | 2 passed in 13.02s |
| test_m27_s02_t002_production_gate_db.py | M27_S02_T002_DISPOSABLE_TEST_DATABASE | fmcg_m27_s02_t002_324d224a447f0df8c96f6fc5 | PASS | 1 passed in 18.61s |
| test_m27_s02_t003_finished_goods_release_gate_db.py | M27_S02_T003_DISPOSABLE_TEST_DATABASE | fmcg_m27_s02_t003_66b595113e8c794379de6297 | PASS | 2 passed, 75 warnings in 54.00s |
| test_m27_s02_t004_dispatch_gate_db.py | M27_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m27_s02_t004_29a9b62d259882077749586b | PASS | 1 passed in 17.75s |
| test_m27_s03_t001_hold_quarantine_db.py | M27_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m27_s03_t001_695710010d1d5b2bd2cd | PASS | 1 passed in 16.42s |
| test_m27_s03_t002_waiver_approval_db.py | M27_S03_T002_DISPOSABLE_TEST_DATABASE | fmcg_m27_s03_t002_6c0e0a281c8114532ed8feaa | PASS | 1 passed in 18.81s |
| test_m27_s03_t003_ncr_capa_db.py | M27_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m27_s03_t003_1ac31733fcba11e2143cceb2 | PASS | 1 passed in 18.77s |
| test_m27_s03_t004_gate_audit_db.py | M27_S03_T004_DISPOSABLE_TEST_DATABASE | fmcg_m27_s03_t004_d760f1d051f96c7a98ed2a75 | PASS | 3 passed, 7 warnings in 18.98s |
| test_m27_s04_t002_cross_module_blocking_db.py | M27_S04_T002_DISPOSABLE_TEST_DATABASE | fmcg_m27_s04_t002_1cbdf6029c8bd4ab3036 | PASS | 1 passed in 15.42s |
| test_m28_s04_t003_deep_genealogy_perf_db.py | M28_S04_T003_DISPOSABLE_TEST_DATABASE | fmcg_m28_s04_t003_e5b92e47c0cdfc1e57aa4944 | PASS | 1 passed in 28.40s |
| test_m31_s01_t001_api_client_registry.py | M31_S01_T001_DISPOSABLE_TEST_DATABASE | fmcg_m31_s01_t001_a0ca72affb8c543c2dd05517 | FAIL | 1 failed, 3 passed, 76 warnings in 141.10s (0:02:21) |
| test_m31_s01_t002_credential_lifecycle.py | M31_S01_T002_DISPOSABLE_TEST_DATABASE | fmcg_m31_s01_t002_762df9812d44211706a98ba3 | FAIL | 1 failed, 1 passed, 78 warnings in 120.74s (0:02:00) |
| test_m31_s01_t003_scope_rate_policy.py | M31_S01_T003_DISPOSABLE_TEST_DATABASE | fmcg_m31_s01_t003_ebc16ce7d11416c7671c4d70 | PASS | 2 passed, 82 warnings in 64.46s (0:01:04) |
| test_m31_s01_t004_partner_audit_usage.py | M31_S01_T004_DISPOSABLE_TEST_DATABASE | fmcg_m31_s01_t004_baab01fb8919633cda095ad5 | PASS | 2 passed, 79 warnings in 58.46s |
| test_m31_s02_t002_event_schema_governance_db.py | M31_S02_T002_DISPOSABLE_TEST_DATABASE | fmcg_m31_s02_t002_bfe6bec06176ea749bdfade3 | ERROR | prep downgrade 20261029_0043 failed: ^^^^^^^^
  File "C:\Users\sekip\Desktop\fmcg-erp-system\backend\alembic\env.py", line 232, in do_run_migrations
    context.run_migrations()
  File "<string>", line 8, in run_migrations
  File "C:\Users\sekip\AppData\Local\Programs\Python\Python312\Lib\site-packages\alembic\runtime\environment.py", line 946, in run_migrations
    self.get_context().run_migrations(**kw)
  File "C:\Users\sekip\AppData\Local\Programs\Python\Python312\Lib\site-packages\alembic\runtime\migration.py", line 623, in run_migrations
    step.migration_fn(**kw)
  File "C:\Users\sekip\Desktop\fmcg-erp-system\backend\alembic\versions\20261202_0089_m52_tenancy_fixes.py", line 134, in downgrade
    T.downgrade_preflight(bind)   # a downgrade through 0088 must not start (and half-finish) when 0088 would refuse
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\sekip\Desktop\fmcg-erp-system\backend\app\db\tenancy.py", line 322, in downgrade_preflight
    raise RuntimeError("Cannot downgrade 20261202_0088: these business keys exist more than once across companies, so the original "
RuntimeError: Cannot downgrade 20261202_0088: these business keys exist more than once across companies, so the original global uniqueness cannot be restored. Merge or rename the duplicates (or keep the per-company keys by not downgrading) and run again. Nothing was changed. Keys: mpesa_reversals.mpesa_reversals_mpesa_transaction_id_key, mpesa_reversals.mpesa_reversals_originator_conversation_id_key, sms_opt_outs.ix_sms_opt_outs_phone |
| test_m31_s02_t003_event_idempotency_db.py | M31_S02_T003_DISPOSABLE_TEST_DATABASE | fmcg_m31_s02_t003_84c94d0002759411f52f704e | PASS | 3 passed, 75 warnings in 33.07s |
| test_m31_s02_t004_transactional_outbox_db.py | M31_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m31_s02_t004_b97c3d6f4e0c24f7cab88eca | PASS | 2 passed, 75 warnings in 34.40s |
| test_m31_s03_t003_dead_letter_replay_db.py | M31_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m31_s03_t003_02e901c42f45b7608cd78e2a | PASS | 3 passed in 10.80s |
| test_m31_s03_t004_webhook_secret_rotation_db.py | M31_S03_T004_DISPOSABLE_TEST_DATABASE | fmcg_m31_s03_t004_f71d60fe72add68875283fce | PASS | 2 passed in 9.76s |
| test_m31_s04_t003_failure_replay_idempotency_db.py | M31_S04_T003_DISPOSABLE_TEST_DATABASE | fmcg_m31_s04_t003_71a158ef1fd68b5c722171e0 | PASS | 2 passed in 12.44s |
| test_m34_s01_t001_sourcing_event.py | M34_S01_T001_DISPOSABLE_TEST_DATABASE | fmcg_m34_s01_t001_ccef6da6c2727f796d5d6a31 | FAIL | 1 failed, 10 passed in 41.17s |
| test_m34_s01_t002_rfq_bids.py | M34_S01_T002_DISPOSABLE_TEST_DATABASE | fmcg_m34_s01_t002_d7de5225627340635a19d524 | PASS | 3 passed in 12.53s |
| test_m34_s01_t003_rfq_evaluation_matrix.py | M34_S01_T003_DISPOSABLE_TEST_DATABASE | fmcg_m34_s01_t003_b36d1d837f1bbc1f5dbf914e | PASS | 4 passed in 13.21s |
| test_m34_s01_t004_rfq_award_approval.py | M34_S01_T004_DISPOSABLE_TEST_DATABASE | fmcg_m34_s01_t004_b44a88f1cf49f4ea30682949 | PASS | 3 passed in 10.08s |
| test_m34_s02_t001_bpa_governance.py | M34_S02_T001_DISPOSABLE_TEST_DATABASE | fmcg_m34_s02_t001_b32698d192e4d092e2b8bbe3 | PASS | 3 passed in 9.65s |
| test_m34_s02_t002_bpa_price_breaks.py | M34_S02_T002_DISPOSABLE_TEST_DATABASE | fmcg_m34_s02_t002_130724705cccbfab6073aec2 | PASS | 3 passed in 5.80s |
| test_m34_s02_t003_bpa_release_orders.py | M34_S02_T003_DISPOSABLE_TEST_DATABASE | fmcg_m34_s02_t003_6cb398ff93cdf215e6dc7e54 | PASS | 3 passed in 6.41s |
| test_m34_s02_t004_contract_consumption.py | M34_S02_T004_DISPOSABLE_TEST_DATABASE | fmcg_m34_s02_t004_436795489b326c639dde5bab | PASS | 2 passed, 1 warning in 7.02s |
| test_m34_s03_t003_supplier_governance_db.py | M34_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m34_s03_t003_d5b4e95fc860e261ad2ba289 | PASS | 2 passed in 5.61s |
| test_m34_s03_t004_supplier_capa_db.py | M34_S03_T004_DISPOSABLE_TEST_DATABASE | fmcg_m34_s03_t004_2010da79222d83d7ff9fb5d8 | PASS | 2 passed, 7 warnings in 5.93s |
| test_m34_s04_t001_invoice_match_db.py | M34_S04_T001_DISPOSABLE_TEST_DATABASE | fmcg_m34_s04_t001_d736180dc61bbb6e50572443 | PASS | 5 passed, 15 warnings in 6.72s |
| test_m34_s04_t002_tolerance_exception_db.py | M34_S04_T002_DISPOSABLE_TEST_DATABASE | fmcg_m34_s04_t002_4b76bfa5d56e3ef47a32d807 | PASS | 7 passed, 18 warnings in 7.44s |
| test_m34_s04_t003_landed_cost_linkage_db.py | M34_S04_T003_DISPOSABLE_TEST_DATABASE | fmcg_m34_s04_t003_7175d17aa44d482133d4b5a5 | PASS | 5 passed in 7.02s |
| test_m34_s04_t004_purchase_invoice_posting_db.py | M34_S04_T004_DISPOSABLE_TEST_DATABASE | fmcg_m34_s04_t004_c6ef574aa7dc1f418540febd | PASS | 9 passed, 12 warnings in 9.75s |
| test_m34_s05_t001_sourcing_workflow_db.py | M34_S05_T001_DISPOSABLE_TEST_DATABASE | fmcg_m34_s05_t001_8c7e157eaef05a06412a8cca | PASS | 2 passed, 75 warnings in 29.72s |
| test_m34_s05_t002_supplier_scorecard_db.py | M34_S05_T002_DISPOSABLE_TEST_DATABASE | fmcg_m34_s05_t002_b874766b752606794a3df2b0 | PASS | 2 passed, 75 warnings in 20.24s |
| test_m34_s05_t003_three_way_finance_workflow_db.py | M34_S05_T003_DISPOSABLE_TEST_DATABASE | fmcg_m34_s05_t003_e1d525ec043f277f70f7201a | PASS | 1 passed, 78 warnings in 20.15s |
| test_m35_s06_t003_receive_to_dispatch_db.py | M35_S06_T003_DISPOSABLE_TEST_DATABASE | fmcg_m35_s06_t003_37d34536bcbae7701a0268f7 | PASS | 2 passed, 25 warnings in 7.69s |
| test_m36_outbound_consent_db.py | M36_OUTBOUND_DISPOSABLE_TEST_DATABASE | fmcg_m36_outbound_87d08895dc87166a6d0727b0 | PASS | 1 passed, 76 warnings in 22.52s |
| test_m36_s01_t001_mailbox_db.py | M36_S01_T001_DISPOSABLE_TEST_DATABASE | fmcg_m36_s01_t001_248b621bd3b6675f9671fee4 | PASS | 1 passed in 5.70s |
| test_m36_s01_t002_sequences_db.py | M36_S01_DISPOSABLE_TEST_DATABASE | fmcg_m36_s01_4bae5cec2d3c7d6cb80594c2 | PASS | 2 passed, 3 warnings in 5.30s |
| test_m36_s01_t003_inbox_db.py | M36_S01_T003_DISPOSABLE_TEST_DATABASE | fmcg_m36_s01_t003_375d5b42786769f05b5f170d | PASS | 1 passed in 5.54s |
| test_m36_s01_t004_crm_automation_db.py | M36_S01_DISPOSABLE_TEST_DATABASE | fmcg_m36_s01_3d125d041715af219dd9e986 | PASS | 1 passed, 37 warnings in 5.24s |
| test_m36_s01_t005_meetings_db.py | M36_S01_T005_DISPOSABLE_TEST_DATABASE | fmcg_m36_s01_t005_69961b295cfefc0bf55a8386 | PASS | 3 passed in 5.99s |
| test_m36_s02_sales_intelligence_db.py | M36_S02_DISPOSABLE_TEST_DATABASE | fmcg_m36_s02_e08e140701e777dbea82f3e9 | PASS | 1 passed in 5.20s |
| test_m36_s02_t001_lead_capture_db.py | M36_S02_DISPOSABLE_TEST_DATABASE | fmcg_m36_s02_b7065b9931f22b9d36bf25eb | PASS | 1 passed, 76 warnings in 24.02s |
| test_m36_s02_t005_bounce_db.py | M36_S02_T005B_DISPOSABLE_TEST_DATABASE | fmcg_m36_s02_t005b_30805b15ca57d112578b1b92 | PASS | 1 passed in 6.04s |
| test_m36_s02_t005_campaigns_db.py | M36_S02_DISPOSABLE_TEST_DATABASE | fmcg_m36_s02_fc14599d857baea52a0f6da7 | PASS | 2 passed, 76 warnings in 22.44s |
| test_m36_s03_customer_timeline_db.py | M36_S03_DISPOSABLE_TEST_DATABASE | fmcg_m36_s03_31b0cdd9db2a37cf2d8d9a32 | PASS | 1 passed in 8.94s |
| test_m36_s03_t001_document_links_db.py | M36_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m36_s03_t001_edc21f808365811e46192ed5 | PASS | 2 passed in 7.84s |
| test_m36_s03_t003_quick_notes_db.py | M36_S03_T003_DISPOSABLE_TEST_DATABASE | fmcg_m36_s03_t003_b3399a6fe55abbb284fcb3a7 | PASS | 1 passed in 7.68s |
| test_m36_s03_t004_workflow_designer_db.py | M36_S03_T004_DISPOSABLE_TEST_DATABASE | fmcg_m36_s03_t004_37c77210cd1b963cccd3b4d9 | PASS | 1 passed in 11.23s |
| test_m36_s03_t005_live_chat_db.py | M36_S03_T005_DISPOSABLE_TEST_DATABASE | fmcg_m36_s03_t005_5148da875ccd033b34b4dac2 | PASS | 1 passed in 10.15s |
| test_m36_s04_t001_copilot_db.py | M36_S04_T001_DISPOSABLE_TEST_DATABASE | fmcg_m36_s04_t001_5608cd839f4a67b4c621379a | PASS | 1 passed in 8.63s |
| test_m36_s04_t002_telephony_db.py | M36_S04_T002_DISPOSABLE_TEST_DATABASE | fmcg_m36_s04_t002_63715d63f2c19fecfea4f21c | PASS | 1 passed, 5 warnings in 8.96s |
| test_m36_s04_t004_portal_ticket_files_db.py | M36_S04_T004_DISPOSABLE_TEST_DATABASE | fmcg_m36_s04_t004_d057c60f45071350eb1fe493 | PASS | 1 passed in 12.21s |
| test_m36_s04_t005_kb_db.py | M36_S04_DISPOSABLE_TEST_DATABASE | fmcg_m36_s04_10058d391e077035f038f24e | PASS | 1 passed, 77 warnings in 38.50s |
| test_m36_s05_t001_attribution_db.py | M36_S05_T001_DISPOSABLE_TEST_DATABASE | fmcg_m36_s05_t001_8f3a09d82cdcc6be7d7c82f5 | PASS | 1 passed in 8.05s |
| test_m36_s05_t002_landing_ab_db.py | M36_S05_T002_DISPOSABLE_TEST_DATABASE | fmcg_m36_s05_t002_56262360de6c66dae50620be | PASS | 1 passed in 12.25s |
| test_m36_s05_t003_integration_console_db.py | M36_S05_T003_DISPOSABLE_TEST_DATABASE | fmcg_m36_s05_t003_0b83a3003a0693c6c6870b99 | PASS | 2 passed in 8.70s |
| test_m36_s05_t004_conversation_intel_db.py | M36_S05_T004_DISPOSABLE_TEST_DATABASE | fmcg_m36_s05_t004_e923da65de905867ee1ea2a9 | PASS | 1 passed in 8.07s |
| test_m36_s05_t005_abm_db.py | M36_S05_T005_DISPOSABLE_TEST_DATABASE | fmcg_m36_s05_t005_901b8b182c8dc399ea0e2dbc | PASS | 1 passed, 1 warning in 8.40s |
| test_m37_s03_t001_web_push_db.py | M37_S03_T001_DISPOSABLE_TEST_DATABASE | fmcg_m37_s03_t001_7a8dd74abccab50b47051db9 | PASS | 1 passed, 2 warnings in 7.21s |
| test_m37_s04_barcode_material_flow_db.py | M37_S04_DISPOSABLE_TEST_DATABASE | fmcg_m37_s04_a5dae1b25198a5c462c383d9 | PASS | 3 passed, 14 warnings in 8.63s |
| test_m38_clamav_scan_db.py | M38_AV_DISPOSABLE_TEST_DATABASE | fmcg_m38_av_1324694bdc4a90e04212a65c | PASS | 2 passed, 75 warnings in 23.48s |
| test_m38_s01_distributor_portal_db.py | M38_S01_DISPOSABLE_TEST_DATABASE | fmcg_m38_s01_6868d9896e26b0756551bc7d | PASS | 6 passed, 114 warnings in 32.96s |
| test_m38_s02_field_app_db.py | M38_S02_DISPOSABLE_TEST_DATABASE | fmcg_m38_s02_eca166dfcf63af9e7938431c | PASS | 1 passed, 77 warnings in 19.50s |
| test_m38_s04_ess_self_db.py | M38_S04_DISPOSABLE_TEST_DATABASE | fmcg_m38_s04_7cc16626f32413def5ff49af | PASS | 1 passed, 104 warnings in 21.22s |
| test_m38_s05_supplier_portal_db.py | M38_S05_DISPOSABLE_TEST_DATABASE | fmcg_m38_s05_2a4dcee8d82589a4d93865ea | PASS | 1 passed, 75 warnings in 22.26s |
| test_m38_s06_scan_pick_putaway_db.py | M38_S06_DISPOSABLE_TEST_DATABASE | fmcg_m38_s06_fa45b78d9317758235f74c3f | PASS | 3 passed, 75 warnings in 20.44s |
| test_m39_cbk_rates_db.py | M39_CBK_DISPOSABLE_TEST_DATABASE | fmcg_m39_cbk_0cfd27b16b0e99ffbccab46a | PASS | 3 passed in 4.87s |
| test_m39_invoicing_db.py | M39_INV_DISPOSABLE_TEST_DATABASE | fmcg_m39_inv_54dc2afd437cb58fd1bfa435 | PASS | 6 passed in 8.45s |
| test_m39_payroll_gl_db.py | M39_PAY_DISPOSABLE_TEST_DATABASE | fmcg_m39_pay_fe4c7758198994f61d38be7a | PASS | 10 passed, 2 warnings in 7.49s |
| test_m39_screen_endpoints_db.py | M39_S01_DISPOSABLE_TEST_DATABASE | fmcg_m39_s01_e1e224c0c1bc0ef0c466e029 | PASS | 2 passed, 75 warnings in 22.73s |
| test_m40_review_fixes_db.py | M40_S02_T001_DISPOSABLE_TEST_DATABASE | fmcg_m40_s02_t001_a5bdc152ae1a1595a623b3e6 | PASS | 1 passed, 79 warnings in 19.93s |
| test_m40_s01_t001_feedback_loyalty_db.py | M40_S01_T001_DISPOSABLE_TEST_DATABASE | fmcg_m40_s01_t001_ff915aabebd417240aaa0c52 | PASS | 1 passed, 5 warnings in 6.69s |
| test_m40_s01_t002_technician_jobs_db.py | M40_S01_T002_DISPOSABLE_TEST_DATABASE | fmcg_m40_s01_t002_a0daa03057861c7e2f48ab9f | PASS | 1 passed in 5.99s |
| test_m40_s01_t004_shelf_check_db.py | M40_S01_T004_DISPOSABLE_TEST_DATABASE | fmcg_m40_s01_t004_4f826f1c5c511009bd9aa7c4 | PASS | 1 passed in 5.53s |
| test_m40_s02_t001_approval_inbox_db.py | M40_S02_T001_DISPOSABLE_TEST_DATABASE | fmcg_m40_s02_t001_7a10f4ce2259fe074ca5e280 | PASS | 6 passed, 93 warnings in 21.74s |
| test_m40_s02_t001_lookup_db.py | M40_S02_T001_DISPOSABLE_TEST_DATABASE | fmcg_m40_s02_t001_be4d815add6add1771a8bba9 | PASS | 1 passed in 6.40s |
| test_m40_s02_t001_route_guard_db.py | M40_S02_T001_DISPOSABLE_TEST_DATABASE | fmcg_m40_s02_t001_0cb16526fb34852a6dcb8011 | PASS | 2 passed, 75 warnings in 23.29s |
| test_m41_s01_db.py | M41_S01_DISPOSABLE_TEST_DATABASE | fmcg_m41_s01_40f707ef0d670c5fc1d1c30f | PASS | 5 passed, 16 warnings in 10.15s |
| test_m42_business_cards_db.py | M42_DISPOSABLE_TEST_DATABASE | fmcg_m42_c71fbf1518b2390aaaf84add | PASS | 2 passed in 7.38s |
| test_m43_s00_t004_harness.py | M43_S00_T004_DB | m48r_fd6025527e549d691467 | PASS | 16 passed in 6.45s |
| test_m43_s01_t001_t002_oauth_mail_db.py | M43_S01_DB | m48r_3476300ef493a340c000 | PASS | 5 passed in 6.05s |
| test_m43_s01_t003_t004_calendar_sync_db.py | M43_S01_DB | m48r_e5805aa1650cfc255adf | PASS | 6 passed in 6.65s |
| test_m43_s01_t005_booking_db.py | M43_S01_DB | m48r_e332651951575ba8e298 | PASS | 4 passed, 75 warnings in 21.66s |
| test_m43_s01_t006_engagement_db.py | M43_S01_DB | m48r_da64bded550505aa3852 | PASS | 5 passed in 6.42s |
| test_m43_s01_t007_quotas_db.py | M43_S01_DB | m48r_9deceeec8d1506f8e185 | PASS | 1 passed in 6.13s |
| test_m43_s01_t008_t009_voice_db.py | M43_S01_DB | m48r_b3af0369bf1596fccd28 | PASS | 6 passed, 82 warnings in 19.90s |
| test_m43_s01_t010_playbooks_db.py | M43_S01_DB | m48r_c553ee9f49850c5a703f | PASS | 4 passed, 75 warnings in 19.08s |
| test_m43_s01_t011_pipelines_db.py | M43_S01_DB | m48r_1106cbcfe26436aaf5cb | PASS | 1 passed in 6.17s |
| test_m43_s01_t012_deal_score_db.py | M43_S01_DB | m48r_4ac31b0124044e11cffb | PASS | 1 passed in 5.46s |
| test_m43_s01_t013_workspace_db.py | M43_S01_DB | m48r_40b965c6b1d7a2b41bb5 | PASS | 2 passed in 5.29s |
| test_m43_s01_t014_routing_db.py | M43_S01_DB | m48r_ab8247bb636486ae1961 | PASS | 4 passed in 6.04s |
| test_m43_s01_t015_contacts_db.py | M43_S01_DB | m48r_73cf9cb6244d73a3d31c | PASS | 2 passed in 5.56s |
| test_m43_s01_t016_teams_views_db.py | M43_S01_DB | m48r_0cfd54d0e5074e92089c | PASS | 2 passed in 5.32s |
| test_m43_s01_t017_coaching_db.py | M43_S01_DB | m48r_1236466279be74e662d7 | PASS | 1 passed, 2 warnings in 5.57s |
| test_m44_s01_t002_t005_ads.py | M44_DB | m48r_fbc363e1e730aff3d295 | PASS | 6 passed in 7.68s |
| test_m44_s01_t006_t008_social.py | M44_DB | m48r_bb27d829e8e5190951d0 | PASS | 6 passed in 6.82s |
| test_m44_s01_t009_web_analytics_db.py | M44_DB | m48r_f05cd4a81f751b072d06 | PASS | 2 passed in 5.21s |
| test_m44_s01_t010_audiences_db.py | M44_DB | m48r_cbc2e73b43045f644a99 | PASS | 2 passed in 6.79s |
| test_m44_s01_t011_deliverability_db.py | M44_DB | m48r_512a62a753538c359137 | PASS | 4 passed in 5.85s |
| test_m44_s01_t012_governance_db.py | M44_DB | m48r_5b60adfbfe004e2cc62e | PASS | 4 passed in 7.34s |
| test_m44_s01_t013_messaging.py | M44_DB | m48r_1952e58569168d18a63f | PASS | 4 passed, 75 warnings in 20.36s |
| test_m44_s01_t014_residuals.py | M44_DB | m48r_916ff5b48fb7b1bd003f | PASS | 2 passed, 77 warnings in 19.28s |
| test_m45_s01_t001_t003_customer_data.py | M45_DB | m48r_80bc557f3b40728830d0 | PASS | 3 passed in 6.70s |
| test_m45_s01_t004_t006_customer_intel.py | M45_DB | m48r_cd5f1eb6346a552df086 | PASS | 5 passed in 7.10s |
| test_m45_s01_t007_service_agent.py | M45_DB | m48r_ffe0aba96730cfdd0a75 | PASS | 2 passed in 6.60s |
| test_m45_s01_t008_t009_agents.py | M45_DB | m48r_05053a59b67adb22507d | PASS | 4 passed, 13 warnings in 6.54s |
| test_m45_s01_t010_dedupe_merge.py | M45_DB | m48r_d07b5759d7b156d2caff | PASS | 3 passed in 6.93s |
| test_m45_s01_t011_data_sync.py | M45_DB | m48r_e488360fadef16d32217 | PASS | 4 passed, 75 warnings in 20.30s |
| test_m45_s01_t012_t022_tokens_addin_mcp.py | M45_DB | m48r_682eb4bb47681c6ccd55 | PASS | 3 passed, 76 warnings in 22.23s |
| test_m45_s01_t013_sales_docs.py | M45_DB | m48r_89152b609bfa4cc0628b | PASS | 1 passed, 75 warnings in 19.79s |
| test_m45_s01_t014_cpq.py | M45_DB | m48r_537704629ba9f9879f28 | PASS | 2 passed, 77 warnings in 20.82s |
| test_m45_s01_t015_custom_objects.py | M45_DB | m48r_ee60b5cb2035586c0aa9 | PASS | 3 passed in 5.01s |
| test_m45_s01_t016_sso.py | M45_DB | m48r_6cb97ede6bd1618ce331 | PASS | 1 passed, 75 warnings in 19.86s |
| test_m45_s01_t017_sensitive.py | M45_DB | m48r_04e0b9c54e3ac219e484 | PASS | 2 passed, 79 warnings in 21.00s |
| test_m45_s01_t018_config_bundle.py | M45_DB | m48r_38692f849a024427e1de | PASS | 1 passed, 4 warnings in 6.42s |
| test_m45_s01_t019_service_desk.py | M45_DB | m48r_fc01d6fb5dadedbb924f | PASS | 2 passed, 83 warnings in 22.47s |
| test_m45_s01_t020_warehouse_export.py | M45_DB | m48r_c891317b4868aa3e0a73 | PASS | 2 passed, 2 warnings in 9.38s |
| test_m45_s01_t021_payment_links.py | M45_DB | m48r_149d5f9caaac132f480b | PASS | 1 passed, 75 warnings in 20.13s |
| test_m45_s01_t023_impersonation.py | M45_DB | m48r_12f81be3c297982bfa49 | PASS | 2 passed, 80 warnings in 21.54s |
| test_m45_s01_t024_carryovers.py | M45_DB | m48r_3d32543127777998dc53 | PASS | 5 passed in 5.63s |
| test_m46_s01_content_hub.py | M46_DB | m48r_3472ccaf4101547eb480 | PASS | 7 passed, 82 warnings in 40.66s |
| test_m46_s01_t008_carryovers.py | M46_DB | m48r_62470bec0bedbaf37ddd | PASS | 4 passed, 9 warnings in 6.79s |
| test_m47_s01_t002_integrated_flow.py | M46_DB | m48r_f6d5a80397d0e55bb2d0 | PASS | 5 passed, 102 warnings in 29.90s |
| test_m47_s01_t003_audit_fixes.py | M46_DB | m48r_6a1c1d703eeca0186293 | PASS | 8 passed, 80 warnings in 27.32s |
| test_m47_s01_t005_followups.py | M46_DB | m48r_85f99d4d8b04a7111b80 | PASS | 4 passed, 75 warnings in 19.53s |
| test_m47_s01_t005_review_fixes.py | M46_DB | m48r_8cec02ca228791630d11 | PASS | 12 passed, 77 warnings in 25.36s |
| test_m47_s01_t006_carryovers.py | M46_DB | m48r_75a9f76a73b77a216715 | PASS | 3 passed, 76 warnings in 19.03s |
| test_m47_s01_t007_content_hub_depth.py | M46_DB | m48r_c082bea6cc861ed913d5 | PASS | 8 passed, 76 warnings in 32.20s |
| test_m47_s01_t008_automation_data.py | M46_DB | m48r_0c556babb64b927049f3 | PASS | 9 passed in 8.64s |
| test_m47_s01_t009_sales_depth.py | M46_DB | m48r_3f21bff04cdf7965e64b | PASS | 8 passed, 81 warnings in 27.92s |
| test_m47_s01_t010_platform_depth.py | M46_DB | m48r_0fdb0936d5a4de46a556 | PASS | 11 passed, 79 warnings in 30.36s |
| test_m47_s01_t011_datasets.py | M46_DB | m48r_c28e227169883ed3c26a | PASS | 3 passed, 76 warnings in 22.73s |
| test_m47_s01_t011_event_tags.py | M46_DB | m48r_0f8cd48fa963a8852eb2 | PASS | 2 passed, 75 warnings in 19.35s |
| test_m48_s01_t001_meta_ads.py | M48_DB | m48r_762f5b2e5cf16a5f99c1 | FAIL | 1 failed, 12 passed, 76 warnings in 41.79s |
| test_m48_s01_t002_google_ads.py | M48_DB | m48r_bd987d99d2c1e5ff6ba6 | PASS | 7 passed, 76 warnings in 26.86s |
| test_m48_s01_t003_linkedin_ads.py | M48_DB | m48r_d0c7369c1652e1293515 | PASS | 6 passed, 76 warnings in 25.87s |
| test_m48_s01_t004_tiktok_ads.py | M48_DB | m48r_70dfb0c7d104b66b6d74 | PASS | 7 passed, 76 warnings in 30.21s |
| test_m48_s01_t005_social_publish_state.py | M48_DB | m48r_489375248232a5ce8dae | PASS | 11 passed in 8.12s |
| test_m48_s01_t006_brand_context.py | M48_DB | m48r_25a221d4758237b4ba24 | PASS | 6 passed, 4 warnings in 8.01s |
| test_m48_s01_t007_snowflake.py | M48_DB | m48r_9a7d3c1ef99e0e681052 | PASS | 12 passed, 75 warnings in 25.36s |
| test_m48_s01_t008_bigquery.py | M48_DB | m48r_c9c13febc6a455f8a1d0 | PASS | 10 passed in 8.16s |
| test_m48_s01_t009_esign_providers.py | M48_DB | m48r_52000569bd267a7ef7ad | PASS | 11 passed, 77 warnings in 29.50s |
| test_m48_s01_t010_card_payments.py | M48_DB | m48r_73a6bfb442cc2e244ac2 | PASS | 10 passed, 75 warnings in 27.77s |
| test_m48_s01_t013_mobile_admin_permissions.py | M48_DB | m48r_f6399e3129e200855096 | PASS | 1 passed, 80 warnings in 25.62s |
| test_m48_s01_t014_scan_flows.py | M48_DB | m48r_801b3e272d7233c15e9d | PASS | 3 passed, 77 warnings in 22.25s |
| test_m48_s01_t018_t019_transfer_replay_count_ambiguity.py | M48_DB | m48r_a251de414ead25dd80c8 | PASS | 5 passed, 76 warnings in 21.14s |
| test_m48_s01_t021_discount_levels.py | M48_DB | m48r_d8140888d48bd4ed9975 | PASS | 1 passed, 8 warnings in 7.47s |
| test_m48_s01_t022_consent_outbound.py | M48_DB | m48r_7fc755d8119730d87cb8 | PASS | 7 passed in 7.39s |
| test_m48_s01_t023_crm_authz_ai.py | M48_DB | m48r_aed2d0dc1a04dd089780 | PASS | 7 passed, 1 warning in 7.18s |
| test_m48_s01_t024_field_persona.py | M48_DB | m48r_0d3fc5e2645b7a9f4035 | PASS | 4 passed, 86 warnings in 20.76s |
| test_m49_s01_t001_recurring_meetings.py | M49_DB | m48r_db35862d73f0a3f66e9c | PASS | 16 passed in 30.13s |
| test_m49_s01_t002_calendar_webhooks.py | M49_DB | m48r_5b3438af23dda76dc8f3 | PASS | 18 passed in 28.79s |
| test_m49_s01_t003_shared_mailboxes.py | M49_DB | m48r_4905aae73e888b9bfa19 | PASS | 5 passed in 13.39s |
| test_m49_s01_t004_contact_center.py | M49_DB | m48r_243a65df44d6916959b6 | PASS | 14 passed, 27 warnings in 21.38s |
| test_m49_s01_t005_transcription.py | M49_DB | m48r_bbbc8431aef8e6930823 | PASS | 11 passed, 14 warnings in 17.68s |
| test_m49_s01_t006_ads_lifecycle.py | M48_DB M49_DB | m48r_dd861a82121a91a08af0 | PASS | 5 passed, 76 warnings in 50.07s |
| test_m49_s01_t007_facebook_instagram.py | M49_DB | m48r_3480d742a166d66998a3 | PASS | 10 passed in 9.63s |
| test_m49_s01_t008_linkedin.py | M49_DB | m48r_8d96dfd4a293c1541582 | FAIL | 1 failed, 7 passed in 8.62s |
| test_m49_s01_t009_youtube_x_tiktok.py | M49_DB | m48r_2ae3eda628901d7d0afd | PASS | 11 passed in 9.94s |
| test_m49_s01_t010_listening_moderation.py | M49_DB | m48r_cb9e7f85a03f64275984 | PASS | 8 passed in 8.90s |
| test_m49_s01_t011_audience_lifecycle.py | M48_DB M49_DB | m48r_75866c6af04d5cd48f61 | PASS | 7 passed, 76 warnings in 49.69s |
| test_m49_s01_t012_marketing_studio.py | M48_DB M49_DB | m48r_b42d2d3dbad3b0bc020f | PASS | 2 passed, 77 warnings in 25.73s |
| test_m49_s01_t013_review_fixes.py | M48_DB M49_DB | m48r_3f4370b710f8f12fcfa7 | PASS | 26 passed, 76 warnings in 38.77s |
| test_m50_s01_t001_prospecting_agent.py | M50_DB | m48r_3843fb258db573127332 | PASS | 2 passed in 8.48s |
| test_m50_s01_t002_research.py | M50_DB | m48r_e968e4f70f28622db41d | PASS | 5 passed in 8.51s |
| test_m50_s01_t003_enrichment.py | M50_DB | m48r_413b00417bd8cc6cee75 | PASS | 3 passed in 8.17s |
| test_m50_s01_t004_intent_feed.py | M50_DB | m48r_9c5757a995c6ebb293a7 | PASS | 1 passed in 8.00s |
| test_m50_s01_t005_service_agent.py | M50_DB | m48r_77a9afda19086243ab4a | PASS | 18 passed, 75 warnings in 38.75s |
| test_m50_s01_t006_support_qa.py | M50_DB | m48r_924ad0e73c6847e0b450 | PASS | 5 passed, 81 warnings in 30.15s |
| test_m50_s01_t007_agent_workflow.py | M50_DB | m48r_d07f1046485dc5298737 | PASS | 15 passed, 19 warnings in 8.60s |
| test_m50_s01_t008_budget_concurrency.py | M50_DB | m48r_f4a2224e017cba28501c | PASS | 15 passed, 12 warnings in 11.18s |
| test_m50_s01_t009_common_data_sync.py | M50_DB | m48r_6b4576d09f1d5ce4be70 | PASS | 9 passed in 8.55s |
| test_m50_s01_t010_parquet_ocr.py | M50_DB | m48r_1d30cd77e869d3304c14 | PASS | 7 passed in 9.68s |
| test_m50_s01_t010_saml.py | M50_DB | m48r_dcb880409322162e802d | PASS | 4 passed, 84 warnings in 6.95s |
| test_m50_s01_t011_addin.py | M50_DB | m48r_6bc3cfdbe07e16c6355c | PASS | 13 passed, 23 warnings in 10.73s |
| test_m50_s01_t012_ai_eval.py | M50_DB | m48r_b195242547e58e980288 | PASS | 21 passed in 7.05s |
| test_m50_s01_t013_review_fixes.py | M50_DB | m48r_e5889770d4113b0e7f85 | PASS | 18 passed, 9 warnings in 10.60s |
| test_m51_s01_t001_layout_editor.py | M51_DB | m48r_092f8ef7a2515ffd36e1 | PASS | 1 passed, 76 warnings in 21.82s |
| test_m51_s01_t003_gsc.py | M51_DB | m48r_6245ef2d371bcba3c2d5 | PASS | 6 passed in 13.33s |
| test_m51_s01_t004_seo_crawler.py | M51_DB | m48r_37d03481d60bd9680c49 | PASS | 7 passed in 12.45s |
| test_m51_s01_t005_aeo.py | M51_DB | m48r_f1b1da12fc053bebc874 | PASS | 5 passed in 10.35s |
| test_m51_s01_t006_images.py | M51_DB | m48r_3769e1928679d23ab740 | PASS | 6 passed in 9.08s |
| test_m51_s01_t007_media.py | M51_DB | m48r_99f9e104eeb7ddb37aa2 | PASS | 3 passed in 9.23s |
| test_m51_s01_t009_visitor_verify.py | M51_DB | m48r_823a1e419bb4300ac1b4 | PASS | 7 passed in 16.70s |
| test_m51_s01_t010_storage.py | M51_DB | m48r_ccb040a097a2603d2aba | PASS | 4 passed, 1 skipped in 10.18s |
| test_m51_s01_t011_review_fixes.py | M51_DB | m48r_3e542f53b4c8a2c022c3 | PASS | 25 passed, 76 warnings in 45.10s |
| test_m52_ads_creative_formats.py | M48_DB | m48r_c103407fd85d66f4210c | FAIL | 2 failed, 27 passed in 4.46s |
| test_m52_re22_flutterwave.py | M48_DB | m48r_5ea3925ed34bc972b5e3 | PASS | 8 passed in 9.99s |
| test_m52_re22_mpesa_reversal.py | M52_DB | m48r_a0c10a7d85dadeb03d63 | PASS | 3 passed in 5.79s |
| test_m52_rf_crm2_custom_fields.py | M52_DB | m48r_07c0f8cf0dabbb606ae4 | PASS | 2 passed, 26 warnings in 6.54s |
| test_m52_rf_crm3_merge_history.py | M52_DB | m48r_b55752b4a010f52f171f | PASS | 2 passed in 5.41s |
| test_m52_rf_lg3_collection_self_confirm.py | M52_DB | m48r_2152377658136488f12c | PASS | 1 passed, 75 warnings in 17.69s |
| test_m52_rf_mf2_mrp_shortfall_to_pr.py | M52_DB | m48r_78b567c33372d714af5b | PASS | 1 passed in 6.17s |
| test_m52_rf_mk1_campaign_chain.py | M52_DB | m48r_261c62bd7759754453fa | PASS | 1 passed in 6.99s |
| test_m52_rf_mk2_sms_optout.py | M52_DB | m48r_aceb6d0402694c0aae56 | PASS | 3 passed in 4.90s |
| test_m52_rf_mk2_whatsapp_consent.py | M52_DB | m48r_e668be760f95709ece8c | PASS | 1 passed in 6.98s |
| test_m52_rf_mk4_send_time_suppression.py | M52_DB | m48r_acf308c38ae9dff090cb | PASS | 1 passed in 6.21s |
| test_m52_rf_sa1_sequence_bounce.py | M52_DB | m48r_f036f373cac7ebc9e470 | PASS | 1 passed in 5.78s |
| test_m52_rf_sa3_routing_unavailable.py | M52_DB | m48r_bc632577dcf9375aaf07 | PASS | 1 passed in 5.54s |
| test_m52_rf_sa5_workflow_crash_resume.py | M52_DB | m48r_a98d3ebda8bc1a3a24b4 | PASS | 1 passed in 6.08s |
| test_m52_rf_se4_populated_downgrade.py | M52_DB | m48r_c5fa0679a4c5ff608dcd | FAIL | 1 failed in 6.62s |
| test_m52_rf_sv1_portal_reply_reopens.py | M52_DB | m48r_88566f72c93b760ead28 | PASS | 1 passed in 5.55s |
| test_m52_rf_sv5_sla_escalation_once.py | M52_DB | m48r_e9c885dba8d77f1f00cc | PASS | 1 passed, 2 warnings in 5.61s |
| test_m52_s01_t003_closeout_db.py | M52_DB | m48r_131045a31a51542fcf52 | PASS | 7 passed in 13.82s |
| test_m52_s01_t003_followups_db.py | M52_DB | m48r_4ee3349a5a93be6eba4e | PASS | 11 passed in 20.47s |
| test_m52_s01_t003_job_claims.py | M52_DB | m48r_8885ced204d9d7acdd70 | PASS | 6 passed in 7.12s |
| test_m52_s01_t004_dead_letter_db.py | M52_DB | m48r_7a63aafa1644558ee103 | PASS | 6 passed in 11.41s |
| test_m52_s01_t006_authz_db.py | M52_DB | m48r_36c3d5b5c18101c23b9d | PASS | 8 passed, 83 warnings in 22.05s |
| test_m52_s01_t013_integrated_regression.py | M52_DB | m48r_9ac5b96bdecdf717d6d0 | PASS | 4 passed, 89 warnings in 26.90s |
| test_m52_s01_t016_fifo_cogs_returns_db.py | M52_DB | m48r_469ce8e8da4921564b1b | PASS | 4 passed in 7.21s |
| test_m52_s01_t016_mpesa_so_db.py | M52_DB | m48r_94d572c244594c5b373d | PASS | 7 passed in 7.05s |
| test_m52_s01_t016_review_fixes_db.py | M52_DB | m48r_211abea8b82e3f9f18b9 | PASS | 14 passed in 18.79s |
| test_m52_s01_t017_tenancy_db.py | M52_T017_DB | m48r_b997a4a0c9d0bc4ca815 | FAIL | 1 failed, 44 passed, 83 warnings in 67.34s (0:01:07) |
| test_m52_social_state_machines.py | M49_DB | m48r_7d30668699298f7751fd | FAIL | 1 failed, 12 passed in 9.88s |
| test_waste_recipe_standard_loss_db.py | M21_DISPOSABLE_TEST_DATABASE | fmcg_m21_s02_t003_672be8778f0234a43640f4d0 | PASS | 1 passed in 0.83s |

TOTAL files=297 ERROR=3 FAIL=10 PASS=284
