"""Van day-end (owner 2026-12-07): the cash the driver owes, the cash counted, the difference and the day's journal entry.

Revision ID: 20261231_0143
Revises: 20261231_0142
"""
from alembic import op

revision = "20261231_0143"
down_revision = "20261231_0142"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE van_reconciliations
            ADD COLUMN IF NOT EXISTS cash_due numeric(14,2),
            ADD COLUMN IF NOT EXISTS cash_counted numeric(14,2) CHECK (cash_counted >= 0),
            ADD COLUMN IF NOT EXISTS cash_variance numeric(14,2),
            ADD COLUMN IF NOT EXISTS journal_entry_id uuid REFERENCES journal_entries(id)""")


def downgrade() -> None:
    op.execute("ALTER TABLE van_reconciliations DROP COLUMN IF EXISTS journal_entry_id, DROP COLUMN IF EXISTS cash_variance, "
               "DROP COLUMN IF EXISTS cash_counted, DROP COLUMN IF EXISTS cash_due")
