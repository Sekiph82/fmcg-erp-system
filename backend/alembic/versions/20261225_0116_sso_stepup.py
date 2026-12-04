"""M53.S01.T003: ERP web step-up through the company IdP (forced re-authentication with a second factor for one action)."""
from alembic import op

revision = "20261225_0116"
down_revision = "20261224_0115"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE auth_sso_states ADD COLUMN IF NOT EXISTS stepup_user_id uuid")
    op.execute("ALTER TABLE auth_sso_states ADD COLUMN IF NOT EXISTS stepup_action varchar(80)")


def downgrade() -> None:
    op.execute("ALTER TABLE auth_sso_states DROP COLUMN IF EXISTS stepup_action")
    op.execute("ALTER TABLE auth_sso_states DROP COLUMN IF EXISTS stepup_user_id")
