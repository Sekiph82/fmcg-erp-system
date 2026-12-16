"""Sales order line backorder handed to production.

A confirmed order line whose open quantity is not covered by reserved stock (backorder) is added to production: an
open PLANNED production order of the product grows by it, or a new one is made, when recipe materials and work-center
capacity allow. The line records how much of its backorder production has taken on, which production order, and why
the rest could not be planned (material short, capacity short, no approved recipe), so it is never added twice.

Revision ID: 20270102_0145
Revises: 20270101_0144
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20270102_0145"
down_revision = "20270101_0144"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("so_lines", sa.Column("production_planned_qty", sa.Numeric(14, 3), nullable=False, server_default="0"))
    op.add_column("so_lines", sa.Column("production_order_id", postgresql.UUID(as_uuid=True),
                                        sa.ForeignKey("production_orders.id", ondelete="SET NULL"), nullable=True))
    op.add_column("so_lines", sa.Column("production_plan_note", sa.Text(), nullable=True))
    op.create_index("ix_so_lines_production_order_id", "so_lines", ["production_order_id"])


def downgrade() -> None:
    op.drop_index("ix_so_lines_production_order_id", table_name="so_lines")
    op.drop_column("so_lines", "production_plan_note")
    # a database installed from empty (baseline create_all) had this column when 0090 built the company-reference triggers
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("m57_0096", Path(__file__).with_name("20261205_0096_m57_stock_movement_reversal.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.drop_column_under_company_triggers("so_lines", "production_order_id")
    op.drop_column("so_lines", "production_planned_qty")
