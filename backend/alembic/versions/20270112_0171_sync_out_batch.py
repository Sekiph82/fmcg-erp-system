"""M60 INT-007/028/029: outbound sync batch id and per-chunk delivery record on ds_runs.

Revision ID: 20270112_0171
Revises: 20270112_0170
"""
import sqlalchemy as sa
from alembic import op

revision = "20270112_0171"
down_revision = "20270112_0170"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ds_runs", sa.Column("batch_id", sa.String(64), nullable=True))
    op.add_column("ds_runs", sa.Column("chunks", sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    op.drop_column("ds_runs", "chunks")
    op.drop_column("ds_runs", "batch_id")
