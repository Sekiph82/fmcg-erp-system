"""Per-company, per-connector circuit breaker state for integrations (M60 INT-052/055). Tenant table.

Revision ID: 20270110_0152
Revises: 20270110_0151
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270110_0152"
down_revision = "20270110_0151"
branch_labels = None
depends_on = None

TABLE = "integration_circuit_state"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("connector", sa.String(60), nullable=False),
        sa.Column("state", sa.String(10), nullable=False, server_default="CLOSED"),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("trip_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("opened_at", sa.DateTime(timezone=True)),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text()),
        sa.Column("last_success_at", sa.DateTime(timezone=True)),
        sa.Column("sla_alerted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    op.create_index("uq_integration_circuit_company_connector", TABLE, ["company_id", "connector"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    T.forget_tenant_table(bind, TABLE)
    op.drop_table(TABLE)
