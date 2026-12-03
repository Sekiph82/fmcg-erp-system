"""M53.S01.T003: when an ERP user is deactivated, their POVU CONNECT (Matrix) account is deactivated too; this records when the
CONNECT side was done for each identity link so the reconciler does each account once."""
from alembic import op

revision = "20261223_0114"
down_revision = "20261222_0113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE identity_links ADD COLUMN IF NOT EXISTS connect_deprovisioned_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE identity_links DROP COLUMN IF EXISTS connect_deprovisioned_at")
