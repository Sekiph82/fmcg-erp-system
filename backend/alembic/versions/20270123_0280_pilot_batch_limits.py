"""M60 G7b: per-company pilot batch maximum (250 kg or 2000 pcs by default). Tenant table.

Revision ID: 20270123_0280
Revises: 20270116_0215
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270123_0280"
down_revision = "20270116_0215"
branch_labels = None
depends_on = None

TABLE = "pilot_batch_limits"


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        return
    uid = postgresql.UUID(as_uuid=True)
    op.create_table(
        TABLE,
        sa.Column("id", uid, primary_key=True),
        sa.Column("max_mass_kg", sa.Numeric(14, 3), nullable=False),
        sa.Column("max_count_pcs", sa.Numeric(14, 0), nullable=False),
        sa.Column("updated_by_id", uid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("max_mass_kg > 0 AND max_count_pcs > 0", name="ck_pilot_batch_limits_positive"),
    )
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    op.create_index("uq_pilot_batch_limits_company", TABLE, ["company_id"], unique=True)


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
