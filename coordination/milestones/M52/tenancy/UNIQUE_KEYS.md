# Unique keys per company (M52.S01.T017)

495 unique constraints / indexes became unique per `(company_id, key)` under the **same name** (so `ON CONFLICT ON CONSTRAINT <name>` keeps working; column-list `ON CONFLICT (cols)` targets were updated to include `company_id`).
9 natural primary keys became `(company_id, key)`. Surrogate uuid primary keys are unchanged. 0 keys already included `company_id`. 67 stay global, with the reason shown.

## Stay global

| table | index / constraint | columns | reason |
|---|---|---|---|
| `accounting_posting_batches` | `uq_accounting_posting_batches_idempotency_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `ads_accounts` | `uq_ads_account_provider_ext` | `provider, external_id` | public/provider/idempotency key looked up without a company: stays global |
| `ads_campaign_nodes` | `ads_campaign_nodes_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `ads_drafts` | `ads_drafts_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `ads_mutations` | `ads_mutations_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `ai_agent_jobs` | `ai_agent_jobs_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `ai_budget_reservations` | `ai_budget_reservations_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `ai_decision_logs` | `ix_ai_decision_logs_idempotency_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `booking_page_bookings` | `booking_page_bookings_manage_token_hash_key` | `manage_token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `booking_pages` | `booking_pages_slug_key` | `slug` | public/provider/idempotency key looked up without a company: stays global |
| `calendar_webhook_receipts` | `uq_cal_receipt` | `subscription_id, dedupe_key` | public/provider/idempotency key looked up without a company: stays global |
| `card_payments` | `card_payments_merchant_reference_key` | `merchant_reference` | public/provider/idempotency key looked up without a company: stays global |
| `card_payments` | `card_payments_order_tracking_id_key` | `order_tracking_id` | public/provider/idempotency key looked up without a company: stays global |
| `cash_collections` | `cash_collections_client_ref_key` | `client_ref` | public/provider/idempotency key looked up without a company: stays global |
| `chat_channels` | `ix_chat_channels_slug` | `slug` | public/provider/idempotency key looked up without a company: stays global |
| `cms_experiment_events` | `uq_cms_exp_event` | `experiment_id, visitor_hash, kind` | public/provider/idempotency key looked up without a company: stays global |
| `cms_table_rows` | `uq_cms_row_slug` | `table_id, slug` | public/provider/idempotency key looked up without a company: stays global |
| `crm_channel_messages` | `uq_crm_channel_message_ext` | `channel, external_id` | public/provider/idempotency key looked up without a company: stays global |
| `crm_chat_sessions` | `crm_chat_sessions_token_hash_key` | `token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `crm_customer_mappings` | `uq_crm_customer_mappings_provider_external` | `crm_provider, external_crm_id` | public/provider/idempotency key looked up without a company: stays global |
| `crm_deal_plans` | `crm_deal_plans_share_token_hash_key` | `share_token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `crm_document_links` | `crm_document_links_token_hash_key` | `token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `crm_landing_events` | `uq_crm_landing_event_once` | `page_id, visitor_hash, kind` | public/provider/idempotency key looked up without a company: stays global |
| `crm_landing_pages` | `ix_crm_landing_pages_slug` | `slug` | public/provider/idempotency key looked up without a company: stays global |
| `crm_lead_forms` | `ix_crm_lead_forms_slug` | `slug` | public/provider/idempotency key looked up without a company: stays global |
| `crm_outbound_messages` | `crm_outbound_messages_dedupe_key_key` | `dedupe_key` | public/provider/idempotency key looked up without a company: stays global |
| `doc_share_links` | `doc_share_links_token_hash_key` | `token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `ecommerce_order_mappings` | `uq_ecommerce_order_mappings_platform_order` | `source_platform, external_order_id` | public/provider/idempotency key looked up without a company: stays global |
| `employee_business_cards` | `employee_business_cards_slug_key` | `slug` | public/provider/idempotency key looked up without a company: stays global |
| `esign_envelopes` | `esign_envelopes_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `ess_accounts` | `ess_accounts_employee_id_key` | `employee_id` | referenced by a foreign key: stays global |
| `field_audits` | `field_audits_client_ref_key` | `client_ref` | public/provider/idempotency key looked up without a company: stays global |
| `integration_mpesa_transactions` | `ix_integration_mpesa_transactions_checkout_request_id` | `checkout_request_id` | public/provider/idempotency key looked up without a company: stays global |
| `iot_ingest_messages` | `uq_iot_ingest_messages_accepted` | `source, message_id` | public/provider/idempotency key looked up without a company: stays global |
| `kb_articles` | `ix_kb_articles_slug` | `slug` | public/provider/idempotency key looked up without a company: stays global |
| `kb_categories` | `ix_kb_categories_slug` | `slug` | public/provider/idempotency key looked up without a company: stays global |
| `m49_social_optouts` | `uq_m49_social_optout` | `network, author_hash` | public/provider/idempotency key looked up without a company: stays global |
| `m49_social_webhook_events` | `uq_m49_social_webhook_event` | `source, event_hash` | public/provider/idempotency key looked up without a company: stays global |
| `m51_image_jobs` | `uq_m51_image_idem` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `m51_visitor_verifications` | `m51_visitor_verifications_token_hash_key` | `token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `m52_dead_letters` | `m52_dead_letters_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `mail_feedback_events` | `uq_mail_feedback_event` | `provider, event_id` | public/provider/idempotency key looked up without a company: stays global |
| `material_flow_transactions` | `material_flow_transactions_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `material_flow_transactions` | `uq_material_flow_transactions_idempotency_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `meeting_calendar_feeds` | `meeting_calendar_feeds_token_hash_key` | `token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `mkt_customer_interactions` | `mkt_customer_interactions_client_ref_key` | `client_ref` | public/provider/idempotency key looked up without a company: stays global |
| `mkt_customer_interactions` | `uq_mkt_customer_interactions_client_ref` | `client_ref` | public/provider/idempotency key looked up without a company: stays global |
| `nps_survey_links` | `nps_survey_links_token_hash_key` | `token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `operational_posting_events` | `uq_operational_posting_events_idempotency_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `pay_links` | `pay_links_token_hash_key` | `token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `payments` | `uq_payments_idem` | `invoice_id, created_by_id, idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `production_consumptions` | `ix_production_consumptions_idempotency_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `purchase_payments` | `uq_purchase_payments_idem` | `invoice_id, created_by_id, idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `sales_video_messages` | `sales_video_messages_token_hash_key` | `token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `sd_surveys` | `sd_surveys_token_hash_key` | `token_hash` | public/provider/idempotency key looked up without a company: stays global |
| `sf_activity_logs` | `uq_sf_activity_logs_actor_idempotency` | `work_order_id, actor_user_id, idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `sf_downtime_logs` | `uq_sf_downtime_logs_creator_start_idempotency` | `created_by_user_id, start_idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `social_channels` | `uq_social_channel_network_ext` | `network, external_id` | public/provider/idempotency key looked up without a company: stays global |
| `social_items` | `uq_social_item_network_ext` | `network, external_id` | public/provider/idempotency key looked up without a company: stays global |
| `social_posts` | `social_posts_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `stock_movements` | `stock_movements_idempotency_key_key` | `idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `trace_blockchain_anchors` | `ix_trace_blockchain_anchors_public_qr_token` | `public_qr_token` | public/provider/idempotency key looked up without a company: stays global |
| `van_mpesa_payments` | `van_mpesa_payments_checkout_request_id_key` | `checkout_request_id` | public/provider/idempotency key looked up without a company: stays global |
| `visit_logs` | `visit_logs_client_ref_key` | `client_ref` | public/provider/idempotency key looked up without a company: stays global |
| `web_events` | `uq_web_event_visitor_event` | `visitor_hash, event_id` | public/provider/idempotency key looked up without a company: stays global |
| `webhook_event_logs` | `uq_webhook_event_idempotency` | `event_code, idempotency_key` | public/provider/idempotency key looked up without a company: stays global |
| `webhook_inbound_endpoints` | `ix_webhook_inbound_endpoints_endpoint_path` | `endpoint_path` | public/provider/idempotency key looked up without a company: stays global |

## Converted (original definition)

| table | name | kind | original definition |
|---|---|---|---|
| `accounting_period_close_checks` | `uq_accounting_period_close_check` | unique_constraint | `UNIQUE (period_id, check_code)` |
| `accounting_periods` | `uq_accounting_period_ym` | unique_constraint | `UNIQUE (period_ym)` |
| `accounting_posting_batches` | `uq_accounting_posting_batches_source` | unique_constraint | `UNIQUE (source_module, source_event, source_id)` |
| `ads_campaign_days` | `uq_ads_campaign_day` | unique_constraint | `UNIQUE (account_id, campaign_id, day)` |
| `ads_conversion_uploads` | `uq_ads_conversion_upload` | unique_constraint | `UNIQUE (provider, source_type, source_id)` |
| `adv_qc_inspections` | `ix_adv_qc_inspections_qc_id` | unique_index | `CREATE UNIQUE INDEX ix_adv_qc_inspections_qc_id ON public.adv_qc_inspections USING btree (qc_id)` |
| `advanced_bom_lines` | `uq_adv_bom_line_no` | unique_constraint | `UNIQUE (bom_id, line_no)` |
| `advanced_boms` | `ix_advanced_boms_bom_code` | unique_index | `CREATE UNIQUE INDEX ix_advanced_boms_bom_code ON public.advanced_boms USING btree (bom_code)` |
| `advanced_boms` | `uq_advanced_bom_code` | unique_constraint | `UNIQUE (bom_code)` |
| `ai_agent_jobs` | `uq_ai_agent_one_running` | unique_index | `CREATE UNIQUE INDEX uq_ai_agent_one_running ON public.ai_agent_jobs USING btree (agent_id) WHERE ((status)::text = 'RUNNING'::text)` |
| `ai_agent_policies` | `ix_ai_agent_policies_agent_name` | unique_index | `CREATE UNIQUE INDEX ix_ai_agent_policies_agent_name ON public.ai_agent_policies USING btree (agent_name)` |
| `ai_agent_templates` | `ai_agent_templates_name_key` | unique_constraint | `UNIQUE (name)` |
| `ai_agent_versions` | `uq_ai_agent_version` | unique_constraint | `UNIQUE (agent_id, version)` |
| `ai_anomalies` | `ai_anomalies_anomaly_no_key` | unique_constraint | `UNIQUE (anomaly_no)` |
| `ai_approval_policies` | `ix_ai_approval_policies_risk_tier` | unique_index | `CREATE UNIQUE INDEX ix_ai_approval_policies_risk_tier ON public.ai_approval_policies USING btree (risk_tier)` |
| `ai_budget_counters` | `ai_budget_counters_pkey` | primary_key | `PRIMARY KEY (scope_type, scope_id, day)` |
| `ai_eval_case_results` | `uq_ai_eval_case` | unique_constraint | `UNIQUE (run_id, case_id)` |
| `ai_suggestions` | `ai_suggestions_suggestion_no_key` | unique_constraint | `UNIQUE (suggestion_no)` |
| `allergen_cleaning_validations` | `ix_allergen_cleaning_validations_validation_ref` | unique_index | `CREATE UNIQUE INDEX ix_allergen_cleaning_validations_validation_ref ON public.allergen_cleaning_validations USING btree (validation_ref)` |
| `allergen_masters` | `ix_allergen_masters_allergen_code` | unique_index | `CREATE UNIQUE INDEX ix_allergen_masters_allergen_code ON public.allergen_masters USING btree (allergen_code)` |
| `allergen_validation_records` | `ix_allergen_validation_records_validation_no` | unique_index | `CREATE UNIQUE INDEX ix_allergen_validation_records_validation_no ON public.allergen_validation_records USING btree (validation_no)` |
| `allocation_rules` | `allocation_rules_rule_code_key` | unique_constraint | `UNIQUE (rule_code)` |
| `appraisal_periods` | `appraisal_periods_period_code_key` | unique_constraint | `UNIQUE (period_code)` |
| `appraisal_records` | `uq_appraisal_period_employee` | unique_constraint | `UNIQUE (appraisal_period_id, employee_id)` |
| `appraisal_templates` | `appraisal_templates_template_code_key` | unique_constraint | `UNIQUE (template_code)` |
| `aql_sampling_plans` | `ix_aql_sampling_plans_plan_code` | unique_index | `CREATE UNIQUE INDEX ix_aql_sampling_plans_plan_code ON public.aql_sampling_plans USING btree (plan_code)` |
| `arrival_notifications` | `arrival_notifications_shipment_id_key` | unique_constraint | `UNIQUE (shipment_id)` |
| `assets` | `ix_assets_asset_no` | unique_index | `CREATE UNIQUE INDEX ix_assets_asset_no ON public.assets USING btree (asset_no)` |
| `audit_retention_policies` | `audit_retention_policies_module_key` | unique_constraint | `UNIQUE (module)` |
| `bank_api_connections` | `ix_bank_api_connections_connection_no` | unique_index | `CREATE UNIQUE INDEX ix_bank_api_connections_connection_no ON public.bank_api_connections USING btree (connection_no)` |
| `bank_api_transactions` | `uq_bank_api_txn_connection_ref` | unique_constraint | `UNIQUE (connection_id, reference)` |
| `barcode_labels` | `ix_barcode_labels_barcode_value` | unique_index | `CREATE UNIQUE INDEX ix_barcode_labels_barcode_value ON public.barcode_labels USING btree (barcode_value)` |
| `barcode_labels` | `uq_barcode_entity` | unique_constraint | `UNIQUE (entity_type, entity_id)` |
| `batch_lots` | `ix_batch_lots_batch_id` | unique_index | `CREATE UNIQUE INDEX ix_batch_lots_batch_id ON public.batch_lots USING btree (batch_id)` |
| `batch_reconciliations` | `ix_batch_reconciliations_reconciliation_no` | unique_index | `CREATE UNIQUE INDEX ix_batch_reconciliations_reconciliation_no ON public.batch_reconciliations USING btree (reconciliation_no)` |
| `blanket_purchase_agreements` | `ix_blanket_purchase_agreements_bpa_no` | unique_index | `CREATE UNIQUE INDEX ix_blanket_purchase_agreements_bpa_no ON public.blanket_purchase_agreements USING btree (bpa_no)` |
| `boiler_steam_records` | `ix_boiler_steam_records_record_no` | unique_index | `CREATE UNIQUE INDEX ix_boiler_steam_records_record_no ON public.boiler_steam_records USING btree (record_no)` |
| `bom_conversion_profiles` | `uq_bom_conversion_profile_code_version` | unique_constraint | `UNIQUE (profile_code, version_no)` |
| `bom_substitute_groups` | `ix_bom_substitute_groups_group_code` | unique_index | `CREATE UNIQUE INDEX ix_bom_substitute_groups_group_code ON public.bom_substitute_groups USING btree (group_code)` |
| `bom_substitution_decisions` | `uq_bom_substitution_decision_role` | unique_constraint | `UNIQUE (request_id, approver_role)` |
| `br_statements` | `br_statements_statement_no_key` | unique_constraint | `UNIQUE (statement_no)` |
| `brand_assets` | `ix_brand_assets_asset_ref` | unique_index | `CREATE UNIQUE INDEX ix_brand_assets_asset_ref ON public.brand_assets USING btree (asset_ref)` |
| `breakdown_records` | `ix_breakdown_records_breakdown_no` | unique_index | `CREATE UNIQUE INDEX ix_breakdown_records_breakdown_no ON public.breakdown_records USING btree (breakdown_no)` |
| `budgets` | `uq_budget_year_dept_ver` | unique_constraint | `UNIQUE (year, department, version)` |
| `calendar_subscriptions` | `calendar_subscriptions_channel_id_key` | unique_constraint | `UNIQUE (channel_id)` |
| `call_logs` | `ix_call_logs_call_ref` | unique_index | `CREATE UNIQUE INDEX ix_call_logs_call_ref ON public.call_logs USING btree (call_ref)` |
| `call_logs` | `uq_call_logs_provider_session` | unique_index | `CREATE UNIQUE INDEX uq_call_logs_provider_session ON public.call_logs USING btree (provider_session_id) WHERE (provider_session_id IS NOT NULL)` |
| `candidate_pipelines` | `uq_candidate_requisition` | unique_constraint | `UNIQUE (candidate_id, requisition_id)` |
| `candidates` | `candidates_candidate_code_key` | unique_constraint | `UNIQUE (candidate_code)` |
| `candidates` | `candidates_email_key` | unique_constraint | `UNIQUE (email)` |
| `capacity_load_snapshots` | `uq_load_snap_wc_slot` | unique_constraint | `UNIQUE (scenario_id, work_center_id, slot_date, slot_hour)` |
| `card_payments` | `card_payments_collection_id_key` | unique_constraint | `UNIQUE (collection_id)` |
| `card_provider_configs` | `card_provider_configs_provider_key` | unique_constraint | `UNIQUE (provider)` |
| `card_refunds` | `card_refunds_card_payment_id_key` | unique_constraint | `UNIQUE (card_payment_id)` |
| `cash_collections` | `ix_cash_collections_collection_no` | unique_index | `CREATE UNIQUE INDEX ix_cash_collections_collection_no ON public.cash_collections USING btree (collection_no)` |
| `cash_collections` | `uq_cash_collections_mpesa_code_live` | unique_index | `CREATE UNIQUE INDEX uq_cash_collections_mpesa_code_live ON public.cash_collections USING btree (mpesa_code) WHERE ((mpesa_code IS NOT NULL) AND ((status)::text <> 'CANCELLED'::text))` |
| `cc_adjustments` | `ix_cc_adjustments_entry_id` | unique_index | `CREATE UNIQUE INDEX ix_cc_adjustments_entry_id ON public.cc_adjustments USING btree (entry_id)` |
| `cc_plans` | `ix_cc_plans_plan_code` | unique_index | `CREATE UNIQUE INDEX ix_cc_plans_plan_code ON public.cc_plans USING btree (plan_code)` |
| `cc_tasks` | `ix_cc_tasks_task_no` | unique_index | `CREATE UNIQUE INDEX ix_cc_tasks_task_no ON public.cc_tasks USING btree (task_no)` |
| `cd_dup_dismissals` | `uq_cd_dup_dismissal` | unique_constraint | `UNIQUE (entity, a_id, b_id)` |
| `cd_prospects` | `uq_cd_prospect_row` | unique_constraint | `UNIQUE (source_id, row_no)` |
| `cd_sensitive_fields` | `uq_cd_sensitive_field` | unique_constraint | `UNIQUE (entity, field)` |
| `cd_verified_fields` | `uq_cd_verified_field` | unique_constraint | `UNIQUE (customer_id, field)` |
| `certificates_of_analysis` | `ix_certificates_of_analysis_coa_no` | unique_index | `CREATE UNIQUE INDEX ix_certificates_of_analysis_coa_no ON public.certificates_of_analysis USING btree (coa_no)` |
| `cf_definitions` | `uq_cf_code_entity` | unique_constraint | `UNIQUE (field_code, entity_type)` |
| `cf_values` | `uq_cf_value` | unique_constraint | `UNIQUE (custom_field_id, entity_id)` |
| `changeover_matrix` | `uq_changeover_wc_families` | unique_constraint | `UNIQUE (work_center_id, from_family, to_family)` |
| `channel_members` | `uq_channel_member` | unique_constraint | `UNIQUE (channel_id, user_id)` |
| `chart_of_accounts` | `ix_chart_of_accounts_code` | unique_index | `CREATE UNIQUE INDEX ix_chart_of_accounts_code ON public.chart_of_accounts USING btree (code)` |
| `ci_health_snapshots` | `uq_ci_health_snapshot_day` | unique_constraint | `UNIQUE (customer_id, day)` |
| `ci_settings` | `ci_settings_pkey` | primary_key | `PRIMARY KEY (key)` |
| `cms_access_lists` | `cms_access_lists_name_key` | unique_constraint | `UNIQUE (name)` |
| `cms_component_versions` | `uq_cms_component_version` | unique_constraint | `UNIQUE (component_id, version)` |
| `cms_components` | `uq_cms_component_key` | unique_constraint | `UNIQUE (site_id, key)` |
| `cms_ctas` | `uq_cms_cta_key` | unique_constraint | `UNIQUE (site_id, key)` |
| `cms_experiments` | `uq_cms_experiment_key` | unique_constraint | `UNIQUE (page_id, key)` |
| `cms_keywords` | `uq_cms_keyword` | unique_constraint | `UNIQUE (site_id, locale, keyword)` |
| `cms_page_versions` | `uq_cms_page_version` | unique_constraint | `UNIQUE (page_id, version)` |
| `cms_pages` | `uq_cms_page_path` | unique_constraint | `UNIQUE (site_id, locale, path)` |
| `cms_redirects` | `uq_cms_redirect_from` | unique_constraint | `UNIQUE (site_id, from_path)` |
| `cms_site_layouts` | `cms_site_layouts_site_id_key` | unique_constraint | `UNIQUE (site_id)` |
| `cms_sites` | `cms_sites_key_key` | unique_constraint | `UNIQUE (key)` |
| `cms_tables` | `uq_cms_table_key` | unique_constraint | `UNIQUE (site_id, key)` |
| `co_associations` | `uq_co_association` | unique_constraint | `UNIQUE (record_id, target_type, target_id, label)` |
| `co_types` | `co_types_key_key` | unique_constraint | `UNIQUE (key)` |
| `commission_payouts` | `uq_cm_payout_period` | unique_constraint | `UNIQUE (entity_id, period, applies_to)` |
| `commission_rules` | `ix_commission_rules_rule_code` | unique_index | `CREATE UNIQUE INDEX ix_commission_rules_rule_code ON public.commission_rules USING btree (rule_code)` |
| `commission_targets` | `uq_cm_target` | unique_constraint | `UNIQUE (entity_id, period, applies_to)` |
| `commission_txns` | `uq_commission_txn_natural` | unique_index | `CREATE UNIQUE INDEX uq_commission_txn_natural ON public.commission_txns USING btree (COALESCE(sales_order_id, '00000000-0000-0000-0000-000000000000'::uuid), COALESCE(invoice_id, '00000000-0000-0000-0000-000000000000'::uuid), COALESCE(sales_rep_id, '00000000-0000-0000-0000-000000000000'::uuid), COALESCE(distributor_id, '00000000-0000-0000-0000-000000000000'::uuid), COALESCE(is_reversal, false)) WHERE (((sales_order_id IS NOT NULL) OR (invoice_id IS NOT NULL)) AND ((status)::text <> 'VOID_DUPLICATE'::text))` |
| `compressor_records` | `ix_compressor_records_record_no` | unique_index | `CREATE UNIQUE INDEX ix_compressor_records_record_no ON public.compressor_records USING btree (record_no)` |
| `consumer_complaints` | `ix_consumer_complaints_complaint_ref` | unique_index | `CREATE UNIQUE INDEX ix_consumer_complaints_complaint_ref ON public.consumer_complaints USING btree (complaint_ref)` |
| `container_issuances` | `ix_container_issuances_issuance_ref` | unique_index | `CREATE UNIQUE INDEX ix_container_issuances_issuance_ref ON public.container_issuances USING btree (issuance_ref)` |
| `container_types` | `ix_container_types_code` | unique_index | `CREATE UNIQUE INDEX ix_container_types_code ON public.container_types USING btree (code)` |
| `contract_performance` | `uq_contract_perf_period` | unique_constraint | `UNIQUE (contract_id, period)` |
| `contract_versions` | `uq_contract_version` | unique_constraint | `UNIQUE (contract_id, version_no)` |
| `contracts` | `ix_contracts_contract_code` | unique_index | `CREATE UNIQUE INDEX ix_contracts_contract_code ON public.contracts USING btree (contract_code)` |
| `copacking_contracts` | `ix_copacking_contracts_contract_ref` | unique_index | `CREATE UNIQUE INDEX ix_copacking_contracts_contract_ref ON public.copacking_contracts USING btree (contract_ref)` |
| `copacking_runs` | `ix_copacking_runs_run_ref` | unique_index | `CREATE UNIQUE INDEX ix_copacking_runs_run_ref ON public.copacking_runs USING btree (run_ref)` |
| `corrective_actions` | `ix_corrective_actions_ca_no` | unique_index | `CREATE UNIQUE INDEX ix_corrective_actions_ca_no ON public.corrective_actions USING btree (ca_no)` |
| `cost_centers` | `cost_centers_cost_center_code_key` | unique_constraint | `UNIQUE (cost_center_code)` |
| `cpq_approvals` | `uq_cpq_approval_level` | unique_constraint | `UNIQUE (quote_id, level)` |
| `cpq_billing` | `cpq_billing_invoice_id_key` | unique_constraint | `UNIQUE (invoice_id)` |
| `cpq_contract_templates` | `cpq_contract_templates_name_key` | unique_constraint | `UNIQUE (name)` |
| `cpq_quote_templates` | `cpq_quote_templates_name_key` | unique_constraint | `UNIQUE (name)` |
| `cpq_renewals` | `cpq_renewals_contract_id_key` | unique_constraint | `UNIQUE (contract_id)` |
| `critical_control_points` | `ix_critical_control_points_ccp_no` | unique_index | `CREATE UNIQUE INDEX ix_critical_control_points_ccp_no ON public.critical_control_points USING btree (ccp_no)` |
| `crm_account_contacts` | `uq_crm_account_contacts_customer_email` | unique_index | `CREATE UNIQUE INDEX uq_crm_account_contacts_customer_email ON public.crm_account_contacts USING btree (customer_id, lower((email)::text)) WHERE (email IS NOT NULL)` |
| `crm_account_groups` | `crm_account_groups_name_key` | unique_constraint | `UNIQUE (name)` |
| `crm_activities` | `uq_crm_activity_recurrence` | unique_index | `CREATE UNIQUE INDEX uq_crm_activity_recurrence ON public.crm_activities USING btree (recurrence_parent_id, due_datetime) WHERE (recurrence_parent_id IS NOT NULL)` |
| `crm_automation_runs` | `uq_crm_automation_rule_event` | unique_constraint | `UNIQUE (rule_id, event_key)` |
| `crm_contact_associations` | `uq_contact_assoc` | unique_constraint | `UNIQUE (contact_id, object_type, object_id, label)` |
| `crm_contact_consents` | `ix_crm_contact_consents_email` | unique_index | `CREATE UNIQUE INDEX ix_crm_contact_consents_email ON public.crm_contact_consents USING btree (email)` |
| `crm_contacts` | `uq_crm_contacts_email` | unique_index | `CREATE UNIQUE INDEX uq_crm_contacts_email ON public.crm_contacts USING btree (lower((email)::text)) WHERE (email IS NOT NULL)` |
| `crm_conversation_insights` | `uq_crm_conversation_insight_source` | unique_constraint | `UNIQUE (source_type, source_id)` |
| `crm_conversation_reads` | `uq_crm_conversation_read` | unique_constraint | `UNIQUE (conversation_id, user_id)` |
| `crm_conversations` | `uq_crm_conversation_source` | unique_constraint | `UNIQUE (channel, source_ref)` |
| `crm_custom_channels` | `crm_custom_channels_key_key` | unique_constraint | `UNIQUE (key)` |
| `crm_customer_mappings` | `uq_crm_customer_provider` | unique_constraint | `UNIQUE (customer_id, crm_provider)` |
| `crm_deal_plans` | `crm_deal_plans_crm_record_id_key` | unique_constraint | `UNIQUE (crm_record_id)` |
| `crm_email_signatures` | `uq_signature_default` | unique_index | `CREATE UNIQUE INDEX uq_signature_default ON public.crm_email_signatures USING btree (user_id) WHERE is_default` |
| `crm_handoffs` | `crm_handoffs_crm_record_id_key` | unique_constraint | `UNIQUE (crm_record_id)` |
| `crm_landing_variants` | `uq_crm_landing_variant_key` | unique_constraint | `UNIQUE (page_id, key)` |
| `crm_pipeline_stages` | `crm_pipeline_stages_stage_code_key` | unique_constraint | `UNIQUE (stage_code)` |
| `crm_pipelines` | `crm_pipelines_name_key` | unique_constraint | `UNIQUE (name)` |
| `crm_pipelines` | `uq_crm_pipelines_one_default` | unique_index | `CREATE UNIQUE INDEX uq_crm_pipelines_one_default ON public.crm_pipelines USING btree (is_default) WHERE is_default` |
| `crm_playbooks` | `uq_playbook_one_published` | unique_index | `CREATE UNIQUE INDEX uq_playbook_one_published ON public.crm_playbooks USING btree (family_id) WHERE ((status)::text = 'PUBLISHED'::text)` |
| `crm_quote_decisions` | `crm_quote_decisions_quotation_id_key` | unique_constraint | `UNIQUE (quotation_id)` |
| `crm_records` | `crm_records_lead_code_key` | unique_constraint | `UNIQUE (lead_code)` |
| `crm_records` | `crm_records_opportunity_code_key` | unique_constraint | `UNIQUE (opportunity_code)` |
| `crm_sequence_enrollments` | `uq_crm_sequence_enrollment` | unique_constraint | `UNIQUE (sequence_id, crm_record_id)` |
| `crm_sequence_steps` | `uq_crm_sequence_step` | unique_constraint | `UNIQUE (sequence_id, step_no)` |
| `crm_sequences` | `crm_sequences_name_key` | unique_constraint | `UNIQUE (name)` |
| `crm_slack_deliveries` | `uq_crm_slack_delivery` | unique_constraint | `UNIQUE (kind, ref)` |
| `crm_slack_routes` | `crm_slack_routes_event_type_key` | unique_constraint | `UNIQUE (event_type)` |
| `crm_slack_user_links` | `crm_slack_user_links_user_id_key` | unique_constraint | `UNIQUE (user_id)` |
| `crm_stage_approval_requests` | `uq_stage_approval_pending` | unique_index | `CREATE UNIQUE INDEX uq_stage_approval_pending ON public.crm_stage_approval_requests USING btree (crm_record_id, stage_id) WHERE ((status)::text = 'PENDING'::text)` |
| `crm_tags` | `crm_tags_name_key` | unique_constraint | `UNIQUE (name)` |
| `crm_teams` | `crm_teams_code_key` | unique_constraint | `UNIQUE (code)` |
| `crm_territories` | `crm_territories_territory_code_key` | unique_constraint | `UNIQUE (territory_code)` |
| `crm_win_loss` | `crm_win_loss_crm_record_id_key` | unique_constraint | `UNIQUE (crm_record_id)` |
| `crm_workflow_runs` | `uq_crm_workflow_run_event` | unique_constraint | `UNIQUE (version_id, event_key)` |
| `crm_workflow_versions` | `uq_crm_workflow_one_published` | unique_index | `CREATE UNIQUE INDEX uq_crm_workflow_one_published ON public.crm_workflow_versions USING btree (workflow_id) WHERE ((status)::text = 'PUBLISHED'::text)` |
| `crm_workflow_versions` | `uq_crm_workflow_version_no` | unique_constraint | `UNIQUE (workflow_id, version_no)` |
| `crm_workflows` | `crm_workflows_name_key` | unique_constraint | `UNIQUE (name)` |
| `cs_brand_profiles` | `cs_brand_profiles_key_key` | unique_constraint | `UNIQUE (key)` |
| `cs_usage` | `uq_cs_usage_month` | unique_constraint | `UNIQUE (profile_id, month)` |
| `currency_revaluation_runs` | `uq_currency_revaluation_runs_run_no` | unique_constraint | `UNIQUE (run_no)` |
| `customer_loyalty_accounts` | `ix_customer_loyalty_accounts_customer_id` | unique_index | `CREATE UNIQUE INDEX ix_customer_loyalty_accounts_customer_id ON public.customer_loyalty_accounts USING btree (customer_id)` |
| `customer_tools` | `ix_customer_tools_tool_ref` | unique_index | `CREATE UNIQUE INDEX ix_customer_tools_tool_ref ON public.customer_tools USING btree (tool_ref)` |
| `customers` | `ix_customers_code` | unique_index | `CREATE UNIQUE INDEX ix_customers_code ON public.customers USING btree (code)` |
| `customs_clearances` | `customs_clearances_shipment_id_key` | unique_constraint | `UNIQUE (shipment_id)` |
| `daily_targets` | `uq_rep_date_target` | unique_constraint | `UNIQUE (rep_id, target_date)` |
| `delivery_trips` | `ix_delivery_trips_trip_no` | unique_index | `CREATE UNIQUE INDEX ix_delivery_trips_trip_no ON public.delivery_trips USING btree (trip_no)` |
| `demand_forecast_lines` | `uq_forecast_line_period` | unique_constraint | `UNIQUE (forecast_id, period_date)` |
| `demand_forecasts` | `uq_demand_forecast` | unique_constraint | `UNIQUE (product_id, period_type, start_date, forecast_model)` |
| `dim_types` | `dim_types_type_code_key` | unique_constraint | `UNIQUE (type_code)` |
| `dim_values` | `dim_values_dim_type_id_dim_code_key` | unique_constraint | `UNIQUE (dim_type_id, dim_code)` |
| `distributor_inventory_snapshots` | `uq_dist_inv_snapshot` | unique_constraint | `UNIQUE (distributor_id, product_id, snapshot_date)` |
| `distributors` | `ix_distributors_code` | unique_index | `CREATE UNIQUE INDEX ix_distributors_code ON public.distributors USING btree (code)` |
| `downtime_events` | `ix_downtime_events_downtime_id` | unique_index | `CREATE UNIQUE INDEX ix_downtime_events_downtime_id ON public.downtime_events USING btree (downtime_id)` |
| `dq_snapshots` | `uq_dq_snapshot_day` | unique_constraint | `UNIQUE (day, entity)` |
| `ds_state` | `uq_ds_state_key` | unique_constraint | `UNIQUE (sync_id, key)` |
| `ds_syncs` | `ds_syncs_name_key` | unique_constraint | `UNIQUE (name)` |
| `dunning_case_invoices` | `uq_dunning_case_inv` | unique_constraint | `UNIQUE (case_id, invoice_id)` |
| `dunning_cases` | `dunning_cases_case_no_key` | unique_constraint | `UNIQUE (case_no)` |
| `dunning_levels` | `uq_dunning_level` | unique_constraint | `UNIQUE (policy_id, level_no)` |
| `dunning_policies` | `dunning_policies_policy_code_key` | unique_constraint | `UNIQUE (policy_code)` |
| `dunning_templates` | `uq_dunning_template` | unique_constraint | `UNIQUE (template_code, language)` |
| `dw_targets` | `dw_targets_name_key` | unique_constraint | `UNIQUE (name)` |
| `email_accounts` | `uq_email_accounts_oauth` | unique_index | `CREATE UNIQUE INDEX uq_email_accounts_oauth ON public.email_accounts USING btree (oauth_connection_id) WHERE (oauth_connection_id IS NOT NULL)` |
| `employee_business_cards` | `employee_business_cards_employee_id_key` | unique_constraint | `UNIQUE (employee_id)` |
| `employee_skill_profiles` | `uq_employee_skill` | unique_constraint | `UNIQUE (employee_id, skill_id)` |
| `esg_emission_factors` | `ix_esg_emission_factors_factor_code` | unique_index | `CREATE UNIQUE INDEX ix_esg_emission_factors_factor_code ON public.esg_emission_factors USING btree (factor_code)` |
| `esign_envelopes` | `uq_esign_envelope_open_source` | unique_index | `CREATE UNIQUE INDEX uq_esign_envelope_open_source ON public.esign_envelopes USING btree (source_type, source_id) WHERE ((status)::text = ANY ((ARRAY['CLAIMED'::character varying, 'SENT'::character varying, 'DELIVERED'::character varying, 'UNKNOWN'::character varying])::text[]))` |
| `esign_provider_configs` | `esign_provider_configs_pkey` | primary_key | `PRIMARY KEY (provider)` |
| `esign_user_signatures` | `uq_esign_user_signature_active` | unique_index | `CREATE UNIQUE INDEX uq_esign_user_signature_active ON public.esign_user_signatures USING btree (user_id) WHERE is_active` |
| `esign_webhook_events` | `uq_esign_webhook_event` | unique_constraint | `UNIQUE (provider, event_key)` |
| `ess_accounts` | `ess_accounts_email_key` | unique_constraint | `UNIQUE (email)` |
| `ess_attendance_records` | `uq_employee_attendance_date` | unique_constraint | `UNIQUE (employee_id, attendance_date)` |
| `ess_employee_profiles` | `ess_employee_profiles_employee_id_key` | unique_constraint | `UNIQUE (employee_id)` |
| `ess_leave_balances` | `uq_leave_balance` | unique_constraint | `UNIQUE (employee_id, leave_type_id, year)` |
| `ess_leave_requests` | `ess_leave_requests_leave_request_no_key` | unique_constraint | `UNIQUE (leave_request_no)` |
| `ess_leave_types` | `ess_leave_types_type_code_key` | unique_constraint | `UNIQUE (type_code)` |
| `ess_requests` | `ess_requests_request_no_key` | unique_constraint | `UNIQUE (request_no)` |
| `etims_provider_configs` | `uq_etims_provider_env` | unique_constraint | `UNIQUE (provider_name, environment)` |
| `etims_submissions` | `etims_submissions_invoice_id_key` | unique_constraint | `UNIQUE (invoice_id)` |
| `exchange_rates` | `uq_exchange_rate_date` | unique_constraint | `UNIQUE (currency, rate_date)` |
| `exec_production_orders` | `ix_exec_production_orders_order_no` | unique_index | `CREATE UNIQUE INDEX ix_exec_production_orders_order_no ON public.exec_production_orders USING btree (order_no)` |
| `expense_advances` | `expense_advances_advance_no_key` | unique_constraint | `UNIQUE (advance_no)` |
| `expense_categories` | `expense_categories_category_code_key` | unique_constraint | `UNIQUE (category_code)` |
| `expense_claims` | `expense_claims_claim_no_key` | unique_constraint | `UNIQUE (claim_no)` |
| `fa_asset_categories` | `ix_fa_asset_categories_category_code` | unique_index | `CREATE UNIQUE INDEX ix_fa_asset_categories_category_code ON public.fa_asset_categories USING btree (category_code)` |
| `fa_asset_disposals` | `fa_asset_disposals_asset_id_key` | unique_constraint | `UNIQUE (asset_id)` |
| `fa_fixed_assets` | `uq_fa_asset_code` | unique_constraint | `UNIQUE (asset_code)` |
| `field_audits` | `ix_field_audits_audit_no` | unique_index | `CREATE UNIQUE INDEX ix_field_audits_audit_no ON public.field_audits USING btree (audit_no)` |
| `field_permission_rules` | `uq_field_permission_rule` | unique_constraint | `UNIQUE (entity, role_name, field_key)` |
| `field_shelf_checks` | `uq_field_shelf_checks_visit_product` | unique_constraint | `UNIQUE (visit_id, product_id)` |
| `fiscal_years` | `uq_fiscal_years_year_code` | unique_constraint | `UNIQUE (year_code)` |
| `fleet_drivers` | `ix_fleet_drivers_driver_code` | unique_index | `CREATE UNIQUE INDEX ix_fleet_drivers_driver_code ON public.fleet_drivers USING btree (driver_code)` |
| `fleet_trips` | `ix_fleet_trips_trip_no` | unique_index | `CREATE UNIQUE INDEX ix_fleet_trips_trip_no ON public.fleet_trips USING btree (trip_no)` |
| `fleet_vehicles` | `ix_fleet_vehicles_plate_number` | unique_index | `CREATE UNIQUE INDEX ix_fleet_vehicles_plate_number ON public.fleet_vehicles USING btree (plate_number)` |
| `fleet_vehicles` | `ix_fleet_vehicles_vehicle_code` | unique_index | `CREATE UNIQUE INDEX ix_fleet_vehicles_vehicle_code ON public.fleet_vehicles USING btree (vehicle_code)` |
| `flow_stages` | `ix_flow_stages_stage_code` | unique_index | `CREATE UNIQUE INDEX ix_flow_stages_stage_code ON public.flow_stages USING btree (stage_code)` |
| `goods_receipts` | `ix_goods_receipts_grn_no` | unique_index | `CREATE UNIQUE INDEX ix_goods_receipts_grn_no ON public.goods_receipts USING btree (grn_no)` |
| `gs1_company_configs` | `gs1_company_configs_gs1_company_prefix_key` | unique_constraint | `UNIQUE (gs1_company_prefix)` |
| `gs1_label_print_jobs` | `ix_gs1_label_print_jobs_job_no` | unique_index | `CREATE UNIQUE INDEX ix_gs1_label_print_jobs_job_no ON public.gs1_label_print_jobs USING btree (job_no)` |
| `gs1_sscc_pallets` | `ix_gs1_sscc_pallets_sscc_code` | unique_index | `CREATE UNIQUE INDEX ix_gs1_sscc_pallets_sscc_code ON public.gs1_sscc_pallets USING btree (sscc_code)` |
| `haccp_hazard_analyses` | `ix_haccp_hazard_analyses_hazard_no` | unique_index | `CREATE UNIQUE INDEX ix_haccp_hazard_analyses_hazard_no ON public.haccp_hazard_analyses USING btree (hazard_no)` |
| `helpdesk_pipeline_stages` | `uq_helpdesk_stage_name` | unique_constraint | `UNIQUE (pipeline_id, name)` |
| `helpdesk_pipelines` | `helpdesk_pipelines_name_key` | unique_constraint | `UNIQUE (name)` |
| `helpdesk_tickets` | `ix_helpdesk_tickets_ticket_no` | unique_index | `CREATE UNIQUE INDEX ix_helpdesk_tickets_ticket_no ON public.helpdesk_tickets USING btree (ticket_no)` |
| `hr_attendance` | `uq_hr_attendance_employee_date` | unique_constraint | `UNIQUE (employee_id, attendance_date)` |
| `hr_employees` | `ix_hr_employees_employee_code` | unique_index | `CREATE UNIQUE INDEX ix_hr_employees_employee_code ON public.hr_employees USING btree (employee_code)` |
| `hr_leave_balances` | `uq_hr_leave_balance` | unique_constraint | `UNIQUE (employee_id, leave_type, year)` |
| `hr_payroll_lines` | `uq_hr_payroll_line` | unique_constraint | `UNIQUE (period_id, employee_id)` |
| `hr_payroll_periods` | `uq_hr_payroll_period` | unique_constraint | `UNIQUE (period_month, period_year)` |
| `hr_shift_templates` | `hr_shift_templates_name_key` | unique_constraint | `UNIQUE (name)` |
| `im_headers` | `im_headers_match_no_key` | unique_constraint | `UNIQUE (match_no)` |
| `import_shipments` | `ix_import_shipments_shipment_no` | unique_index | `CREATE UNIQUE INDEX ix_import_shipments_shipment_no ON public.import_shipments USING btree (shipment_no)` |
| `instrument_calibrations` | `ix_instrument_calibrations_instrument_id` | unique_index | `CREATE UNIQUE INDEX ix_instrument_calibrations_instrument_id ON public.instrument_calibrations USING btree (instrument_id)` |
| `integration_plugin_installations` | `uq_plugin_install_connector_tenant` | unique_constraint | `UNIQUE (connector_code, tenant_key)` |
| `intl_shipments` | `ix_intl_shipments_shipment_no` | unique_index | `CREATE UNIQUE INDEX ix_intl_shipments_shipment_no ON public.intl_shipments USING btree (shipment_no)` |
| `invoices` | `ix_invoices_invoice_no` | unique_index | `CREATE UNIQUE INDEX ix_invoices_invoice_no ON public.invoices USING btree (invoice_no)` |
| `invoices` | `uq_invoices_shipment` | unique_index | `CREATE UNIQUE INDEX uq_invoices_shipment ON public.invoices USING btree (shipment_id) WHERE (shipment_id IS NOT NULL)` |
| `iot_devices` | `ix_iot_devices_device_code` | unique_index | `CREATE UNIQUE INDEX ix_iot_devices_device_code ON public.iot_devices USING btree (device_code)` |
| `job_requisitions` | `job_requisitions_requisition_code_key` | unique_constraint | `UNIQUE (requisition_code)` |
| `journal_entries` | `ix_journal_entries_entry_no` | unique_index | `CREATE UNIQUE INDEX ix_journal_entries_entry_no ON public.journal_entries USING btree (entry_no)` |
| `kanban_boards` | `kanban_boards_board_code_key` | unique_constraint | `UNIQUE (board_code)` |
| `kanban_columns` | `uq_kanban_col_board_seq` | unique_constraint | `UNIQUE (board_id, sequence)` |
| `ke_payroll_lines` | `uq_ke_payroll_line` | unique_constraint | `UNIQUE (run_id, employee_id)` |
| `ke_payroll_profiles` | `ix_ke_payroll_profiles_employee_id` | unique_index | `CREATE UNIQUE INDEX ix_ke_payroll_profiles_employee_id ON public.ke_payroll_profiles USING btree (employee_id)` |
| `ke_payroll_runs` | `ix_ke_payroll_runs_run_no` | unique_index | `CREATE UNIQUE INDEX ix_ke_payroll_runs_run_no ON public.ke_payroll_runs USING btree (run_no)` |
| `ke_payroll_runs` | `uq_ke_payroll_run` | unique_constraint | `UNIQUE (period_month, period_year)` |
| `ke_payslips` | `ix_ke_payslips_payroll_line_id` | unique_index | `CREATE UNIQUE INDEX ix_ke_payslips_payroll_line_id ON public.ke_payslips USING btree (payroll_line_id)` |
| `label_printers` | `label_printers_name_key` | unique_constraint | `UNIQUE (name)` |
| `labor_logs` | `ix_labor_logs_labor_id` | unique_index | `CREATE UNIQUE INDEX ix_labor_logs_labor_id ON public.labor_logs USING btree (labor_id)` |
| `lc_actual_variance_postings` | `uq_lc_actual_variance_allocation` | unique_constraint | `UNIQUE (actual_id, allocation_line_id)` |
| `lc_headers` | `lc_headers_lc_no_key` | unique_constraint | `UNIQUE (lc_no)` |
| `lc_line_actuals` | `uq_lc_line_actuals_lc_line_id` | unique_constraint | `UNIQUE (lc_line_id)` |
| `lot_quality_statuses` | `ix_lot_quality_statuses_lot_id` | unique_index | `CREATE UNIQUE INDEX ix_lot_quality_statuses_lot_id ON public.lot_quality_statuses USING btree (lot_id)` |
| `lot_shelf_life_profiles` | `ix_lot_shelf_life_profiles_lot_id` | unique_index | `CREATE UNIQUE INDEX ix_lot_shelf_life_profiles_lot_id ON public.lot_shelf_life_profiles USING btree (lot_id)` |
| `loyalty_tiers` | `ix_loyalty_tiers_tier_code` | unique_index | `CREATE UNIQUE INDEX ix_loyalty_tiers_tier_code ON public.loyalty_tiers USING btree (tier_code)` |
| `loyalty_transactions` | `uq_loyalty_txn_invoice_once` | unique_index | `CREATE UNIQUE INDEX uq_loyalty_txn_invoice_once ON public.loyalty_transactions USING btree (account_id, reference_id) WHERE ((reference_type)::text = 'INVOICE'::text)` |
| `m49_audience_suppressions` | `m49_audience_suppressions_pkey` | primary_key | `PRIMARY KEY (email_sha256)` |
| `m49_social_post_metrics` | `uq_m49_social_post_metric` | unique_constraint | `UNIQUE (post_id, metric)` |
| `m49_social_quota_use` | `uq_m49_social_quota` | unique_constraint | `UNIQUE (network, bucket, day)` |
| `m49_studio_links` | `uq_m49_studio_link` | unique_constraint | `UNIQUE (campaign_id, kind, ref_id)` |
| `m50_enrichment_proposals` | `uq_m50_enrich_prop` | unique_constraint | `UNIQUE (customer_id, provider, field, value)` |
| `m50_intent_events` | `m50_intent_events_dedup_key_key` | unique_constraint | `UNIQUE (dedup_key)` |
| `m50_provider_settings` | `m50_provider_settings_pkey` | primary_key | `PRIMARY KEY (kind)` |
| `m50_sync_proposals` | `uq_m50_sync_proposal_key` | unique_constraint | `UNIQUE (sync_id, key)` |
| `m51_image_usage` | `m51_image_usage_pkey` | primary_key | `PRIMARY KEY (month)` |
| `m51_keywords` | `uq_m51_keyword` | unique_constraint | `UNIQUE (keyword, locale, source)` |
| `m51_seo_sites` | `m51_seo_sites_origin_key` | unique_constraint | `UNIQUE (origin)` |
| `m51_storage_objects` | `m51_storage_objects_key_key` | unique_constraint | `UNIQUE (key)` |
| `m51_storage_quotas` | `m51_storage_quotas_pkey` | primary_key | `PRIMARY KEY (scope)` |
| `machine_consumption_records` | `ix_machine_consumption_records_record_no` | unique_index | `CREATE UNIQUE INDEX ix_machine_consumption_records_record_no ON public.machine_consumption_records USING btree (record_no)` |
| `machine_performance_snapshots` | `uq_machine_perf_date_shift` | unique_constraint | `UNIQUE (machine_id, snapshot_date, shift_id)` |
| `machine_skill_requirements` | `uq_machine_skill_requirements_machine_skill` | unique_index | `CREATE UNIQUE INDEX uq_machine_skill_requirements_machine_skill ON public.machine_skill_requirements USING btree (machine_id, skill_id) WHERE (machine_id IS NOT NULL)` |
| `machine_skill_requirements` | `uq_machine_skill_requirements_work_center_skill` | unique_index | `CREATE UNIQUE INDEX uq_machine_skill_requirements_work_center_skill ON public.machine_skill_requirements USING btree (work_center_id, skill_id) WHERE (work_center_id IS NOT NULL)` |
| `machine_utility_mappings` | `uq_machine_utility_device` | unique_constraint | `UNIQUE (machine_ref, utility_type, device_id)` |
| `machines` | `ix_machines_machine_code` | unique_index | `CREATE UNIQUE INDEX ix_machines_machine_code ON public.machines USING btree (machine_code)` |
| `market_observations` | `ix_market_observations_obs_ref` | unique_index | `CREATE UNIQUE INDEX ix_market_observations_obs_ref ON public.market_observations USING btree (obs_ref)` |
| `material_allergen_profiles` | `uq_mat_allergen_profile` | unique_constraint | `UNIQUE (material_id)` |
| `material_flow_lines` | `uq_mfl_line_no` | unique_constraint | `UNIQUE (transaction_id, line_no)` |
| `material_flow_transactions` | `ix_material_flow_transactions_flow_no` | unique_index | `CREATE UNIQUE INDEX ix_material_flow_transactions_flow_no ON public.material_flow_transactions USING btree (flow_no)` |
| `material_reservations` | `ix_material_reservations_reservation_no` | unique_index | `CREATE UNIQUE INDEX ix_material_reservations_reservation_no ON public.material_reservations USING btree (reservation_no)` |
| `materials` | `ix_materials_code` | unique_index | `CREATE UNIQUE INDEX ix_materials_code ON public.materials USING btree (code)` |
| `meeting_series_calendar_links` | `uq_series_conn` | unique_constraint | `UNIQUE (series_id, connection_id)` |
| `meeting_series_occurrences` | `meeting_series_occurrences_meeting_id_key` | unique_constraint | `UNIQUE (meeting_id)` |
| `meeting_series_occurrences` | `uq_series_occ_date` | unique_constraint | `UNIQUE (series_id, occ_date)` |
| `mkt_audiences` | `mkt_audiences_name_key` | unique_constraint | `UNIQUE (name)` |
| `mkt_campaigns` | `ix_mkt_campaigns_campaign_code` | unique_index | `CREATE UNIQUE INDEX ix_mkt_campaigns_campaign_code ON public.mkt_campaigns USING btree (campaign_code)` |
| `mkt_channel_stock` | `uq_channel_stock` | unique_constraint | `UNIQUE (product_id, store_id)` |
| `mkt_crm_profiles` | `mkt_crm_profiles_customer_id_key` | unique_constraint | `UNIQUE (customer_id)` |
| `mkt_product_channel_perf` | `uq_prod_store_date` | unique_constraint | `UNIQUE (product_id, store_id, perf_date)` |
| `mkt_promotions` | `ix_mkt_promotions_promotion_code` | unique_index | `CREATE UNIQUE INDEX ix_mkt_promotions_promotion_code ON public.mkt_promotions USING btree (promotion_code)` |
| `mkt_store_performance` | `uq_store_perf_date` | unique_constraint | `UNIQUE (store_id, perf_date)` |
| `mpesa_reconciliations` | `mpesa_reconciliations_cash_transaction_id_key` | unique_constraint | `UNIQUE (cash_transaction_id)` |
| `mps_campaigns` | `ix_mps_campaigns_campaign_code` | unique_index | `CREATE UNIQUE INDEX ix_mps_campaigns_campaign_code ON public.mps_campaigns USING btree (campaign_code)` |
| `mps_capacity_slots` | `uq_mps_capacity_slot` | unique_constraint | `UNIQUE (mps_id, work_center_id, slot_date)` |
| `mps_line_diagnostics` | `uq_mps_diag_run_line` | unique_constraint | `UNIQUE (run_id, line_id)` |
| `mps_lines` | `ix_mps_lines_line_no` | unique_index | `CREATE UNIQUE INDEX ix_mps_lines_line_no ON public.mps_lines USING btree (line_no)` |
| `mps_plans` | `ix_mps_plans_plan_no` | unique_index | `CREATE UNIQUE INDEX ix_mps_plans_plan_no ON public.mps_plans USING btree (plan_no)` |
| `mps_scenario_snapshots` | `uq_mps_scenario_snapshot_version` | unique_constraint | `UNIQUE (scenario_id, snapshot_version)` |
| `mps_whatif_scenarios` | `ix_mps_whatif_scenarios_scenario_no` | unique_index | `CREATE UNIQUE INDEX ix_mps_whatif_scenarios_scenario_no ON public.mps_whatif_scenarios USING btree (scenario_no)` |
| `mrp_results` | `uq_mrp_result` | unique_constraint | `UNIQUE (run_id, product_id)` |
| `mrp_runs` | `ix_mrp_runs_run_no` | unique_index | `CREATE UNIQUE INDEX ix_mrp_runs_run_no ON public.mrp_runs USING btree (run_no)` |
| `nc_notification_policies` | `uq_nc_notification_policy` | unique_constraint | `UNIQUE (notification_type, channel)` |
| `nc_notification_preferences` | `uq_nc_pref_user_type_channel` | unique_constraint | `UNIQUE (user_id, notification_type, channel)` |
| `nc_notification_templates` | `nc_notification_templates_template_code_key` | unique_constraint | `UNIQUE (template_code)` |
| `npd_projects` | `ix_npd_projects_project_code` | unique_index | `CREATE UNIQUE INDEX ix_npd_projects_project_code ON public.npd_projects USING btree (project_code)` |
| `number_series` | `ix_number_series_module` | unique_index | `CREATE UNIQUE INDEX ix_number_series_module ON public.number_series USING btree (module)` |
| `nutrition_profile_lines` | `uq_nutrition_line` | unique_constraint | `UNIQUE (profile_id, nutrient_code)` |
| `oauth_connections` | `uq_oauth_conn_user_provider_purpose` | unique_constraint | `UNIQUE (user_id, provider, purpose)` |
| `oee_records` | `ix_oee_records_oee_id` | unique_index | `CREATE UNIQUE INDEX ix_oee_records_oee_id ON public.oee_records USING btree (oee_id)` |
| `oee_records` | `uq_oee_center_date_shift` | unique_constraint | `UNIQUE (work_center_id, record_date, shift_id)` |
| `offers` | `offers_offer_code_key` | unique_constraint | `UNIQUE (offer_code)` |
| `operator_profiles` | `ix_operator_profiles_operator_code` | unique_index | `CREATE UNIQUE INDEX ix_operator_profiles_operator_code ON public.operator_profiles USING btree (operator_code)` |
| `pay_link_attempts` | `pay_link_attempts_mpesa_tx_id_key` | unique_constraint | `UNIQUE (mpesa_tx_id)` |
| `pl_discount_rules` | `pl_discount_rules_rule_code_key` | unique_constraint | `UNIQUE (rule_code)` |
| `pl_headers` | `pl_headers_price_list_code_key` | unique_constraint | `UNIQUE (price_list_code)` |
| `pl_lines` | `uq_pl_line` | unique_constraint | `UNIQUE (header_id, product_id, uom)` |
| `planning_scenarios` | `ix_planning_scenarios_scenario_no` | unique_index | `CREATE UNIQUE INDEX ix_planning_scenarios_scenario_no ON public.planning_scenarios USING btree (scenario_no)` |
| `planning_simulations` | `ix_planning_simulations_sim_no` | unique_index | `CREATE UNIQUE INDEX ix_planning_simulations_sim_no ON public.planning_simulations USING btree (sim_no)` |
| `pm_plan_spare_part_requirements` | `uq_pm_plan_spare_part_requirement` | unique_constraint | `UNIQUE (plan_id, spare_part_id)` |
| `pm_work_order_spare_part_reservations` | `uq_pm_work_order_spare_part_reservation` | unique_constraint | `UNIQUE (work_order_id, spare_part_id)` |
| `pm_work_orders` | `ix_pm_work_orders_wo_no` | unique_index | `CREATE UNIQUE INDEX ix_pm_work_orders_wo_no ON public.pm_work_orders USING btree (wo_no)` |
| `po_lines` | `uq_po_line` | unique_constraint | `UNIQUE (po_id, line_no)` |
| `portal_accounts` | `portal_accounts_account_code_key` | unique_constraint | `UNIQUE (account_code)` |
| `portal_claims` | `portal_claims_claim_no_key` | unique_constraint | `UNIQUE (claim_no)` |
| `portal_draft_orders` | `portal_draft_orders_draft_no_key` | unique_constraint | `UNIQUE (draft_no)` |
| `portal_users` | `portal_users_email_key` | unique_constraint | `UNIQUE (email)` |
| `portal_users` | `portal_users_login_identifier_key` | unique_constraint | `UNIQUE (login_identifier)` |
| `pos_sales` | `ix_pos_sales_sale_no` | unique_index | `CREATE UNIQUE INDEX ix_pos_sales_sale_no ON public.pos_sales USING btree (sale_no)` |
| `pos_sessions` | `ix_pos_sessions_session_no` | unique_index | `CREATE UNIQUE INDEX ix_pos_sessions_session_no ON public.pos_sessions USING btree (session_no)` |
| `pr_lines` | `uq_pr_line` | unique_constraint | `UNIQUE (pr_id, line_no)` |
| `prepared_lots` | `ix_prepared_lots_prepared_lot_no` | unique_index | `CREATE UNIQUE INDEX ix_prepared_lots_prepared_lot_no ON public.prepared_lots USING btree (prepared_lot_no)` |
| `process_parameters` | `uq_process_param_step` | unique_constraint | `UNIQUE (recipe_id, step_no)` |
| `procurement_suggestion_runs` | `ix_procurement_suggestion_runs_run_no` | unique_index | `CREATE UNIQUE INDEX ix_procurement_suggestion_runs_run_no ON public.procurement_suggestion_runs USING btree (run_no)` |
| `product_allergen_summaries` | `uq_prod_allergen_summary` | unique_constraint | `UNIQUE (product_id)` |
| `product_costs` | `uq_product_cost_period` | unique_constraint | `UNIQUE (product_id, period_ym)` |
| `product_gs1_configs` | `ix_product_gs1_configs_gtin` | unique_index | `CREATE UNIQUE INDEX ix_product_gs1_configs_gtin ON public.product_gs1_configs USING btree (gtin)` |
| `product_gs1_configs` | `uq_product_gs1` | unique_constraint | `UNIQUE (product_id)` |
| `product_nutrition_summaries` | `uq_prod_nutrition_summary` | unique_constraint | `UNIQUE (product_id)` |
| `product_serving_configs` | `uq_prod_serving_config` | unique_constraint | `UNIQUE (product_id)` |
| `production_ai_anomalies` | `ix_production_ai_anomalies_anomaly_no` | unique_index | `CREATE UNIQUE INDEX ix_production_ai_anomalies_anomaly_no ON public.production_ai_anomalies USING btree (anomaly_no)` |
| `production_ai_model_metrics` | `uq_ai_metrics_agent_date` | unique_constraint | `UNIQUE (agent_type, metric_date)` |
| `production_ai_predictions` | `ix_production_ai_predictions_prediction_no` | unique_index | `CREATE UNIQUE INDEX ix_production_ai_predictions_prediction_no ON public.production_ai_predictions USING btree (prediction_no)` |
| `production_ai_suggestions` | `ix_production_ai_suggestions_suggestion_no` | unique_index | `CREATE UNIQUE INDEX ix_production_ai_suggestions_suggestion_no ON public.production_ai_suggestions USING btree (suggestion_no)` |
| `production_orders` | `ix_production_orders_order_no` | unique_index | `CREATE UNIQUE INDEX ix_production_orders_order_no ON public.production_orders USING btree (order_no)` |
| `production_plan_lines` | `uq_plan_line_no` | unique_constraint | `UNIQUE (plan_id, line_no)` |
| `production_plans` | `ix_production_plans_plan_no` | unique_index | `CREATE UNIQUE INDEX ix_production_plans_plan_no ON public.production_plans USING btree (plan_no)` |
| `production_schedules` | `ix_production_schedules_schedule_id` | unique_index | `CREATE UNIQUE INDEX ix_production_schedules_schedule_id ON public.production_schedules USING btree (schedule_id)` |
| `production_teams` | `ix_production_teams_team_code` | unique_index | `CREATE UNIQUE INDEX ix_production_teams_team_code ON public.production_teams USING btree (team_code)` |
| `production_transition_events` | `uq_production_transition_events_event_seq` | unique_constraint | `UNIQUE (event_seq)` |
| `production_work_order_genealogy` | `uq_work_order_genealogy_operation_edge` | unique_constraint | `UNIQUE (operation_id, source_work_order_id, result_work_order_id)` |
| `products` | `ix_products_barcode` | unique_index | `CREATE UNIQUE INDEX ix_products_barcode ON public.products USING btree (barcode)` |
| `products` | `ix_products_sku` | unique_index | `CREATE UNIQUE INDEX ix_products_sku ON public.products USING btree (sku)` |
| `projects` | `ix_projects_project_no` | unique_index | `CREATE UNIQUE INDEX ix_projects_project_no ON public.projects USING btree (project_no)` |
| `promo_schemes` | `promo_schemes_scheme_code_key` | unique_constraint | `UNIQUE (scheme_code)` |
| `promo_usage_tallies` | `promo_usage_tallies_scheme_id_tally_month_key` | unique_constraint | `UNIQUE (scheme_id, tally_month)` |
| `promotions` | `ix_promotions_code` | unique_index | `CREATE UNIQUE INDEX ix_promotions_code ON public.promotions USING btree (code)` |
| `proof_of_deliveries` | `uq_pod_trip_order` | unique_index | `CREATE UNIQUE INDEX uq_pod_trip_order ON public.proof_of_deliveries USING btree (trip_order_id) WHERE (trip_order_id IS NOT NULL)` |
| `purchase_invoices` | `ix_purchase_invoices_invoice_no` | unique_index | `CREATE UNIQUE INDEX ix_purchase_invoices_invoice_no ON public.purchase_invoices USING btree (invoice_no)` |
| `purchase_orders` | `ix_purchase_orders_po_no` | unique_index | `CREATE UNIQUE INDEX ix_purchase_orders_po_no ON public.purchase_orders USING btree (po_no)` |
| `purchase_requisitions` | `ix_purchase_requisitions_pr_no` | unique_index | `CREATE UNIQUE INDEX ix_purchase_requisitions_pr_no ON public.purchase_requisitions USING btree (pr_no)` |
| `putaway_executions` | `ix_putaway_executions_task_id` | unique_index | `CREATE UNIQUE INDEX ix_putaway_executions_task_id ON public.putaway_executions USING btree (task_id)` |
| `putaway_rules` | `ix_putaway_rules_rule_code` | unique_index | `CREATE UNIQUE INDEX ix_putaway_rules_rule_code ON public.putaway_rules USING btree (rule_code)` |
| `putaway_tasks` | `ix_putaway_tasks_task_no` | unique_index | `CREATE UNIQUE INDEX ix_putaway_tasks_task_no ON public.putaway_tasks USING btree (task_no)` |
| `qc_deviations` | `ix_qc_deviations_deviation_no` | unique_index | `CREATE UNIQUE INDEX ix_qc_deviations_deviation_no ON public.qc_deviations USING btree (deviation_no)` |
| `qc_inspections` | `ix_qc_inspections_inspection_no` | unique_index | `CREATE UNIQUE INDEX ix_qc_inspections_inspection_no ON public.qc_inspections USING btree (inspection_no)` |
| `qc_parameters` | `qc_parameters_name_key` | unique_constraint | `UNIQUE (name)` |
| `qc_plan_steps` | `uq_qc_plan_steps_sequence` | unique_constraint | `UNIQUE (plan_id, sequence)` |
| `qc_plans` | `uq_qc_plans_code_version` | unique_constraint | `UNIQUE (plan_code, version)` |
| `qc_specifications` | `uq_qc_specifications_code_version` | unique_constraint | `UNIQUE (spec_code, version)` |
| `qc_templates` | `qc_templates_name_key` | unique_constraint | `UNIQUE (name)` |
| `qc_test_methods` | `uq_qc_test_methods_code_version` | unique_constraint | `UNIQUE (method_code, version)` |
| `qms_audit_checklists` | `ix_qms_audit_checklists_audit_ref` | unique_index | `CREATE UNIQUE INDEX ix_qms_audit_checklists_audit_ref ON public.qms_audit_checklists USING btree (audit_ref)` |
| `quality_change_requests` | `ix_quality_change_requests_cr_no` | unique_index | `CREATE UNIQUE INDEX ix_quality_change_requests_cr_no ON public.quality_change_requests USING btree (cr_no)` |
| `quality_concessions` | `ix_quality_concessions_concession_no` | unique_index | `CREATE UNIQUE INDEX ix_quality_concessions_concession_no ON public.quality_concessions USING btree (concession_no)` |
| `quality_cost_entries` | `ix_quality_cost_entries_entry_no` | unique_index | `CREATE UNIQUE INDEX ix_quality_cost_entries_entry_no ON public.quality_cost_entries USING btree (entry_no)` |
| `quality_gate_definitions` | `uq_quality_gate_definitions_code_version` | unique_constraint | `UNIQUE (code, version)` |
| `quality_gate_waivers` | `ix_quality_gate_waivers_waiver_no` | unique_index | `CREATE UNIQUE INDEX ix_quality_gate_waivers_waiver_no ON public.quality_gate_waivers USING btree (waiver_no)` |
| `quality_gate_waivers` | `uq_quality_gate_waivers_pending_scope` | unique_index | `CREATE UNIQUE INDEX uq_quality_gate_waivers_pending_scope ON public.quality_gate_waivers USING btree (gate_definition_id, scope_type, scope_id) WHERE ((status)::text = 'PENDING'::text)` |
| `quotation_lines` | `uq_quote_line` | unique_constraint | `UNIQUE (quote_id, line_no)` |
| `quotations` | `uq_quote_version` | unique_constraint | `UNIQUE (quote_no, version)` |
| `rb_dashboards` | `rb_dashboards_dashboard_code_key` | unique_constraint | `UNIQUE (dashboard_code)` |
| `rb_datasets` | `rb_datasets_key_key` | unique_constraint | `UNIQUE (key)` |
| `rb_report_definitions` | `rb_report_definitions_report_code_key` | unique_constraint | `UNIQUE (report_code)` |
| `recall_headers` | `ix_recall_headers_recall_no` | unique_index | `CREATE UNIQUE INDEX ix_recall_headers_recall_no ON public.recall_headers USING btree (recall_no)` |
| `recipe_items` | `uq_recipe_item_line` | unique_constraint | `UNIQUE (recipe_id, line_no)` |
| `recipes` | `uq_recipe_product_version` | unique_constraint | `UNIQUE (product_id, version)` |
| `recruitment_stages` | `recruitment_stages_stage_code_key` | unique_constraint | `UNIQUE (stage_code)` |
| `recurring_journal_templates` | `uq_recurring_journal_templates_template_no` | unique_constraint | `UNIQUE (template_no)` |
| `regulatory_certificates` | `ix_regulatory_certificates_cert_ref` | unique_index | `CREATE UNIQUE INDEX ix_regulatory_certificates_cert_ref ON public.regulatory_certificates USING btree (cert_ref)` |
| `resource_calendars` | `uq_rescal_wc_date` | unique_constraint | `UNIQUE (work_center_id, calendar_date)` |
| `retain_samples` | `ix_retain_samples_sample_no` | unique_index | `CREATE UNIQUE INDEX ix_retain_samples_sample_no ON public.retain_samples USING btree (sample_no)` |
| `retest_requests` | `ix_retest_requests_request_number` | unique_index | `CREATE UNIQUE INDEX ix_retest_requests_request_number ON public.retest_requests USING btree (request_number)` |
| `return_orders` | `ix_return_orders_return_no` | unique_index | `CREATE UNIQUE INDEX ix_return_orders_return_no ON public.return_orders USING btree (return_no)` |
| `rfq_award_allocations` | `uq_rfq_award_allocation_line_response` | unique_constraint | `UNIQUE (award_id, response_id, rfq_line_id)` |
| `rfq_award_approvals` | `uq_rfq_award_approval_assignee` | unique_constraint | `UNIQUE (award_id, approval_rule_id, approver_user_id)` |
| `rfq_awards` | `uq_rfq_award_revision` | unique_constraint | `UNIQUE (rfq_id, revision_no)` |
| `rfq_evaluation_criteria` | `uq_rfq_evaluation_criterion_code` | unique_constraint | `UNIQUE (rfq_id, code)` |
| `rfq_request_lines` | `uq_rfq_request_line` | unique_constraint | `UNIQUE (rfq_id, line_no)` |
| `rfq_requests` | `ix_rfq_requests_rfq_no` | unique_index | `CREATE UNIQUE INDEX ix_rfq_requests_rfq_no ON public.rfq_requests USING btree (rfq_no)` |
| `rfq_response_evaluations` | `uq_rfq_response_evaluation_revision` | unique_constraint | `UNIQUE (response_id, criterion_id, revision_no)` |
| `rfq_response_line_quotes` | `uq_rfq_response_line_quote` | unique_constraint | `UNIQUE (response_id, rfq_line_id)` |
| `rfq_responses` | `uq_rfq_response_supplier` | unique_constraint | `UNIQUE (rfq_id, supplier_id)` |
| `route_stops` | `uq_route_stop_seq` | unique_constraint | `UNIQUE (route_id, stop_sequence)` |
| `routing_steps` | `uq_routing_step` | unique_constraint | `UNIQUE (routing_id, step_number)` |
| `routings` | `ix_routings_routing_id` | unique_index | `CREATE UNIQUE INDEX ix_routings_routing_id ON public.routings USING btree (routing_id)` |
| `routings` | `uq_routing_code` | unique_constraint | `UNIQUE (routing_id)` |
| `sales_ai_usage` | `sales_ai_usage_pkey` | primary_key | `PRIMARY KEY (month)` |
| `sales_orders` | `ix_sales_orders_offline_id` | unique_index | `CREATE UNIQUE INDEX ix_sales_orders_offline_id ON public.sales_orders USING btree (offline_id)` |
| `sales_orders` | `ix_sales_orders_order_no` | unique_index | `CREATE UNIQUE INDEX ix_sales_orders_order_no ON public.sales_orders USING btree (order_no)` |
| `sales_quotas` | `uq_sales_quota_scope_period_currency` | unique_constraint | `UNIQUE (scope_type, scope_ref, period_start, period_end, currency)` |
| `sales_reps` | `ix_sales_reps_code` | unique_index | `CREATE UNIQUE INDEX ix_sales_reps_code ON public.sales_reps USING btree (code)` |
| `sales_routes` | `ix_sales_routes_code` | unique_index | `CREATE UNIQUE INDEX ix_sales_routes_code ON public.sales_routes USING btree (code)` |
| `sc_performance_records` | `ix_sc_performance_records_order_id` | unique_index | `CREATE UNIQUE INDEX ix_sc_performance_records_order_id ON public.sc_performance_records USING btree (order_id)` |
| `sc_performance_records` | `uq_sc_perf_order` | unique_constraint | `UNIQUE (order_id)` |
| `sd_macros` | `sd_macros_name_key` | unique_constraint | `UNIQUE (name)` |
| `sd_surveys` | `uq_sd_survey_once` | unique_constraint | `UNIQUE (kind, subject_id)` |
| `secondary_sales_headers` | `ix_secondary_sales_headers_reference_no` | unique_index | `CREATE UNIQUE INDEX ix_secondary_sales_headers_reference_no ON public.secondary_sales_headers USING btree (reference_no)` |
| `serial_numbers` | `ix_serial_numbers_serial_no` | unique_index | `CREATE UNIQUE INDEX ix_serial_numbers_serial_no ON public.serial_numbers USING btree (serial_no)` |
| `sf_sessions` | `ix_sf_sessions_session_code` | unique_index | `CREATE UNIQUE INDEX ix_sf_sessions_session_code ON public.sf_sessions USING btree (session_code)` |
| `shared_mailbox_members` | `uq_shared_mailbox_member` | unique_constraint | `UNIQUE (mailbox_id, user_id)` |
| `shared_mailboxes` | `uq_shared_mailbox_addr` | unique_constraint | `UNIQUE (provider, address)` |
| `shifts` | `ix_shifts_shift_code` | unique_index | `CREATE UNIQUE INDEX ix_shifts_shift_code ON public.shifts USING btree (shift_code)` |
| `shipment_po_links` | `uq_shipment_po_links_shipment_po` | unique_constraint | `UNIQUE (shipment_id, po_id)` |
| `shipment_receipt_closure_grns` | `uq_shipment_receipt_closure_grns_grn` | unique_constraint | `UNIQUE (grn_id)` |
| `shipment_receipt_closures` | `uq_shipment_receipt_closures_shipment` | unique_constraint | `UNIQUE (shipment_id)` |
| `shipments` | `ix_shipments_shipment_no` | unique_index | `CREATE UNIQUE INDEX ix_shipments_shipment_no ON public.shipments USING btree (shipment_no)` |
| `signature_requests` | `ix_signature_requests_request_no` | unique_index | `CREATE UNIQUE INDEX ix_signature_requests_request_no ON public.signature_requests USING btree (request_no)` |
| `so_lines` | `uq_so_line` | unique_constraint | `UNIQUE (so_id, line_no)` |
| `soft_water_records` | `ix_soft_water_records_record_no` | unique_index | `CREATE UNIQUE INDEX ix_soft_water_records_record_no ON public.soft_water_records USING btree (record_no)` |
| `solar_records` | `ix_solar_records_record_no` | unique_index | `CREATE UNIQUE INDEX ix_solar_records_record_no ON public.solar_records USING btree (record_no)` |
| `sp_accounts` | `sp_accounts_supplier_id_key` | unique_constraint | `UNIQUE (supplier_id)` |
| `sp_permission_profiles` | `uq_sp_perm_role` | unique_constraint | `UNIQUE (role_type)` |
| `sp_po_responses` | `uq_sp_po_response` | unique_constraint | `UNIQUE (account_id, po_id)` |
| `sp_users` | `uq_sp_user_email` | unique_constraint | `UNIQUE (email)` |
| `spare_parts` | `ix_spare_parts_part_no` | unique_index | `CREATE UNIQUE INDEX ix_spare_parts_part_no ON public.spare_parts USING btree (part_no)` |
| `spc_signals` | `uq_spc_signals_result_rule` | unique_constraint | `UNIQUE (test_result_id, rule)` |
| `stock_counts` | `ix_stock_counts_count_no` | unique_index | `CREATE UNIQUE INDEX ix_stock_counts_count_no ON public.stock_counts USING btree (count_no)` |
| `storage_locations` | `ix_storage_locations_barcode` | unique_index | `CREATE UNIQUE INDEX ix_storage_locations_barcode ON public.storage_locations USING btree (barcode)` |
| `storage_locations` | `uq_location_zone_code` | unique_constraint | `UNIQUE (zone_id, code)` |
| `subcontract_material_issue_lines` | `uq_sc_issue_line` | unique_constraint | `UNIQUE (issue_id, line_no)` |
| `subcontract_material_issues` | `ix_subcontract_material_issues_issue_no` | unique_index | `CREATE UNIQUE INDEX ix_subcontract_material_issues_issue_no ON public.subcontract_material_issues USING btree (issue_no)` |
| `subcontract_order_lines` | `uq_sc_order_line` | unique_constraint | `UNIQUE (order_id, line_no)` |
| `subcontract_orders` | `ix_subcontract_orders_order_no` | unique_index | `CREATE UNIQUE INDEX ix_subcontract_orders_order_no ON public.subcontract_orders USING btree (order_no)` |
| `subcontract_orders` | `ix_subcontract_orders_work_order_id` | unique_index | `CREATE UNIQUE INDEX ix_subcontract_orders_work_order_id ON public.subcontract_orders USING btree (work_order_id)` |
| `subcontract_receipt_lines` | `uq_sc_receipt_line` | unique_constraint | `UNIQUE (receipt_id, line_no)` |
| `subcontract_receipts` | `ix_subcontract_receipts_receipt_no` | unique_index | `CREATE UNIQUE INDEX ix_subcontract_receipts_receipt_no ON public.subcontract_receipts USING btree (receipt_no)` |
| `subcontract_yield_records` | `uq_sc_yield` | unique_constraint | `UNIQUE (order_id, order_line_id)` |
| `subcontractor_locations` | `ix_subcontractor_locations_supplier_id` | unique_index | `CREATE UNIQUE INDEX ix_subcontractor_locations_supplier_id ON public.subcontractor_locations USING btree (supplier_id)` |
| `subcontractor_locations` | `subcontractor_locations_warehouse_id_key` | unique_constraint | `UNIQUE (warehouse_id)` |
| `subscription_generation_logs` | `uq_sub_gen_template_date` | unique_constraint | `UNIQUE (template_id, scheduled_date)` |
| `subscription_templates` | `ix_subscription_templates_template_code` | unique_index | `CREATE UNIQUE INDEX ix_subscription_templates_template_code ON public.subscription_templates USING btree (template_code)` |
| `supplier_item_prices` | `uq_sip_supplier_material` | unique_constraint | `UNIQUE (supplier_id, material_id)` |
| `suppliers` | `ix_suppliers_code` | unique_index | `CREATE UNIQUE INDEX ix_suppliers_code ON public.suppliers USING btree (code)` |
| `task_dependencies` | `uq_task_dep` | unique_constraint | `UNIQUE (task_id, depends_on_task_id)` |
| `tax_categories` | `ix_tax_categories_code` | unique_index | `CREATE UNIQUE INDEX ix_tax_categories_code ON public.tax_categories USING btree (code)` |
| `tax_rules` | `uq_tax_rule` | unique_constraint | `UNIQUE (country_code, tax_category_id, tax_type, applies_to)` |
| `team_members` | `uq_team_operator` | unique_constraint | `UNIQUE (team_id, operator_id)` |
| `ticket_attachments` | `ticket_attachments_storage_key_key` | unique_constraint | `UNIQUE (storage_key)` |
| `time_tracking` | `ix_time_tracking_log_id` | unique_index | `CREATE UNIQUE INDEX ix_time_tracking_log_id ON public.time_tracking USING btree (log_id)` |
| `timesheet_headers` | `uq_timesheet_employee_period` | unique_constraint | `UNIQUE (employee_id, period_start, period_end)` |
| `tpm_actual_perf` | `tpm_actual_perf_tpm_promotion_id_key` | unique_constraint | `UNIQUE (tpm_promotion_id)` |
| `tpm_claims` | `tpm_claims_claim_no_key` | unique_constraint | `UNIQUE (claim_no)` |
| `tpm_expected_perf` | `tpm_expected_perf_tpm_promotion_id_key` | unique_constraint | `UNIQUE (tpm_promotion_id)` |
| `tpm_plans` | `tpm_plans_plan_code_key` | unique_constraint | `UNIQUE (plan_code)` |
| `tpm_promotions` | `tpm_promotions_promotion_code_key` | unique_constraint | `UNIQUE (promotion_code)` |
| `tpm_rebate_accruals` | `uq_rebate_accr` | unique_constraint | `UNIQUE (distributor_id, promotion_id, period_month)` |
| `training_assignments` | `uq_assignment_employee_training_session` | unique_constraint | `UNIQUE (employee_id, training_id, session_id)` |
| `training_feedback` | `uq_feedback_employee_training_session` | unique_constraint | `UNIQUE (employee_id, training_id, session_id)` |
| `training_programs` | `training_programs_training_code_key` | unique_constraint | `UNIQUE (training_code)` |
| `training_skills` | `training_skills_skill_code_key` | unique_constraint | `UNIQUE (skill_code)` |
| `treatment_chemical_records` | `ix_treatment_chemical_records_record_no` | unique_index | `CREATE UNIQUE INDEX ix_treatment_chemical_records_record_no ON public.treatment_chemical_records USING btree (record_no)` |
| `utility_alarm_events` | `ix_utility_alarm_events_event_no` | unique_index | `CREATE UNIQUE INDEX ix_utility_alarm_events_event_no ON public.utility_alarm_events USING btree (event_no)` |
| `utility_alarm_rules` | `ix_utility_alarm_rules_rule_code` | unique_index | `CREATE UNIQUE INDEX ix_utility_alarm_rules_rule_code ON public.utility_alarm_rules USING btree (rule_code)` |
| `utility_asset_categories` | `ix_utility_asset_categories_code` | unique_index | `CREATE UNIQUE INDEX ix_utility_asset_categories_code ON public.utility_asset_categories USING btree (code)` |
| `utility_assets` | `ix_utility_assets_asset_no` | unique_index | `CREATE UNIQUE INDEX ix_utility_assets_asset_no ON public.utility_assets USING btree (asset_no)` |
| `utility_bills` | `ix_utility_bills_bill_no` | unique_index | `CREATE UNIQUE INDEX ix_utility_bills_bill_no ON public.utility_bills USING btree (bill_no)` |
| `utility_cost_allocations` | `ix_utility_cost_allocations_allocation_no` | unique_index | `CREATE UNIQUE INDEX ix_utility_cost_allocations_allocation_no ON public.utility_cost_allocations USING btree (allocation_no)` |
| `utility_devices` | `ix_utility_devices_device_code` | unique_index | `CREATE UNIQUE INDEX ix_utility_devices_device_code ON public.utility_devices USING btree (device_code)` |
| `utility_readings` | `ix_utility_readings_reading_no` | unique_index | `CREATE UNIQUE INDEX ix_utility_readings_reading_no ON public.utility_readings USING btree (reading_no)` |
| `utility_tariffs` | `ix_utility_tariffs_tariff_code` | unique_index | `CREATE UNIQUE INDEX ix_utility_tariffs_tariff_code ON public.utility_tariffs USING btree (tariff_code)` |
| `utility_transactions` | `ix_utility_transactions_transaction_no` | unique_index | `CREATE UNIQUE INDEX ix_utility_transactions_transaction_no ON public.utility_transactions USING btree (transaction_no)` |
| `van_mpesa_payments` | `van_mpesa_payments_merchant_request_id_key` | unique_constraint | `UNIQUE (merchant_request_id)` |
| `van_payments` | `van_payments_offline_id_key` | unique_constraint | `UNIQUE (offline_id)` |
| `van_reconciliations` | `uq_van_recon_date` | unique_constraint | `UNIQUE (van_id, route_date)` |
| `van_rep_day_logs` | `uq_rep_day_log` | unique_constraint | `UNIQUE (rep_user_id, log_date)` |
| `van_rider_performance` | `uq_rider_perf_date` | unique_constraint | `UNIQUE (driver_id, perf_date)` |
| `van_sales_txns` | `ix_van_sales_txns_txn_no` | unique_index | `CREATE UNIQUE INDEX ix_van_sales_txns_txn_no ON public.van_sales_txns USING btree (txn_no)` |
| `van_sales_txns` | `van_sales_txns_offline_id_key` | unique_constraint | `UNIQUE (offline_id)` |
| `van_stock` | `uq_van_stock_item_batch` | unique_constraint | `UNIQUE (van_id, item_id, batch_id)` |
| `van_visits` | `van_visits_offline_id_key` | unique_constraint | `UNIQUE (offline_id)` |
| `vans` | `ix_vans_van_code` | unique_index | `CREATE UNIQUE INDEX ix_vans_van_code ON public.vans USING btree (van_code)` |
| `vat_returns` | `uq_vat_return_period` | unique_constraint | `UNIQUE (period_ym)` |
| `voice_callbacks` | `uq_voice_callback_open` | unique_index | `CREATE UNIQUE INDEX uq_voice_callback_open ON public.voice_callbacks USING btree (phone_number) WHERE ((state)::text = 'PENDING'::text)` |
| `voice_ivr_menus` | `voice_ivr_menus_phone_number_key` | unique_constraint | `UNIQUE (phone_number)` |
| `voice_provider_events` | `uq_voice_provider_event` | unique_constraint | `UNIQUE (provider, event_key)` |
| `voice_queues` | `voice_queues_name_key` | unique_constraint | `UNIQUE (name)` |
| `voice_voicemails` | `voice_voicemails_provider_recording_id_key` | unique_constraint | `UNIQUE (provider_recording_id)` |
| `warehouse_zones` | `uq_zone_warehouse_code` | unique_constraint | `UNIQUE (warehouse_id, code)` |
| `warehouses` | `ix_warehouses_code` | unique_index | `CREATE UNIQUE INDEX ix_warehouses_code ON public.warehouses USING btree (code)` |
| `waste_records` | `ix_waste_records_waste_id` | unique_index | `CREATE UNIQUE INDEX ix_waste_records_waste_id ON public.waste_records USING btree (waste_id)` |
| `wastewater_records` | `ix_wastewater_records_record_no` | unique_index | `CREATE UNIQUE INDEX ix_wastewater_records_record_no ON public.wastewater_records USING btree (record_no)` |
| `water_treatment_chemicals` | `ix_water_treatment_chemicals_chemical_code` | unique_index | `CREATE UNIQUE INDEX ix_water_treatment_chemicals_chemical_code ON public.water_treatment_chemicals USING btree (chemical_code)` |
| `water_treatment_chemicals` | `ix_wtc_chemical_code` | unique_index | `CREATE UNIQUE INDEX ix_wtc_chemical_code ON public.water_treatment_chemicals USING btree (chemical_code)` |
| `web_event_definitions` | `web_event_definitions_name_key` | unique_constraint | `UNIQUE (name)` |
| `web_identities` | `web_identities_pkey` | primary_key | `PRIMARY KEY (visitor_hash)` |
| `webhook_delivery_attempts` | `uq_webhook_delivery_attempts_replay_of` | unique_constraint | `UNIQUE (replay_of_id)` |
| `whatsapp_consents` | `ix_whatsapp_consents_phone` | unique_index | `CREATE UNIQUE INDEX ix_whatsapp_consents_phone ON public.whatsapp_consents USING btree (phone)` |
| `whatsapp_templates` | `ix_whatsapp_templates_template_name` | unique_index | `CREATE UNIQUE INDEX ix_whatsapp_templates_template_name ON public.whatsapp_templates USING btree (template_name)` |
| `wms_handling_units` | `ix_wms_handling_units_license_plate` | unique_index | `CREATE UNIQUE INDEX ix_wms_handling_units_license_plate ON public.wms_handling_units USING btree (license_plate)` |
| `wms_handling_units` | `uq_wms_handling_units_license_plate` | unique_constraint | `UNIQUE (license_plate)` |
| `wms_packing_records` | `ix_wms_packing_records_packing_no` | unique_index | `CREATE UNIQUE INDEX ix_wms_packing_records_packing_no ON public.wms_packing_records USING btree (packing_no)` |
| `wms_pick_waves` | `ix_wms_pick_waves_wave_no` | unique_index | `CREATE UNIQUE INDEX ix_wms_pick_waves_wave_no ON public.wms_pick_waves USING btree (wave_no)` |
| `wms_pick_waves` | `uq_wms_pick_waves_wave_no` | unique_constraint | `UNIQUE (wave_no)` |
| `wms_picking_tasks` | `ix_wms_picking_tasks_task_no` | unique_index | `CREATE UNIQUE INDEX ix_wms_picking_tasks_task_no ON public.wms_picking_tasks USING btree (task_no)` |
| `wms_replenishment_tasks` | `ix_wms_replenishment_tasks_task_no` | unique_index | `CREATE UNIQUE INDEX ix_wms_replenishment_tasks_task_no ON public.wms_replenishment_tasks USING btree (task_no)` |
| `work_centers` | `ix_work_centers_work_center_id` | unique_index | `CREATE UNIQUE INDEX ix_work_centers_work_center_id ON public.work_centers USING btree (work_center_id)` |
| `work_orders` | `ix_work_orders_work_order_id` | unique_index | `CREATE UNIQUE INDEX ix_work_orders_work_order_id ON public.work_orders USING btree (work_order_id)` |
