"""M52.S01.T016 review fixes: explicit payment idempotency keys.

payments / purchase_payments get a nullable ``idempotency_key`` column and a partial unique index per (invoice, user, key). Only an explicit
client Idempotency-Key dedupes a payment; a free-text reference never does (it legitimately repeats). Downgrade drops the indexes and columns
(the keys are request plumbing, not accounting evidence).
"""

from alembic import op
import sqlalchemy as sa

revision = "20261202_0087"
down_revision = "20261202_0086"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for table, idx in (("payments", "uq_payments_idem"), ("purchase_payments", "uq_purchase_payments_idem")):
        if insp.has_table(table):
            op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(100)")
            op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {idx} ON {table} (invoice_id, created_by_id, idempotency_key) "
                       "WHERE idempotency_key IS NOT NULL")


def downgrade() -> None:
    for table, idx in (("payments", "uq_payments_idem"), ("purchase_payments", "uq_purchase_payments_idem")):
        op.execute(f"DROP INDEX IF EXISTS {idx}")
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS idempotency_key")
