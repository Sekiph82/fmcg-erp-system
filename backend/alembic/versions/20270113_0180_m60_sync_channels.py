"""M60.G4 data-sync channels (Google Sheets / SFTP): saved connections with an encrypted credential.

Tenant table (company_id, FORCE row level security); a channel name is unique per company.

Revision ID: 20270113_0180
Revises: 20270105_0148
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270113_0180"
down_revision = "20270105_0148"
branch_labels = None
depends_on = None

TABLE = "ds_channels"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("secret", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_test_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_test_ok", sa.Boolean(), nullable=True),
        sa.Column("last_test_detail", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    op.create_index("uq_ds_channels_company_name", TABLE, ["company_id", "name"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    T.forget_tenant_table(bind, TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
