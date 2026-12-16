"""Connector config versions with rollback (M60 INT-046). Tenant table.

Revision ID: 20270110_0154
Revises: 20270110_0153
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270110_0154"
down_revision = "20270110_0153"
branch_labels = None
depends_on = None

TABLE = "integration_config_versions"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("connector_code", sa.String(100), nullable=False),
        sa.Column("tenant_key", sa.String(100), nullable=False, server_default="default"),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("config_json", sa.Text()),
        sa.Column("environment", sa.String(20), nullable=False, server_default="sandbox"),
        sa.Column("installed_version", sa.String(40), nullable=False, server_default="1.0.0"),
        sa.Column("reason", sa.String(200)),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_integration_config_versions_connector_code", TABLE, ["connector_code"])
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    op.create_index("uq_integration_config_versions_no", TABLE, ["company_id", "connector_code", "tenant_key", "version_no"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    T.forget_tenant_table(bind, TABLE)
    op.drop_table(TABLE)
