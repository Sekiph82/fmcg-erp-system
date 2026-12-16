"""M60 (INT-121 / C2): supplier CoA per lot (retest date, results) and the automatic retest sweep columns.

lot_coa_records: the CoA captured at goods receipt per lot (document, retest date, expiry, measured values). retest_requests gets
auto_opened + qc_inspection_id so the sweep that quarantines a lot at its retest date can link the QC task it opens.

Revision ID: 20270116_0210
Revises: 20270105_0148
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270116_0210"
down_revision = "20270105_0148"
branch_labels = None
depends_on = None

TABLE = "lot_coa_records"


def upgrade() -> None:
    uid = postgresql.UUID(as_uuid=True)
    op.create_table(
        TABLE,
        sa.Column("id", uid, primary_key=True),
        sa.Column("lot_id", uid, sa.ForeignKey("lots.id", ondelete="CASCADE"), nullable=False),
        sa.Column("supplier_id", uid, sa.ForeignKey("suppliers.id", ondelete="SET NULL")),
        sa.Column("grn_line_id", uid, sa.ForeignKey("grn_lines.id", ondelete="SET NULL")),
        sa.Column("document_id", uid, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("coa_number", sa.String(100)),
        sa.Column("issued_date", sa.Date()),
        sa.Column("retest_date", sa.Date()),
        sa.Column("expiry_date", sa.Date()),
        sa.Column("results", sa.JSON()),
        sa.Column("notes", sa.Text()),
        sa.Column("captured_by_id", uid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_lot_coa_records_lot_id", TABLE, ["lot_id"])
    T.apply_tenant_table(op.get_bind(), TABLE, T.ensure_default_company(op.get_bind()))
    op.add_column("retest_requests", sa.Column("auto_opened", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("retest_requests", sa.Column("qc_inspection_id", uid, sa.ForeignKey("qc_inspections.id", ondelete="SET NULL")))


def downgrade() -> None:
    op.drop_column("retest_requests", "qc_inspection_id")
    op.drop_column("retest_requests", "auto_opened")
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
