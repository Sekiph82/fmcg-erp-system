"""CRM inbox: per-company sync position, so an inbox load reads only what changed (Kenya load target).

Before, every inbox load rebuilt the conversation index from all e-mail, WhatsApp, ticket, chat and channel messages under
one lock. Now each company keeps one row: per source table its row count and latest change time at the last sync, the
transaction time of that sync and of the last full rebuild. Tenant table (company_id, FORCE row level security), one row
per company.

Revision ID: 20270105_0148
Revises: 20270104_0147
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270105_0148"
down_revision = "20270104_0147"
branch_labels = None
depends_on = None

TABLE = "crm_inbox_sync_state"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("marks", sa.JSON(), nullable=False),
        sa.Column("synced_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("full_at", sa.DateTime(timezone=True), nullable=False),
    )
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    op.create_index("uq_crm_inbox_sync_state_company", TABLE, ["company_id"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    T.forget_tenant_table(bind, TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
