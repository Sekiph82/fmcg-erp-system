"""KEBS permit tracking: permit type on regulatory certificates, a table of products that need a KEBS permit (tenant table).

Revision ID: 20270118_0231
Revises: 20270118_0230
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270118_0231"
down_revision = "20270118_0230"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("regulatory_certificates", sa.Column("permit_type", sa.String(30), nullable=True))
    op.create_table(
        "kebs_permit_requirements",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", sa.DateTime()),
    )
    bind = op.get_bind()
    T.apply_tenant_table(bind, "kebs_permit_requirements", T.ensure_default_company(bind))


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), "kebs_permit_requirements")
    op.execute("DROP TABLE IF EXISTS kebs_permit_requirements")
    op.drop_column("regulatory_certificates", "permit_type")
