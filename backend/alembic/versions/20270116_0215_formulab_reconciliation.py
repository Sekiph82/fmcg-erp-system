"""M60 (INT-118 / C5): FormuLab reconciliation findings and the release composition fingerprint.

formula_release_imports.composition_sha256: fingerprint of the recipe lines at import (what FormuLab released); reconciliation
compares it with the recipe later (FormuLab wins formula content). formulab_reconciliation_findings: one row per open condition
(report + alarm, no auto-fix).

Revision ID: 20270116_0215
Revises: 20270116_0214
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270116_0215"
down_revision = "20270116_0214"
branch_labels = None
depends_on = None

TABLE = "formulab_reconciliation_findings"

def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_col(table: str, col: str) -> bool:
    return col in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:      # idempotent (tenancy round trip)
    if not _has_col("formula_release_imports", "composition_sha256"):
        op.add_column("formula_release_imports", sa.Column("composition_sha256", sa.String(64)))
    op.execute("""
        UPDATE formula_release_imports f SET composition_sha256 = encode(sha256(convert_to((
          SELECT COALESCE(string_agg(i.material_id::text || ':' || i.quantity::numeric(14,4)::text, E'\\n' ORDER BY (i.material_id::text || ':' || i.quantity::numeric(14,4)::text) COLLATE "C"), '')
          FROM recipe_items i WHERE i.recipe_id = f.recipe_id), 'UTF8')), 'hex')""")
    if _has_table(TABLE):
        return
    uid = postgresql.UUID(as_uuid=True)
    op.create_table(
        TABLE,
        sa.Column("id", uid, primary_key=True),
        sa.Column("ref", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("record_type", sa.String(40), nullable=False),
        sa.Column("record_id", sa.String(60), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(14), nullable=False, server_default="open"),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("alarmed_at", sa.DateTime(timezone=True)),
        sa.Column("cleared_at", sa.DateTime(timezone=True)),
        sa.Column("acknowledged_by_id", uid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    op.create_index("uq_formulab_recon_ref", TABLE, ["company_id", "ref"], unique=True)
    op.create_index("ix_formulab_recon_status", TABLE, ["status"])


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
    op.execute("ALTER TABLE formula_release_imports DROP COLUMN IF EXISTS composition_sha256")
