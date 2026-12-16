"""M60 INT-009/030: ds_state remembers a fingerprint of the ERP record as the sync last left it, so an unchanged source row is
skipped only while the ERP record still matches (a changed ERP value is re-applied under the conflict rule).

Revision ID: 20270112_0174
Revises: 20270112_0173
"""
import sqlalchemy as sa
from alembic import op

revision = "20270112_0174"
down_revision = "20270112_0173"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ds_state", sa.Column("target_hash", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("ds_state", "target_hash")
