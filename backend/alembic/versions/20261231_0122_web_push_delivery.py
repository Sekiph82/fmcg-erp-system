"""M54.S01.T001: web push delivery status (queued / accepted / shown / clicked / failed / held / gone, one row per device and
message) and per-person push settings (lock-screen preview, quiet hours).

Revision ID: 20261231_0122
Revises: 20261230_0121
"""
from alembic import op

revision = "20261231_0122"
down_revision = "20261230_0121"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS web_push_settings (
            user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            show_preview boolean NOT NULL DEFAULT false,
            quiet_start integer CHECK (quiet_start BETWEEN 0 AND 23),
            quiet_end integer CHECK (quiet_end BETWEEN 0 AND 23),
            time_zone varchar(64) NOT NULL DEFAULT 'Africa/Nairobi')""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS web_push_deliveries (
            id uuid PRIMARY KEY,
            subscription_id uuid REFERENCES web_push_subscriptions(id) ON DELETE SET NULL,
            user_id uuid NOT NULL,
            tag varchar(100) NOT NULL,
            payload text NOT NULL,
            critical boolean NOT NULL DEFAULT false,
            status varchar(20) NOT NULL DEFAULT 'queued',
            attempts integer NOT NULL DEFAULT 0,
            error varchar(200),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz,
            CONSTRAINT uq_web_push_delivery UNIQUE (subscription_id, tag))""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_web_push_deliveries_user_id ON web_push_deliveries (user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_web_push_deliveries_tag ON web_push_deliveries (tag)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS web_push_deliveries")
    op.execute("DROP TABLE IF EXISTS web_push_settings")
