"""M60 INT-005/006/011: a sync run keeps the mapping version it used and its complete input (gzip + sha256) so a replay is
faithful; inputs over the hard cap keep only a truncated flag and the original row count (replay is refused).

Revision ID: 20270112_0173
Revises: 20270112_0172
"""
import sqlalchemy as sa
from alembic import op

revision = "20270112_0173"
down_revision = "20270112_0172"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ds_runs", sa.Column("mapping_snapshot", sa.JSON(), nullable=True))
    op.add_column("ds_runs", sa.Column("input_rows", sa.Integer(), nullable=True))
    op.add_column("ds_runs", sa.Column("input_sha256", sa.String(64), nullable=True))
    op.add_column("ds_runs", sa.Column("input_truncated", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("ds_runs", sa.Column("input_blob", sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    for c in ("input_blob", "input_truncated", "input_sha256", "input_rows", "mapping_snapshot"):
        op.drop_column("ds_runs", c)
