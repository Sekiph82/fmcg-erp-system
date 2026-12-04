"""M54.S01.T001: connect_partner_events (customer/distributor business events posted to the customer CONNECT room; tenant table).

Revision ID: 20261231_0124
Revises: 20261231_0123
"""
from alembic import op

from app.db import tenancy as T

revision = "20261231_0124"
down_revision = "20261231_0123"
branch_labels = None
depends_on = None

TABLE = "connect_partner_events"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS connect_partner_events (
            key varchar(120) PRIMARY KEY,
            status varchar(20) NOT NULL DEFAULT 'queued',
            room_id varchar(255),
            event_id varchar(255),
            attempts integer NOT NULL DEFAULT 0,
            error varchar(200),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz)""")
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
