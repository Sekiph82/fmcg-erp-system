"""M57.S03.T009: sync health facts on the identity tables (global, like the tables themselves): when a service account or a desktop
was last seen and with which client version (X-Client-Version), and how far a service account has read its company's change feed."""
from alembic import op

revision = "20261222_0113"
down_revision = "20261221_0112"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE service_accounts ADD COLUMN IF NOT EXISTS last_seen_at timestamptz")
    op.execute("ALTER TABLE service_accounts ADD COLUMN IF NOT EXISTS client_version varchar(100)")
    op.execute("ALTER TABLE service_accounts ADD COLUMN IF NOT EXISTS last_feed_sequence bigint")
    op.execute("ALTER TABLE service_accounts ADD COLUMN IF NOT EXISTS last_feed_at timestamptz")
    op.execute("ALTER TABLE identity_devices ADD COLUMN IF NOT EXISTS client_version varchar(100)")


def downgrade() -> None:
    for col in ("last_seen_at", "client_version", "last_feed_sequence", "last_feed_at"):
        op.execute(f"ALTER TABLE service_accounts DROP COLUMN IF EXISTS {col}")
    op.execute("ALTER TABLE identity_devices DROP COLUMN IF EXISTS client_version")
