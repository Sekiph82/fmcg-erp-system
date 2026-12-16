"""M60 INT-004/012: sync run statuses SUCCESS / PARTIAL_SUCCESS / FAILED / RETRY_PENDING / QUARANTINED / CANCELLED / ROLLED_BACK.

ds_runs.status widens to 20 characters; the old DONE becomes SUCCESS, or PARTIAL_SUCCESS when the run counted row errors.
New ds_runs.warnings (e.g. "deactivation skipped: N validation errors").

Revision ID: 20270112_0170
Revises: 20270119_0240
"""
import sqlalchemy as sa
from alembic import op

revision = "20270112_0170"
down_revision = "20270119_0240"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("ds_runs", "status", type_=sa.String(20), existing_type=sa.String(12), existing_nullable=False)
    op.add_column("ds_runs", sa.Column("warnings", sa.JSON(), nullable=False, server_default="[]"))
    op.execute("UPDATE ds_runs SET status = CASE WHEN COALESCE((counts->>'error')::int, 0) > 0 THEN 'PARTIAL_SUCCESS' "
               "ELSE 'SUCCESS' END WHERE status = 'DONE'")


def downgrade() -> None:
    op.execute("UPDATE ds_runs SET status = 'DONE' WHERE status IN ('SUCCESS', 'PARTIAL_SUCCESS')")
    op.drop_column("ds_runs", "warnings")
