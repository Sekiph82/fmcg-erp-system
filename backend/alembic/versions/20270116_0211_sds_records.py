"""M60 (INT-120 / C1): sds_records, versioned safety data sheets for products and raw materials.

Revision ID: 20270116_0211
Revises: 20270116_0210
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270116_0211"
down_revision = "20270116_0210"
branch_labels = None
depends_on = None

TABLE = "sds_records"

def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_col(table: str, col: str) -> bool:
    return col in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _add_check(table: str, name: str, expr: str) -> None:
    op.execute(f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{name}') THEN "
               f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr}); END IF; END $$")


def upgrade() -> None:      # idempotent (the tenancy round trip re-runs upgrade bodies on an upgraded database)
    if _has_table(TABLE):
        return
    uid = postgresql.UUID(as_uuid=True)
    fk = lambda t, d="SET NULL": sa.ForeignKey(t, ondelete=d)   # noqa: E731
    op.create_table(
        TABLE,
        sa.Column("id", uid, primary_key=True),
        sa.Column("product_id", uid, fk("products.id", "CASCADE")),
        sa.Column("material_id", uid, fk("materials.id", "CASCADE")),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("supplier_id", uid, fk("suppliers.id")),
        sa.Column("language", sa.String(10), nullable=False, server_default="en"),
        sa.Column("revision_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("revision_label", sa.String(50)),
        sa.Column("revision_date", sa.Date(), nullable=False),
        sa.Column("review_due_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="current"),
        sa.Column("superseded_at", sa.DateTime(timezone=True)),
        sa.Column("supersedes_id", uid, fk("sds_records.id")),
        sa.Column("document_id", uid, fk("documents.id")),
        sa.Column("artifact_id", uid, fk("ecosystem_artifacts.id")),
        sa.Column("content_sha256", sa.String(64)),
        sa.Column("file_name", sa.String(255)),
        sa.Column("dangerous_goods", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("un_number", sa.String(20)),
        sa.Column("hazard_class", sa.String(30)),
        sa.Column("sds_data", sa.JSON()),
        sa.Column("formula_release_import_id", uid),
        sa.Column("review_notified_at", sa.DateTime(timezone=True)),
        sa.Column("note", sa.Text()),
        sa.Column("created_by_id", uid, fk("users.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("(product_id IS NOT NULL) <> (material_id IS NOT NULL)", name="ck_sds_one_subject"),
        sa.CheckConstraint("document_id IS NOT NULL OR artifact_id IS NOT NULL", name="ck_sds_has_file"),
    )
    op.create_index("ix_sds_records_product_id", TABLE, ["product_id"])
    op.create_index("ix_sds_records_material_id", TABLE, ["material_id"])
    op.create_index("ix_sds_records_status", TABLE, ["status"])
    op.create_index("ix_sds_subject_current", TABLE, ["product_id", "material_id", "source", "language", "status"])
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
