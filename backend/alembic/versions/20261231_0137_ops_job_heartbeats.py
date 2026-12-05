"""M56.S05.T001: ops_job_heartbeats, last success / failure per background job for the monitoring sidecar (global table).

Revision ID: 20261231_0137
Revises: 20261231_0136
"""
from alembic import op

revision = "20261231_0137"
down_revision = "20261231_0136"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS ops_job_heartbeats (
            job varchar(80) PRIMARY KEY,
            last_success_at timestamptz,
            last_failure_at timestamptz)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ops_job_heartbeats")
