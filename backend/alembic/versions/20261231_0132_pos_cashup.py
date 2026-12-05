"""M56.S02.T002: POS cash drops / paid-outs, X and Z reports with variance approval, eTIMS fields on POS sales.

Revision ID: 20261231_0132
Revises: 20261231_0131
"""
from alembic import op

from app.db import tenancy as T

revision = "20261231_0132"
down_revision = "20261231_0131"
branch_labels = None
depends_on = None

TABLES = ("pos_cash_movements", "pos_session_reports")


def upgrade() -> None:
    op.execute("""
        ALTER TABLE pos_sales
            ADD COLUMN IF NOT EXISTS etims_status varchar(20),
            ADD COLUMN IF NOT EXISTS etims_receipt_no varchar(100),
            ADD COLUMN IF NOT EXISTS etims_qr varchar(500)""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS pos_cash_movements (
            id uuid PRIMARY KEY,
            session_id uuid NOT NULL REFERENCES pos_sessions(id) ON DELETE CASCADE,
            kind varchar(10) NOT NULL CHECK (kind IN ('DROP', 'PAYOUT')),
            amount numeric(14, 2) NOT NULL CHECK (amount > 0),
            reason varchar(200),
            created_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_pos_cash_movements_session_id ON pos_cash_movements (session_id)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS pos_session_reports (
            id uuid PRIMARY KEY,
            session_id uuid NOT NULL REFERENCES pos_sessions(id) ON DELETE CASCADE,
            kind varchar(1) NOT NULL CHECK (kind IN ('X', 'Z')),
            report_no varchar(50) NOT NULL,
            status varchar(20) NOT NULL DEFAULT 'FINAL' CHECK (status IN ('FINAL', 'PENDING_APPROVAL', 'APPROVED')),
            totals jsonb NOT NULL,
            variance numeric(14, 2),
            created_by uuid REFERENCES users(id) ON DELETE SET NULL,
            approved_by uuid REFERENCES users(id) ON DELETE SET NULL,
            approved_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_pos_session_reports_session_id ON pos_session_reports (session_id)")
    bind = op.get_bind()
    company = T.ensure_default_company(bind)
    for t in TABLES:
        T.apply_tenant_table(bind, t, company)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_pos_session_reports_no ON pos_session_reports (company_id, report_no)")


def downgrade() -> None:
    bind = op.get_bind()
    for t in TABLES:
        T.forget_tenant_table(bind, t)
        op.execute(f"DROP TABLE IF EXISTS {t}")
    op.execute("ALTER TABLE pos_sales DROP COLUMN IF EXISTS etims_qr, DROP COLUMN IF EXISTS etims_receipt_no, "
               "DROP COLUMN IF EXISTS etims_status")
