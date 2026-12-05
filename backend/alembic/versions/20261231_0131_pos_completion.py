"""M56.S02.T001: POS returns, holds, split tenders, fixed line discounts, register warehouse (pos_payments is a tenant table).

Revision ID: 20261231_0131
Revises: 20261231_0130
"""
from alembic import op

from app.db import tenancy as T

revision = "20261231_0131"
down_revision = "20261231_0130"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE possalestatus ADD VALUE IF NOT EXISTS 'HELD'")
    op.execute("ALTER TYPE possalestatus ADD VALUE IF NOT EXISTS 'RELEASED'")
    op.execute("ALTER TABLE pos_sessions ADD COLUMN IF NOT EXISTS warehouse_id uuid REFERENCES warehouses(id) ON DELETE RESTRICT")
    op.execute("""
        ALTER TABLE pos_sales
            ADD COLUMN IF NOT EXISTS sale_type varchar(10) NOT NULL DEFAULT 'SALE' CHECK (sale_type IN ('SALE', 'RETURN')),
            ADD COLUMN IF NOT EXISTS original_sale_id uuid REFERENCES pos_sales(id) ON DELETE RESTRICT,
            ADD COLUMN IF NOT EXISTS register_id varchar(50),
            ADD COLUMN IF NOT EXISTS held_until timestamptz""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_pos_sales_original_sale_id ON pos_sales (original_sale_id)")
    op.execute("""
        ALTER TABLE pos_sale_lines
            ADD COLUMN IF NOT EXISTS discount_amount numeric(14, 2) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
            ADD COLUMN IF NOT EXISTS returned_qty numeric(14, 3) NOT NULL DEFAULT 0 CHECK (returned_qty >= 0 AND returned_qty <= qty),
            ADD COLUMN IF NOT EXISTS original_line_id uuid REFERENCES pos_sale_lines(id) ON DELETE RESTRICT""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS pos_payments (
            id uuid PRIMARY KEY,
            sale_id uuid NOT NULL REFERENCES pos_sales(id) ON DELETE CASCADE,
            method varchar(10) NOT NULL CHECK (method IN ('CASH', 'MPESA', 'CARD')),
            amount numeric(14, 2) NOT NULL CHECK (amount > 0),
            reference varchar(100),
            mpesa_transaction_id uuid UNIQUE REFERENCES integration_mpesa_transactions(id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_pos_payments_sale_id ON pos_payments (sale_id)")
    bind = op.get_bind()
    T.apply_tenant_table(bind, "pos_payments", T.ensure_default_company(bind))


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), "pos_payments")
    op.execute("DROP TABLE IF EXISTS pos_payments")
    op.execute("ALTER TABLE pos_sale_lines DROP COLUMN IF EXISTS original_line_id, DROP COLUMN IF EXISTS returned_qty, "
               "DROP COLUMN IF EXISTS discount_amount")
    op.execute("ALTER TABLE pos_sales DROP COLUMN IF EXISTS held_until, DROP COLUMN IF EXISTS register_id, "
               "DROP COLUMN IF EXISTS original_sale_id, DROP COLUMN IF EXISTS sale_type")
    op.execute("ALTER TABLE pos_sessions DROP COLUMN IF EXISTS warehouse_id")
    # enum values HELD / RELEASED stay (PostgreSQL cannot drop an enum value); no row uses them after the hold rows are gone
    op.execute("UPDATE pos_sales SET status = 'VOIDED' WHERE status::text IN ('HELD', 'RELEASED')")
