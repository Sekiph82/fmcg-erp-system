"""M60 INT-151: RETRY_PENDING sync runs (target or source down): retries counter, next retry time, and the end cursor of an
outbound payload so a resumed run can move the watermark when it finally completes.

Revision ID: 20270112_0176
Revises: 20270112_0175
"""
import sqlalchemy as sa
from alembic import op

revision = "20270112_0176"
down_revision = "20270112_0175"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ds_runs", sa.Column("retries", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("ds_runs", sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ds_runs", sa.Column("end_cursor", sa.JSON(), nullable=True))
    op.create_index("ix_ds_runs_retry_pending", "ds_runs", ["next_retry_at"], postgresql_where=sa.text("status = 'RETRY_PENDING'"))


def downgrade() -> None:
    op.drop_index("ix_ds_runs_retry_pending", table_name="ds_runs")
    for c in ("end_cursor", "next_retry_at", "retries"):
        op.drop_column("ds_runs", c)
