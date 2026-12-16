"""M60 (INT-122 / C3): approved product claims (versioned from FormuLab releases) and claim-use flags.

Revision ID: 20270116_0214
Revises: 20270116_0213
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270116_0214"
down_revision = "20270116_0213"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_col(table: str, col: str) -> bool:
    return col in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:      # idempotent (tenancy round trip)
    if _has_table("product_claims"):
        return
    uid = postgresql.UUID(as_uuid=True)
    ts = lambda n: sa.Column(n, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)  # noqa: E731
    op.create_table(
        "product_claims",
        sa.Column("id", uid, primary_key=True),
        sa.Column("product_id", uid, sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("claim_key", sa.String(300), nullable=False), sa.Column("claim_text", sa.String(300), nullable=False),
        sa.Column("status_detail", sa.String(30), nullable=False, server_default="supported"),
        sa.Column("conditions", sa.JSON()),
        sa.Column("status", sa.String(12), nullable=False, server_default="approved"),
        sa.Column("first_release_id", uid), sa.Column("last_release_id", uid),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
        ts("created_at"), ts("updated_at"),
        sa.UniqueConstraint("product_id", "claim_key", name="uq_product_claims_product_key"),
    )
    op.create_index("ix_product_claims_product_id", "product_claims", ["product_id"])
    op.create_table(
        "claim_use_flags",
        sa.Column("id", uid, primary_key=True),
        sa.Column("product_id", uid, sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("claim_key", sa.String(300), nullable=False), sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("surface", sa.String(40), nullable=False),
        sa.Column("reference_type", sa.String(60)), sa.Column("reference_id", sa.String(100)), sa.Column("detail", sa.Text()),
        sa.Column("status", sa.String(10), nullable=False, server_default="open"),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_by_id", uid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        ts("created_at"), ts("updated_at"),
    )
    op.create_index("ix_claim_use_flags_product_id", "claim_use_flags", ["product_id"])
    bind = op.get_bind()
    company = T.ensure_default_company(bind)
    for t in ("product_claims", "claim_use_flags"):
        T.apply_tenant_table(bind, t, company)
    # claims already imported with earlier releases become the product's approved claims (latest release per product wins)
    op.execute("""
        INSERT INTO product_claims (id, product_id, claim_key, claim_text, status_detail, status, first_release_id, last_release_id, company_id)
        SELECT gen_random_uuid(), x.product_id, lower(btrim(x.claim)), left(btrim(x.claim), 300), 'supported', 'approved', x.release_id, x.release_id, x.company_id
        FROM (SELECT DISTINCT ON (f.product_id) f.product_id, f.release_id, f.company_id, f.approved_claims
              FROM formula_release_imports f WHERE f.approved_claims IS NOT NULL ORDER BY f.product_id, f.released_at DESC) l,
             LATERAL (SELECT l.product_id, l.release_id, l.company_id, jsonb_array_elements_text(l.approved_claims::jsonb) AS claim) x
        WHERE btrim(x.claim) <> '' ON CONFLICT DO NOTHING""")


def downgrade() -> None:
    for t in ("claim_use_flags", "product_claims"):
        T.forget_tenant_table(op.get_bind(), t)
        op.execute(f"DROP TABLE IF EXISTS {t}")
