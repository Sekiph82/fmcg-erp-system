"""Dealer network in POVU CONNECT (M60.G10, INT-138): tiers, retailer assignment, dealer prices, stock and orders.

Distributors get a tier and the customer record they buy from the company under. New tenant tables: dealer_tiers,
dealer_retailer_assignments (one active row per retailer), dealer_price_guides (RRP and optional floor), dealer_retail_prices,
dealer_stock (+ movements), dealer_orders (+ lines). Row-level security through apply_tenant_table.

Revision ID: 20270119_0240
Revises: 20270118_0231
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270119_0240"
down_revision = "20270118_0231"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
TABLES = ("dealer_tiers", "dealer_retailer_assignments", "dealer_price_guides", "dealer_retail_prices", "dealer_stock",
          "dealer_stock_movements", "dealer_orders", "dealer_order_lines")


def _base(*cols):
    return [sa.Column("id", UUID, primary_key=True), *cols,
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)]


def _fk(name, target, ondelete, nullable=False):
    return sa.Column(name, UUID, sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def upgrade() -> None:
    op.create_table("dealer_tiers", *_base(
        sa.Column("code", sa.String(30), nullable=False), sa.Column("name", sa.String(100), nullable=False),
        _fk("price_list_id", "pl_headers.id", "SET NULL", True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()), sa.Column("notes", sa.Text)))
    op.add_column("distributors", sa.Column("tier_id", UUID, sa.ForeignKey("dealer_tiers.id", ondelete="SET NULL")))
    op.add_column("distributors", sa.Column("customer_id", UUID))
    op.create_foreign_key("fk_distributors_customer_id", "distributors", "customers", ["customer_id"], ["id"], ondelete="SET NULL")

    op.create_table("dealer_retailer_assignments", *_base(
        _fk("customer_id", "customers.id", "CASCADE"), _fk("distributor_id", "distributors.id", "RESTRICT"),
        sa.Column("territory", sa.String(200)), sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        _fk("assigned_by_id", "users.id", "SET NULL", True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False), sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("reason", sa.String(300))))
    op.create_index("ix_dealer_retailer_assignments_customer_id", "dealer_retailer_assignments", ["customer_id"])
    op.create_index("ix_dealer_retailer_assignments_distributor_id", "dealer_retailer_assignments", ["distributor_id"])
    op.create_index("uq_dealer_assignment_active_retailer", "dealer_retailer_assignments", ["customer_id"], unique=True,
                    postgresql_where=sa.text("is_active"))

    op.create_table("dealer_price_guides", *_base(
        _fk("product_id", "products.id", "CASCADE"), sa.Column("rrp", sa.Numeric(14, 4)), sa.Column("price_floor", sa.Numeric(14, 4)),
        sa.UniqueConstraint("product_id", name="uq_dealer_price_guides_product"),
        sa.CheckConstraint("rrp IS NULL OR price_floor IS NULL OR price_floor <= rrp", name="ck_dealer_guide_floor_le_rrp"),
        sa.CheckConstraint("(rrp IS NULL OR rrp >= 0) AND (price_floor IS NULL OR price_floor >= 0)", name="ck_dealer_guide_nonneg")))

    op.create_table("dealer_retail_prices", *_base(
        _fk("distributor_id", "distributors.id", "CASCADE"), _fk("product_id", "products.id", "CASCADE"),
        sa.Column("price", sa.Numeric(14, 4), nullable=False), sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("distributor_id", "product_id", name="uq_dealer_retail_price"),
        sa.CheckConstraint("price > 0", name="ck_dealer_retail_price_pos")))
    op.create_index("ix_dealer_retail_prices_distributor_id", "dealer_retail_prices", ["distributor_id"])

    op.create_table("dealer_stock", *_base(
        _fk("distributor_id", "distributors.id", "CASCADE"), _fk("product_id", "products.id", "CASCADE"),
        sa.Column("quantity_on_hand", sa.Numeric(14, 3), nullable=False, server_default="0"),
        sa.Column("quantity_reserved", sa.Numeric(14, 3), nullable=False, server_default="0"),
        sa.UniqueConstraint("distributor_id", "product_id", name="uq_dealer_stock"),
        sa.CheckConstraint("quantity_on_hand >= 0 AND quantity_reserved >= 0 AND quantity_reserved <= quantity_on_hand",
                           name="ck_dealer_stock_bounds")))
    op.create_index("ix_dealer_stock_distributor_id", "dealer_stock", ["distributor_id"])

    op.create_table("dealer_orders", *_base(
        sa.Column("order_no", sa.String(50), nullable=False), _fk("distributor_id", "distributors.id", "RESTRICT"),
        _fk("customer_id", "customers.id", "RESTRICT"), sa.Column("client_ref", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("order_date", sa.Date, nullable=False), sa.Column("requested_delivery_date", sa.Date, nullable=False),
        sa.Column("currency", sa.String(10), nullable=False, server_default="KES"),
        sa.Column("payment_method", sa.String(20), nullable=False, server_default="cash"),
        sa.Column("total", sa.Numeric(16, 2), nullable=False, server_default="0"), sa.Column("notes", sa.Text),
        sa.Column("decision_reason", sa.String(300)), sa.Column("placed_by_name", sa.String(200)),
        sa.Column("decided_at", sa.DateTime(timezone=True)), sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("customer_id", "client_ref", name="uq_dealer_order_client_ref"),
        sa.CheckConstraint("status IN ('PENDING','ACCEPTED','REJECTED','DELIVERED','CANCELLED')", name="ck_dealer_order_status")))
    for c in ("order_no", "distributor_id", "customer_id", "status"):
        op.create_index(f"ix_dealer_orders_{c}", "dealer_orders", [c])

    op.create_table("dealer_order_lines", *_base(
        _fk("order_id", "dealer_orders.id", "CASCADE"), sa.Column("line_no", sa.Integer, nullable=False),
        _fk("product_id", "products.id", "RESTRICT"), sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("reserved_quantity", sa.Numeric(14, 3), nullable=False, server_default="0"),
        sa.Column("delivered_quantity", sa.Numeric(14, 3), nullable=False, server_default="0"),
        sa.CheckConstraint("quantity > 0", name="ck_dealer_order_line_qty")))
    op.create_index("ix_dealer_order_lines_order_id", "dealer_order_lines", ["order_id"])

    op.create_table("dealer_stock_movements", *_base(
        _fk("distributor_id", "distributors.id", "CASCADE"), _fk("product_id", "products.id", "CASCADE"),
        sa.Column("movement_type", sa.String(20), nullable=False), sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("reference", sa.String(100)), sa.Column("ref_key", sa.String(150)),
        _fk("dealer_order_id", "dealer_orders.id", "SET NULL", True),
        sa.Column("notes", sa.String(300)), sa.Column("created_by", sa.String(200)),
        sa.UniqueConstraint("distributor_id", "ref_key", name="uq_dealer_stock_movement_ref")))
    op.create_index("ix_dealer_stock_movements_distributor_id", "dealer_stock_movements", ["distributor_id"])

    bind = op.get_bind()
    default_company = T.ensure_default_company(bind)
    for table in TABLES:
        T.apply_tenant_table(bind, table, default_company)
    # a tier code and an order number are unique inside a company
    op.create_index("uq_dealer_tiers_company_code", "dealer_tiers", ["company_id", "code"], unique=True)
    op.create_index("uq_dealer_orders_company_no", "dealer_orders", ["company_id", "order_no"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    for table in reversed(TABLES):
        T.forget_tenant_table(bind, table)
    for table in ("dealer_stock_movements", "dealer_order_lines", "dealer_orders", "dealer_stock", "dealer_retail_prices",
                  "dealer_price_guides", "dealer_retailer_assignments"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.drop_constraint("fk_distributors_customer_id", "distributors", type_="foreignkey")
    op.drop_column("distributors", "customer_id")
    op.drop_column("distributors", "tier_id")
    op.execute("DROP TABLE IF EXISTS dealer_tiers")
