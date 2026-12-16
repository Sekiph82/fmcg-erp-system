"""Fresh-install schema parity (M52 closure gate).

The squashed baseline builds every table with metadata.create_all of the current models, so on a database installed from empty
the later migrations find their tables already there and skip what the models do not declare. The M52 gate measured the
difference between a database built from empty and one upgraded step by step (same head) and found:

1. The canonical downtime and sales-target triggers (0110, 0111) upsert with ON CONFLICT (source, source_id). On a database
   installed from empty 0088 had already made those keys (company_id, source, source_id), so every write to the downtime stores
   and daily targets failed there. The triggers now name the constraint, which keeps its name in both shapes.
2. 50 CHECK constraints, 130 server defaults, 5 NOT NULL, 1 nullable column, 5 smallint columns and 4 indexes that the migrations
   create but the models do not declare were missing (or different) on a database installed from empty. They are added here;
   every step is a no-op on a database that already has them.

Unique keys that 0088 made per company on a database installed from empty while a later migration kept them global stay as they
are: both shapes enforce the key inside a company and the code names constraints, not column lists.

Downgrade restores the two trigger functions; the parity steps are left in place (they only add what step-by-step databases
already have).

Revision ID: 20270126_0310
Revises: 20270125_0300
"""
import sqlalchemy as sa
from alembic import op

revision = "20270126_0310"
down_revision = "20270125_0300"
branch_labels = None
depends_on = None

UPSERTS = (("downtime_canonical_sync", "uq_downtime_records_source"), ("sales_target_sync", "uq_sales_targets_source"))
OLD_TARGET = "ON CONFLICT (source, source_id)"


