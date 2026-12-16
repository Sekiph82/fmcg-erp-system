"""M60.G4 accountant package: scheduled export jobs (what, when, where it is delivered).

Tenant table (company_id, FORCE row level security).

Revision ID: 20270113_0181
Revises: 20270113_0180
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270113_0181"
down_revision = "20270113_0180"
branch_labels = None
depends_on = None

TABLE = "accountant_export_jobs"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("file_format", sa.String(10), nullable=False, server_default="xlsx"),
        sa.Column("datasets", sa.JSON(), nullable=False),
        sa.Column("period", sa.String(20), nullable=False, server_default="previous_month"),
        sa.Column("frequency", sa.String(10), nullable=False, server_default="monthly"),
        sa.Column("delivery", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(12), nullable=True),
        sa.Column("last_detail", sa.Text(), nullable=True),
        sa.Column("last_period", sa.String(30), nullable=True),
        sa.Column("last_files", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    op.create_index("uq_accountant_export_jobs_company_name", TABLE, ["company_id", "name"], unique=True)
    op.create_index("ix_accountant_export_jobs_due", TABLE, ["next_run_at"])


def downgrade() -> None:
    bind = op.get_bind()
    T.forget_tenant_table(bind, TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
