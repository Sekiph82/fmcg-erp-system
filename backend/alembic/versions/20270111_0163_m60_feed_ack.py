"""M60 INT-023: service_accounts.acked_sequence / acked_at - the highest change-feed sequence a client confirmed it APPLIED
(sync health measures this, not how far it read)."""
from alembic import op

revision = "20270111_0163"
down_revision = "20270111_0162"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE service_accounts ADD COLUMN IF NOT EXISTS acked_sequence bigint")
    op.execute("ALTER TABLE service_accounts ADD COLUMN IF NOT EXISTS acked_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE service_accounts DROP COLUMN IF EXISTS acked_at")
    op.execute("ALTER TABLE service_accounts DROP COLUMN IF EXISTS acked_sequence")
