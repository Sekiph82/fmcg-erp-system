"""M60 INT-008: outbound sync cursor is (updated_at, id). Existing timestamp-only watermarks keep working (id NULL).

Revision ID: 20270112_0172
Revises: 20270112_0171
"""
import sqlalchemy as sa
from alembic import op

revision = "20270112_0172"
down_revision = "20270112_0171"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ds_syncs", sa.Column("watermark_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("ds_syncs", "watermark_id")
