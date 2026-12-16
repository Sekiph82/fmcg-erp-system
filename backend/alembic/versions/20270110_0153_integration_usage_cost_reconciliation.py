"""Integration usage metering, central cost ledger and volume reconciliation (M60 INT-053/054/056). Three tenant tables.

Revision ID: 20270110_0153
Revises: 20270110_0152
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270110_0153"
down_revision = "20270110_0152"
branch_labels = None
depends_on = None

TABLES = ("integration_usage", "integration_cost_ledger", "integration_reconciliation")


def _ts():
    return [sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)]


def upgrade() -> None:
    pk = lambda: sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True)  # noqa: E731
    op.create_table(
        "integration_usage", pk(),
        sa.Column("connector", sa.String(60), nullable=False), sa.Column("day", sa.Date(), nullable=False),
        sa.Column("calls", sa.Integer(), nullable=False, server_default="0"), sa.Column("rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bytes", sa.BigInteger(), nullable=False, server_default="0"), sa.Column("errors", sa.Integer(), nullable=False, server_default="0"),
        *_ts())
    op.create_table(
        "integration_cost_ledger", pk(),
        sa.Column("connector", sa.String(60), nullable=False), sa.Column("source", sa.String(20), nullable=False),
        sa.Column("amount", sa.Numeric(16, 6), nullable=False), sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("reference", sa.String(200)), sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False), *_ts())
    op.create_index("ix_integration_cost_ledger_connector", "integration_cost_ledger", ["connector"])
    op.create_table(
        "integration_reconciliation", pk(),
        sa.Column("connector", sa.String(60), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False), sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent", sa.Integer(), nullable=False), sa.Column("acknowledged", sa.Integer(), nullable=False),
        sa.Column("difference", sa.Integer(), nullable=False), sa.Column("status", sa.String(10), nullable=False),
        sa.Column("detail", sa.Text()), *_ts())
    op.create_index("ix_integration_reconciliation_connector", "integration_reconciliation", ["connector"])
    bind = op.get_bind()
    default_company = T.ensure_default_company(bind)
    for t in TABLES:
        T.apply_tenant_table(bind, t, default_company)
    op.create_index("uq_integration_usage_company_connector_day", "integration_usage", ["company_id", "connector", "day"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    for t in reversed(TABLES):
        T.forget_tenant_table(bind, t)
        op.drop_table(t)
