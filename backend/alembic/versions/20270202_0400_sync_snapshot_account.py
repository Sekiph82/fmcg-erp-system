"""Re-score 28: a sync snapshot belongs to the service account that took it.

Only that account reads its pages and confirms it complete; another account of the same company gets 404, as for an unknown
snapshot. Snapshots taken before this revision have no account and stay open to the company's accounts until they expire (60 min).
The table is already a tenant table (20261215_0106); this adds a column only.

Revision ID: 20270202_0400
Revises: 20270201_0390
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20270202_0400"
down_revision = "20270201_0390"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sync_snapshots", sa.Column("service_account_id", postgresql.UUID(as_uuid=True),
                                              sa.ForeignKey("service_accounts.id", ondelete="CASCADE"), nullable=True))
    op.create_index("ix_sync_snapshots_service_account_id", "sync_snapshots", ["service_account_id"])


def downgrade() -> None:
    op.drop_index("ix_sync_snapshots_service_account_id", table_name="sync_snapshots")
    op.drop_column("sync_snapshots", "service_account_id")
