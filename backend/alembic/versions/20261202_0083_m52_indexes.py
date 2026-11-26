"""M52.S01.T005 query-tuning indexes, found with EXPLAIN (ANALYZE, BUFFERS) on the T001 synthetic scale
(100k contacts, 25k customers, 250k orders/invoices, 500k stock movements, 500k CRM activities; see
coordination/milestones/M52/perf/QUERY_TUNING.md for before/after plans).

All statements are CREATE INDEX IF NOT EXISTS (safe to re-run, no data change). Trigram (pg_trgm) indexes serve the
`ILIKE '%term%'` global search / contact search; they are created only when the extension can be installed (managed hosts may
forbid it), otherwise skipped and the plain b-tree indexes still apply. Downgrade drops only the indexes created here.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261202_0083"
down_revision = "20261202_0082"
branch_labels = None
depends_on = None

BTREE = [
    # CRM lists / dashboard (ORDER BY created_at DESC, due_datetime; filters by status/type/result)
    ("ix_m52_crm_records_created", "crm_records", "(created_at DESC)"),
    ("ix_m52_crm_records_status_created", "crm_records", "(status, created_at DESC)"),
    ("ix_m52_crm_records_type_status_created", "crm_records", "(record_type, status, created_at DESC)"),
    ("ix_m52_crm_activities_record_due", "crm_activities", "(crm_record_id, due_datetime)"),
    ("ix_m52_crm_activities_due", "crm_activities", "(due_datetime)"),
    ("ix_m52_crm_activities_result_due", "crm_activities", "(result_status, due_datetime)"),
    ("ix_m52_crm_contacts_name", "crm_contacts", "(full_name)"),
    # sales / finance lists and receivables
    ("ix_m52_so_date_created", "sales_orders", "(order_date DESC, created_at DESC)"),
    ("ix_m52_invoices_due_date", "invoices", "(due_date, invoice_date DESC)"),
    ("ix_m52_invoices_customer", "invoices", "(customer_id)"),
    ("ix_m52_invoices_so", "invoices", "(so_id)"),
    ("ix_m52_invoices_status_due", "invoices", "(status, due_date)"),
    # warehouse: movement/stock paths were already served by ix_stock_movements_accounting_scan/ix_stock_mov_product_id at 500k
    # movements (EXPLAIN in QUERY_TUNING.md), so no movement index is added; stock lookups by product had a seq scan
    ("ix_m52_stocks_product", "stocks", "(product_id)"),
]
TRIGRAM = [
    ("ix_m52_trgm_customers_name", "customers", "name"),
    ("ix_m52_trgm_so_order_no", "sales_orders", "order_no"),
    ("ix_m52_trgm_invoices_invoice_no", "invoices", "invoice_no"),
    ("ix_m52_trgm_contacts_name", "crm_contacts", "full_name"),
    ("ix_m52_trgm_contacts_email", "crm_contacts", "email"),
    ("ix_m52_trgm_contacts_phone", "crm_contacts", "phone"),
]


def _has_trgm(bind) -> bool:
    if bind.execute(sa.text("select 1 from pg_extension where extname='pg_trgm'")).scalar():
        return True
    try:
        with bind.begin_nested():
            bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        return True
    except Exception:
        return False


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for name, table, cols in BTREE:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} {cols}")
    if _has_trgm(bind):
        for name, table, col in TRIGRAM:
            op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} USING gin ({col} gin_trgm_ops)")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for name, *_ in [*TRIGRAM, *BTREE]:
        op.execute(f"DROP INDEX IF EXISTS {name}")