def _swap_upsert_target(bind, forward: bool) -> None:
    for fn, con in UPSERTS:
        if not bind.execute(sa.text("SELECT to_regprocedure(:f) IS NOT NULL"), {"f": f"{fn}()"}).scalar():
            continue
        src = bind.execute(sa.text("SELECT pg_get_functiondef(CAST(:f AS regprocedure))"), {"f": f"{fn}()"}).scalar()
        new_target = f"ON CONFLICT ON CONSTRAINT {con}"
        a, b = (OLD_TARGET, new_target) if forward else (new_target, OLD_TARGET)
        if a in src:
            bind.exec_driver_sql(src.replace(a, b))


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def upgrade() -> None:
    bind = op.get_bind()
    _swap_upsert_target(bind, True)

    def col(t: str, c: str):
        return bind.execute(sa.text(
            "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"), {"t": t, "c": c}).first()

    for t, c, default in DEFAULTS:
        r = col(t, c)
        if r is not None and r[2] != default:
            bind.exec_driver_sql(f"ALTER TABLE {_q(t)} ALTER COLUMN {_q(c)} SET DEFAULT {default}")
    for t, c in NOT_NULL:
        r = col(t, c)
        if r is not None and r[1] == "YES":
            bind.exec_driver_sql(f"UPDATE {_q(t)} SET {_q(c)} = now() WHERE {_q(c)} IS NULL")
            bind.exec_driver_sql(f"ALTER TABLE {_q(t)} ALTER COLUMN {_q(c)} SET NOT NULL")
    for t, c in NULLABLE:
        r = col(t, c)
        if r is not None and r[1] == "NO":
            bind.exec_driver_sql(f"ALTER TABLE {_q(t)} ALTER COLUMN {_q(c)} DROP NOT NULL")
    for t, c, typ in TYPES:
        r = col(t, c)
        if r is not None and r[0] != typ:
            bind.exec_driver_sql(f"ALTER TABLE {_q(t)} ALTER COLUMN {_q(c)} TYPE {typ} USING {_q(c)}::{typ}")
    for t, name, definition in CHECKS:
        if bind.execute(sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": t}).scalar() and not bind.execute(sa.text(
                "SELECT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND conname = :n)"),
                {"t": t, "n": name}).scalar():
            bind.exec_driver_sql(f"ALTER TABLE {_q(t)} ADD CONSTRAINT {_q(name)} {definition}")
    for t, _name, ddl in INDEXES:
        if bind.execute(sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": t}).scalar():
            bind.exec_driver_sql(ddl)


def downgrade() -> None:
    _swap_upsert_target(op.get_bind(), False)


# Measured on the M52 gate: values of the step-by-step upgraded database where the database installed from empty differed.
DEFAULTS = (
    ('accountant_export_jobs', 'active', 'true'),
    ('accountant_export_jobs', 'file_format', "'xlsx'::character varying"),
    ('accountant_export_jobs', 'frequency', "'monthly'::character varying"),
    ('accountant_export_jobs', 'period', "'previous_month'::character varying"),
    ('attendance_exceptions', 'status', "'PENDING'::character varying"),
    ('attendance_sites', 'is_active', 'true'),
    ('attendance_sites', 'max_accuracy_m', '100'),
    ('attendance_sites', 'radius_m', '150'),
    ('attendance_sites', 'timezone', "'Africa/Nairobi'::character varying"),
    ('attendance_terminals', 'is_active', 'true'),
    ('claim_use_flags', 'status', "'open'::character varying"),
    ('connect_assistant_rooms', 'created_at', 'now()'),
    ('connect_notices', 'attempts', '0'),
    ('connect_notices', 'created_at', 'now()'),
    ('connect_notices', 'status', "'queued'::character varying"),
    ('connect_partner_events', 'attempts', '0'),
    ('connect_partner_events', 'created_at', 'now()'),
    ('connect_partner_events', 'status', "'queued'::character varying"),
    ('connect_push_subscriptions', 'created_at', 'now()'),
    ('connect_sync_state', 'updated_at', 'now()'),
    ('dealer_mpesa_accounts', 'account_rule', "'order_code'::character varying"),
    ('dealer_mpesa_accounts', 'environment', "'sandbox'::character varying"),
    ('dealer_mpesa_accounts', 'is_active', 'true'),
    ('dealer_mpesa_payments', 'applied_amount', "'0'::numeric"),
    ('dealer_mpesa_payments', 'direction', "'in'::character varying"),
    ('dealer_mpesa_payments', 'match_status', "'NONE'::character varying"),
    ('dealer_mpesa_payments', 'review_status', "'NONE'::character varying"),
    ('dealer_mpesa_payments', 'status', "'PENDING'::character varying"),
    ('dealer_order_lines', 'delivered_quantity', "'0'::numeric"),
    ('dealer_order_lines', 'reserved_quantity', "'0'::numeric"),
    ('dealer_orders', 'currency', "'KES'::character varying"),
    ('dealer_orders', 'paid_amount', "'0'::numeric"),
    ('dealer_orders', 'payment_status', "'UNPAID'::character varying"),
    ('dealer_orders', 'status', "'PENDING'::character varying"),
    ('dealer_orders', 'total', "'0'::numeric"),
    ('dealer_retail_prices', 'is_active', 'true'),
    ('dealer_retailer_assignments', 'is_active', 'true'),
    ('dealer_stock', 'quantity_on_hand', "'0'::numeric"),
    ('dealer_stock', 'quantity_reserved', "'0'::numeric"),
    ('dealer_tiers', 'is_active', 'true'),
    ('document_templates', 'created_at', 'now()'),
    ('document_templates', 'locale', "'en'::character varying"),
    ('document_templates', 'status', "'DRAFT'::character varying"),
    ('ds_channels', 'active', 'true'),
    ('ds_runs', 'chunks', "'[]'::json"),
    ('ds_runs', 'input_truncated', 'false'),
    ('ds_runs', 'retries', '0'),
    ('ds_runs', 'warnings', "'[]'::json"),
    ('field_screen_timings', 'saved_copy', 'false'),
    ('formulab_reconciliation_findings', 'status', "'open'::character varying"),
    ('integration_circuit_state', 'consecutive_failures', '0'),
    ('integration_circuit_state', 'state', "'CLOSED'::character varying"),
    ('integration_circuit_state', 'trip_count', '0'),
    ('integration_config_versions', 'environment', "'sandbox'::character varying"),
    ('integration_config_versions', 'installed_version', "'1.0.0'::character varying"),
    ('integration_config_versions', 'tenant_key', "'default'::character varying"),
    ('integration_cost_ledger', 'currency', "'USD'::character varying"),
    ('integration_usage', 'bytes', "'0'::bigint"),
    ('integration_usage', 'calls', '0'),
    ('integration_usage', 'errors', '0'),
    ('integration_usage', 'rows', '0'),
    ('iot_edge_events', 'review_status', "'RECORDED'::character varying"),
    ('pilot_batch_records', 'measurements', "'[]'::json"),
    ('pilot_batch_records', 'status', "'open'::character varying"),
    ('pos_sale_lines', 'discount_amount', '0'),
    ('pos_sale_lines', 'returned_qty', '0'),
    ('pos_sales', 'sale_type', "'SALE'::character varying"),
    ('pos_session_reports', 'status', "'FINAL'::character varying"),
    ('product_claims', 'status', "'approved'::character varying"),
    ('product_claims', 'status_detail', "'supported'::character varying"),
    ('product_claims', 'version', '1'),
    ('retest_requests', 'auto_opened', 'false'),
    ('sds_records', 'dangerous_goods', 'false'),
    ('sds_records', 'language', "'en'::character varying"),
    ('sds_records', 'revision_no', '1'),
    ('sds_records', 'status', "'current'::character varying"),
    ('shipment_crates', 'status', "'PACKED'::character varying"),
    ('social_automations', 'clicks', '0'),
    ('social_automations', 'daily_cap', '200'),
    ('social_automations', 'keywords', "'[]'::json"),
    ('social_automations', 'media_ids', "'[]'::json"),
    ('social_automations', 'status', "'DRAFT'::character varying"),
    ('social_automations', 'whole_word', 'true'),
    ('social_dm_log', 'attempts', '0'),
    ('social_dm_log', 'clicks', '0'),
    ('social_dm_log', 'requeues', '0'),
    ('social_dm_log', 'status', "'PENDING'::character varying"),
    ('stability_studies', 'has_open_critical_failure', 'false'),
    ('vault_asset_versions', 'erp_status', "'pending_approval'::character varying"),
    ('vault_asset_versions', 'last_event_seq', '0'),
    ('vault_mismatches', 'severity', "'warning'::character varying"),
    ('vault_mismatches', 'source', "'vault'::character varying"),
    ('vault_mismatches', 'status', "'open'::character varying"),
    ('vault_requests', 'notes', "''::text"),
    ('vault_requests', 'push_pending', 'true'),
    ('vault_requests', 'requester', "''::character varying"),
    ('vault_requests', 'source', "'manual'::character varying"),
    ('vault_requests', 'status', "'open'::character varying"),
    ('vault_sync_state', 'feed_cursor', '0'),
    ('voice_ai_flows', 'status', "'DRAFT'::character varying"),
    ('voice_ai_sessions', 'language', "'en'::character varying"),
    ('voice_ai_sessions', 'status', "'ACTIVE'::character varying"),
    ('voice_ai_sessions', 'turns', '0'),
    ('voice_campaign_attempts', 'status', "'QUEUED'::character varying"),
    ('voice_campaign_contacts', 'attempts', '0'),
    ('voice_campaign_contacts', 'result', "'{}'::jsonb"),
    ('voice_campaign_contacts', 'state', "'PENDING'::character varying"),
    ('voice_campaigns', 'days', "'012345'::character varying"),
    ('voice_campaigns', 'holidays', "'[]'::jsonb"),
    ('voice_campaigns', 'language', "'en'::character varying"),
    ('voice_campaigns', 'max_attempts', '3'),
    ('voice_campaigns', 'max_concurrent', '2'),
    ('voice_campaigns', 'retry_minutes', '120'),
    ('voice_campaigns', 'status', "'DRAFT'::character varying"),
    ('voice_campaigns', 'window_end', '19'),
    ('voice_campaigns', 'window_start', '8'),
    ('voice_queues', 'ai_agent', 'false'),
    ('voice_queues', 'language', "'en'::character varying"),
    ('voice_queues', 'textback_templates', "'{}'::jsonb"),
    ('voice_textbacks', 'attempts', '0'),
    ('voice_textbacks', 'language', "'en'::character varying"),
    ('voice_textbacks', 'missed_count', '1'),
    ('voice_textbacks', 'preset', "'AVAILABLE'::character varying"),
    ('voice_textbacks', 'status', "'PENDING'::character varying"),
    ('web_push_deliveries', 'attempts', '0'),
    ('web_push_deliveries', 'created_at', 'now()'),
    ('web_push_deliveries', 'critical', 'false'),
    ('web_push_deliveries', 'status', "'queued'::character varying"),
    ('web_push_settings', 'show_preview', 'false'),
    ('web_push_settings', 'time_zone', "'Africa/Nairobi'::character varying"),
)
NOT_NULL = (
    ('attendance_exceptions', 'created_at'),
    ('attendance_location_checks', 'created_at'),
    ('attendance_punches', 'created_at'),
    ('attendance_sites', 'created_at'),
    ('attendance_terminals', 'created_at'),
)
NULLABLE = (
    ('attendance_exceptions', 'requested_by'),
)
TYPES = (
    ('voice_campaign_contacts', 'attempts', 'smallint'),
    ('voice_campaigns', 'max_attempts', 'smallint'),
    ('voice_campaigns', 'max_concurrent', 'smallint'),
    ('voice_campaigns', 'window_end', 'smallint'),
    ('voice_campaigns', 'window_start', 'smallint'),
)
CHECKS = (
    ('attendance_sites', 'attendance_sites_lat_check', "CHECK (((lat >= ('-90'::integer)::numeric) AND (lat <= (90)::numeric)))"),
    ('attendance_sites', 'attendance_sites_lng_check', "CHECK (((lng >= ('-180'::integer)::numeric) AND (lng <= (180)::numeric)))"),
    ('attendance_sites', 'attendance_sites_max_accuracy_m_check', 'CHECK (((max_accuracy_m >= 5) AND (max_accuracy_m <= 1000)))'),
    ('attendance_sites', 'attendance_sites_radius_m_check', 'CHECK (((radius_m >= 10) AND (radius_m <= 5000)))'),
    ('crate_movements', 'crate_movements_kind_check', "CHECK (((kind)::text = ANY ((ARRAY['OUT'::character varying, 'RETURN'::character varying])::text[])))"),
    ('crate_movements', 'crate_movements_qty_check', 'CHECK ((qty > 0))'),
    ('dealer_mpesa_accounts', 'ck_dealer_mpesa_env', "CHECK (((environment)::text = ANY ((ARRAY['sandbox'::character varying, 'production'::character varying])::text[])))"),
    ('dealer_mpesa_accounts', 'ck_dealer_mpesa_kind', "CHECK (((kind)::text = ANY ((ARRAY['till'::character varying, 'paybill'::character varying])::text[])))"),
    ('dealer_mpesa_accounts', 'ck_dealer_mpesa_rule', "CHECK (((account_rule)::text = ANY ((ARRAY['order_code'::character varying, 'retailer_code'::character varying])::text[])))"),
    ('dealer_mpesa_payments', 'ck_dealer_mpesa_channel', "CHECK (((channel)::text = ANY ((ARRAY['stk'::character varying, 'c2b'::character varying])::text[])))"),
    ('dealer_mpesa_payments', 'ck_dealer_mpesa_direction', "CHECK (((direction)::text = ANY ((ARRAY['in'::character varying, 'upstream'::character varying])::text[])))"),
    ('dealer_mpesa_payments', 'ck_dealer_mpesa_match', "CHECK (((match_status)::text = ANY ((ARRAY['NONE'::character varying, 'MATCHED'::character varying, 'PARTIAL'::character varying, 'OVERPAID'::character varying, 'UNMATCHED'::character varying, 'RESOLVED'::character varying])::text[])))"),
    ('dealer_mpesa_payments', 'ck_dealer_mpesa_review', "CHECK (((review_status)::text = ANY ((ARRAY['NONE'::character varying, 'OPEN'::character varying, 'RESOLVED'::character varying])::text[])))"),
    ('dealer_mpesa_payments', 'ck_dealer_mpesa_status', "CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'SUCCESS'::character varying, 'FAILED'::character varying, 'CANCELLED'::character varying, 'TIMEOUT'::character varying])::text[])))"),
    ('delivery_trips', 'delivery_trips_last_lat_check', "CHECK (((last_lat >= ('-90'::integer)::numeric) AND (last_lat <= (90)::numeric)))"),
    ('delivery_trips', 'delivery_trips_last_lng_check', "CHECK (((last_lng >= ('-180'::integer)::numeric) AND (last_lng <= (180)::numeric)))"),
    ('document_templates', 'document_templates_check', 'CHECK (((approved_by_id IS NULL) OR (approved_by_id <> created_by_id)))'),
    ('document_templates', 'document_templates_status_check', "CHECK (((status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'RETIRED'::character varying])::text[])))"),
    ('lots', 'ck_lots_qc_status', "CHECK (((qc_status)::text = ANY ((ARRAY['released'::character varying, 'quarantine'::character varying, 'rejected'::character varying, 'pending'::character varying])::text[])))"),
    ('pilot_batch_limits', 'ck_pilot_batch_limits_positive', 'CHECK (((max_mass_kg > (0)::numeric) AND (max_count_pcs > (0)::numeric)))'),
    ('pos_cash_movements', 'pos_cash_movements_amount_check', 'CHECK ((amount > (0)::numeric))'),
    ('pos_cash_movements', 'pos_cash_movements_kind_check', "CHECK (((kind)::text = ANY ((ARRAY['DROP'::character varying, 'PAYOUT'::character varying])::text[])))"),
    ('pos_payments', 'pos_payments_amount_check', 'CHECK ((amount > (0)::numeric))'),
    ('pos_payments', 'pos_payments_method_check', "CHECK (((method)::text = ANY ((ARRAY['CASH'::character varying, 'MPESA'::character varying, 'CARD'::character varying])::text[])))"),
    ('pos_sale_lines', 'pos_sale_lines_check', 'CHECK (((returned_qty >= (0)::numeric) AND (returned_qty <= qty)))'),
    ('pos_sale_lines', 'pos_sale_lines_discount_amount_check', 'CHECK ((discount_amount >= (0)::numeric))'),
    ('pos_sales', 'pos_sales_sale_type_check', "CHECK (((sale_type)::text = ANY ((ARRAY['SALE'::character varying, 'RETURN'::character varying])::text[])))"),
    ('pos_session_reports', 'pos_session_reports_kind_check', "CHECK (((kind)::text = ANY ((ARRAY['X'::character varying, 'Z'::character varying])::text[])))"),
    ('pos_session_reports', 'pos_session_reports_status_check', "CHECK (((status)::text = ANY ((ARRAY['FINAL'::character varying, 'PENDING_APPROVAL'::character varying, 'APPROVED'::character varying])::text[])))"),
    ('shipment_crates', 'shipment_crates_seq_check', 'CHECK ((seq > 0))'),
    ('shipment_crates', 'shipment_crates_status_check', "CHECK (((status)::text = ANY ((ARRAY['PACKED'::character varying, 'LOADED'::character varying, 'DELIVERED'::character varying])::text[])))"),
    ('social_automations', 'social_automations_daily_cap_check', 'CHECK (((daily_cap >= 1) AND (daily_cap <= 5000)))'),
    ('social_automations', 'social_automations_status_check', "CHECK (((status)::text = ANY ((ARRAY['DRAFT'::character varying, 'PENDING_APPROVAL'::character varying, 'LIVE'::character varying, 'PAUSED'::character varying])::text[])))"),
    ('social_dm_log', 'social_dm_log_status_check', "CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'SENT'::character varying, 'FAILED'::character varying, 'SKIPPED_RATE_LIMIT'::character varying, 'SKIPPED_DAILY_CAP'::character varying, 'SKIPPED_TOO_OLD'::character varying, 'SKIPPED_OPTED_OUT'::character varying, 'SKIPPED_PAUSED'::character varying])::text[])))"),
    ('van_reconciliations', 'van_reconciliations_cash_counted_check', 'CHECK ((cash_counted >= (0)::numeric))'),
    ('vans', 'vans_last_lat_check', "CHECK (((last_lat >= ('-90'::integer)::numeric) AND (last_lat <= (90)::numeric)))"),
    ('vans', 'vans_last_lng_check', "CHECK (((last_lng >= ('-180'::integer)::numeric) AND (last_lng <= (180)::numeric)))"),
    ('voice_agent_presence', 'voice_agent_presence_preset_check', "CHECK (((preset)::text = ANY ((ARRAY['AVAILABLE'::character varying, 'IN_MEETING'::character varying, 'DRIVING'::character varying, 'AT_LUNCH'::character varying, 'CUSTOM'::character varying])::text[])))"),
    ('voice_ai_flows', 'voice_ai_flows_status_check', "CHECK (((status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'RETIRED'::character varying])::text[])))"),
    ('voice_ai_sessions', 'voice_ai_sessions_language_check', "CHECK (((language)::text = ANY ((ARRAY['en'::character varying, 'sw'::character varying, 'tr'::character varying])::text[])))"),
    ('voice_ai_sessions', 'voice_ai_sessions_status_check', "CHECK (((status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'TRANSFERRED'::character varying, 'ENDED'::character varying, 'ABANDONED'::character varying])::text[])))"),
    ('voice_campaign_attempts', 'voice_campaign_attempts_status_check', "CHECK (((status)::text = ANY ((ARRAY['QUEUED'::character varying, 'DIALING'::character varying, 'ANSWERED'::character varying, 'NO_ANSWER'::character varying, 'BUSY'::character varying, 'VOICEMAIL'::character varying, 'FAILED'::character varying, 'COMPLETED'::character varying])::text[])))"),
    ('voice_campaign_contacts', 'voice_campaign_contacts_state_check', "CHECK (((state)::text = ANY ((ARRAY['PENDING'::character varying, 'DIALING'::character varying, 'IN_CALL'::character varying, 'DONE'::character varying, 'DNC'::character varying, 'EXHAUSTED'::character varying])::text[])))"),
    ('voice_campaigns', 'voice_campaigns_language_check', "CHECK (((language)::text = ANY ((ARRAY['en'::character varying, 'sw'::character varying, 'tr'::character varying])::text[])))"),
    ('voice_campaigns', 'voice_campaigns_status_check', "CHECK (((status)::text = ANY ((ARRAY['DRAFT'::character varying, 'RUNNING'::character varying, 'PAUSED'::character varying, 'DONE'::character varying])::text[])))"),
    ('voice_queues', 'voice_queues_language_check', "CHECK (((language)::text = ANY ((ARRAY['en'::character varying, 'sw'::character varying, 'tr'::character varying])::text[])))"),
    ('voice_textbacks', 'voice_textbacks_language_check', "CHECK (((language)::text = ANY ((ARRAY['en'::character varying, 'sw'::character varying, 'tr'::character varying])::text[])))"),
    ('voice_textbacks', 'voice_textbacks_status_check', "CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'SENT'::character varying, 'FAILED'::character varying, 'SKIPPED_OPTED_OUT'::character varying, 'NOT_CONFIGURED'::character varying])::text[])))"),
    ('web_push_settings', 'web_push_settings_quiet_end_check', 'CHECK (((quiet_end >= 0) AND (quiet_end <= 23)))'),
    ('web_push_settings', 'web_push_settings_quiet_start_check', 'CHECK (((quiet_start >= 0) AND (quiet_start <= 23)))'),
)
INDEXES = (
    ('document_templates', 'ix_document_templates_company_id', 'CREATE INDEX IF NOT EXISTS ix_document_templates_company_id ON public.document_templates USING btree (company_id)'),
    ('formulab_reconciliation_findings', 'ix_formulab_recon_status', 'CREATE INDEX IF NOT EXISTS ix_formulab_recon_status ON public.formulab_reconciliation_findings USING btree (status)'),
    ('formulab_reconciliation_findings', 'uq_formulab_recon_ref', 'CREATE UNIQUE INDEX IF NOT EXISTS uq_formulab_recon_ref ON public.formulab_reconciliation_findings USING btree (company_id, ref)'),
    ('pilot_batch_limits', 'uq_pilot_batch_limits_company', 'CREATE UNIQUE INDEX IF NOT EXISTS uq_pilot_batch_limits_company ON public.pilot_batch_limits USING btree (company_id)'),
)
