"""M56.S03.T001: real receipt / supplier-invoice OCR fields on receipt_ocr_records (already a tenant table with FORCE RLS).

Revision ID: 20261231_0134
Revises: 20261231_0133
"""
from alembic import op

revision = "20261231_0134"
down_revision = "20261231_0133"
branch_labels = None
depends_on = None

COLS = (("doc_kind", "varchar(20)"), ("engine", "varchar(60)"), ("fields", "jsonb"), ("line_items", "jsonb"), ("checks", "jsonb"),
        ("rejected", "jsonb"), ("ocr_lines", "jsonb"), ("review_status", "varchar(12)"), ("reviewed_fields", "jsonb"),
        ("reviewed_by", "varchar(200)"), ("reviewed_at", "timestamptz"))


def upgrade() -> None:
    op.execute("ALTER TABLE receipt_ocr_records " + ", ".join(f"ADD COLUMN IF NOT EXISTS {c} {t}" for c, t in COLS))
    op.execute("ALTER TABLE receipt_ocr_records DROP CONSTRAINT IF EXISTS ck_receipt_ocr_review_status")   # re-runnable (M52 stamp+upgrade)
    op.execute("ALTER TABLE receipt_ocr_records ADD CONSTRAINT ck_receipt_ocr_review_status "
               "CHECK (review_status IS NULL OR review_status IN ('DRAFT', 'REVIEWED'))")


def downgrade() -> None:
    op.execute("ALTER TABLE receipt_ocr_records DROP CONSTRAINT IF EXISTS ck_receipt_ocr_review_status")
    op.execute("ALTER TABLE receipt_ocr_records " + ", ".join(f"DROP COLUMN IF EXISTS {c}" for c, _ in COLS))
