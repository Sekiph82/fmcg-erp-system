"""M54 gate regression: supplier_item_price_revisions.price_id lost its leading index when the tenancy re-keying turned
uq_sip_revision_no into (company_id, price_id, revision_no); a plain index keeps price -> revisions lookups and the
cascade off a full scan (test_m52_fk_indexes_after_tenancy).

Revision ID: 20261231_0127
Revises: 20261231_0126
"""
from alembic import op

revision = "20261231_0127"
down_revision = "20261231_0126"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS ix_supplier_item_price_revisions_price_id ON supplier_item_price_revisions (price_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_supplier_item_price_revisions_price_id")
