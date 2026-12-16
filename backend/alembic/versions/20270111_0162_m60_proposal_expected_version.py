"""M60 INT-019: sync_commands keeps the expected target version and the payload digest as submitted, so an approval can detect a
stale proposal (the target changed since) and a changed payload."""
from alembic import op

revision = "20270111_0162"
down_revision = "20270111_0161"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sync_commands ADD COLUMN IF NOT EXISTS expected_version integer")
    op.execute("ALTER TABLE sync_commands ADD COLUMN IF NOT EXISTS payload_digest varchar(64)")


def downgrade() -> None:
    op.execute("ALTER TABLE sync_commands DROP COLUMN IF EXISTS payload_digest")
    op.execute("ALTER TABLE sync_commands DROP COLUMN IF EXISTS expected_version")
