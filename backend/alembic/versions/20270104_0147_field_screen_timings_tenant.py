"""Field app screen timings belong to a company (fix for 20270103_0146).

0146 created field_screen_timings without company_id, so the table had no row-level security: a supervisor of one company
read the phone timings of every company. Now a tenant table like the other field tables: company_id (existing rows: the
default company), DEFAULT app_default_company_id(), index, FORCE ROW LEVEL SECURITY with the isolation policy.

Revision ID: 20270104_0147
Revises: 20270103_0146
"""
from alembic import op

from app.db import tenancy as T

revision = "20270104_0147"
down_revision = "20270103_0146"
branch_labels = None
depends_on = None

TABLE = "field_screen_timings"


def upgrade() -> None:
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))


def downgrade() -> None:
    bind = op.get_bind()
    T.remove_tenant_policy(bind, TABLE)
    op.execute(f"DROP INDEX IF EXISTS {T.q(T.short_name('ix_', TABLE, '_company_id'))}")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS company_id")
