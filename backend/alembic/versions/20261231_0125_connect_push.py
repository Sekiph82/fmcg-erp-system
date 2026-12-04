"""M54.S01.T001: connect_push_subscriptions (POVU CONNECT app browser push behind the ERP Matrix push gateway; per-person device,
global like web_push_subscriptions).

Revision ID: 20261231_0125
Revises: 20261231_0124
"""
from alembic import op

revision = "20261231_0125"
down_revision = "20261231_0124"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS connect_push_subscriptions (
            id uuid PRIMARY KEY,
            matrix_user_id varchar(255) NOT NULL,
            endpoint varchar(1000) NOT NULL UNIQUE,
            p256dh varchar(200) NOT NULL,
            auth varchar(100) NOT NULL,
            token_hash varchar(64) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            last_sent_at timestamptz,
            last_status varchar(40))""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_connect_push_subscriptions_matrix_user_id ON connect_push_subscriptions (matrix_user_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS connect_push_subscriptions")
