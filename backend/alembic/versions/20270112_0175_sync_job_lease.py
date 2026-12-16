"""M60 INT-026/027: durable lease on scheduled syncs (token, expiry, heartbeat, claimed slot); next_run_at advances only on
completion, so a crashed worker's slot is recovered when its lease expires. Run trigger SCHEDULE is renamed SCHEDULED.

Revision ID: 20270112_0175
Revises: 20270112_0174
"""
import sqlalchemy as sa
from alembic import op

revision = "20270112_0175"
down_revision = "20270112_0174"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ds_syncs", sa.Column("lease_token", sa.String(36), nullable=True))
    op.add_column("ds_syncs", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ds_syncs", sa.Column("lease_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ds_syncs", sa.Column("lease_slot", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE ds_runs SET trigger = 'SCHEDULED' WHERE trigger = 'SCHEDULE'")


def downgrade() -> None:
    op.execute("UPDATE ds_runs SET trigger = 'SCHEDULE' WHERE trigger = 'SCHEDULED'")
    for c in ("lease_slot", "lease_heartbeat_at", "lease_expires_at", "lease_token"):
        op.drop_column("ds_syncs", c)
