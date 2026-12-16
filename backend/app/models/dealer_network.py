"""M60.G10 dealer network in POVU CONNECT (owner decision 2026-12-16, INT-138): both business models together.

(a) Distributor: the dealer buys wholesale from the company (its tier price list, the credit limit and terms of its customer
    record), holds its own stock and sells to its own customers.
(b) Sub-dealer network: a retailer is assigned to exactly one dealer by territory (soft exclusivity, the sales manager can
    reassign). The retailer orders in CONNECT; the order goes to the dealer, who accepts, rejects or delivers it from the
    dealer's own stock. A retailer without a dealer orders from the company as before.

The dealer's stock and the dealer's sales are NOT the company's inventory or ledger, so they live in their own tables
(otherwise company valuation, availability and the general ledger would count goods the company no longer owns).
All tables are tenant tables (company_id and row-level security come from the migration).
"""
import uuid
from sqlalchemy import (Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.base import Base, TimestampMixin

ORDER_STATUSES = ("PENDING", "ACCEPTED", "REJECTED", "DELIVERED", "CANCELLED")


class DealerTier(Base, TimestampMixin):
    """Gold / Silver / Standard: the sales manager's wholesale price list for dealers of this tier (an ordinary price list)."""
    __tablename__ = "dealer_tiers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(30), nullable=False)
    name = Column(String(100), nullable=False)
    price_list_id = Column(UUID(as_uuid=True), ForeignKey("pl_headers.id", ondelete="SET NULL"), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    notes = Column(Text, nullable=True)


class DealerRetailerAssignment(Base, TimestampMixin):
    """A retailer (customer) served by one dealer. At most one active row per retailer; reassigning ends the old row (history kept)."""
    __tablename__ = "dealer_retailer_assignments"
    __table_args__ = (Index("uq_dealer_assignment_active_retailer", "customer_id", unique=True, postgresql_where=text("is_active")),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    customer_id = Column(UUID(as_uuid=True), ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True)
    distributor_id = Column(UUID(as_uuid=True), ForeignKey("distributors.id", ondelete="RESTRICT"), nullable=False, index=True)
    territory = Column(String(200), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    assigned_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    assigned_at = Column(DateTime(timezone=True), nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    reason = Column(String(300), nullable=True)

    customer = relationship("Customer")
    distributor = relationship("Distributor")


class DealerPriceGuide(Base, TimestampMixin):
    """Company-wide recommended retail price (RRP) and optional price floor per product. A dealer may not price below the floor."""
    __tablename__ = "dealer_price_guides"
    __table_args__ = (CheckConstraint("rrp IS NULL OR price_floor IS NULL OR price_floor <= rrp", name="ck_dealer_guide_floor_le_rrp"),
                      CheckConstraint("(rrp IS NULL OR rrp >= 0) AND (price_floor IS NULL OR price_floor >= 0)", name="ck_dealer_guide_nonneg"))

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False, unique=True)
    rrp = Column(Numeric(14, 4), nullable=True)
    price_floor = Column(Numeric(14, 4), nullable=True)


class DealerRetailPrice(Base, TimestampMixin):
    """The dealer's own price for its retailers (a product without a row cannot be ordered from this dealer)."""
    __tablename__ = "dealer_retail_prices"
    __table_args__ = (UniqueConstraint("distributor_id", "product_id", name="uq_dealer_retail_price"),
                      CheckConstraint("price > 0", name="ck_dealer_retail_price_pos"))

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    distributor_id = Column(UUID(as_uuid=True), ForeignKey("distributors.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    price = Column(Numeric(14, 4), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)

    product = relationship("Product")


class DealerStock(Base, TimestampMixin):
    """Dealer secondary stock: on hand and reserved for accepted, not yet delivered retailer orders."""
    __tablename__ = "dealer_stock"
    __table_args__ = (UniqueConstraint("distributor_id", "product_id", name="uq_dealer_stock"),
                      CheckConstraint("quantity_on_hand >= 0 AND quantity_reserved >= 0 AND quantity_reserved <= quantity_on_hand",
                                      name="ck_dealer_stock_bounds"))

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    distributor_id = Column(UUID(as_uuid=True), ForeignKey("distributors.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    quantity_on_hand = Column(Numeric(14, 3), nullable=False, default=0)
    quantity_reserved = Column(Numeric(14, 3), nullable=False, default=0)

    product = relationship("Product")


class DealerStockMovement(Base, TimestampMixin):
    """Ledger of the dealer's stock. quantity is signed. ref_key (when set) makes a movement happen once (e.g. one receipt per company order line)."""
    __tablename__ = "dealer_stock_movements"
    __table_args__ = (UniqueConstraint("distributor_id", "ref_key", name="uq_dealer_stock_movement_ref"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    distributor_id = Column(UUID(as_uuid=True), ForeignKey("distributors.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    movement_type = Column(String(20), nullable=False)   # RECEIPT (from the company), ADJUSTMENT, SALE (delivered to a retailer)
    quantity = Column(Numeric(14, 3), nullable=False)
    reference = Column(String(100), nullable=True)
    ref_key = Column(String(150), nullable=True)
    dealer_order_id = Column(UUID(as_uuid=True), ForeignKey("dealer_orders.id", ondelete="SET NULL"), nullable=True)
    notes = Column(String(300), nullable=True)
    created_by = Column(String(200), nullable=True)


class DealerOrder(Base, TimestampMixin):
    """A retailer's order that CONNECT routed to its dealer. The dealer's sale, not a company sales order."""
    __tablename__ = "dealer_orders"
    __table_args__ = (UniqueConstraint("customer_id", "client_ref", name="uq_dealer_order_client_ref"),
                      CheckConstraint("status IN ('PENDING','ACCEPTED','REJECTED','DELIVERED','CANCELLED')", name="ck_dealer_order_status"))

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_no = Column(String(50), nullable=False, index=True)
    distributor_id = Column(UUID(as_uuid=True), ForeignKey("distributors.id", ondelete="RESTRICT"), nullable=False, index=True)
    customer_id = Column(UUID(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True)
    client_ref = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False, default="PENDING", index=True)
    order_date = Column(Date, nullable=False)
    requested_delivery_date = Column(Date, nullable=False)
    currency = Column(String(10), nullable=False, default="KES")
    payment_method = Column(String(20), nullable=False, default="mpesa")   # dealers are paid through M-Pesa (owner decision 2026-12-16)
    pay_code = Column(String(12), nullable=True)                           # short account number the payer types / the STK reference
    paid_amount = Column(Numeric(16, 2), nullable=False, default=0)
    payment_status = Column(String(10), nullable=False, default="UNPAID")  # UNPAID | PARTIAL | PAID | OVERPAID
    total = Column(Numeric(16, 2), nullable=False, default=0)
    notes = Column(Text, nullable=True)
    decision_reason = Column(String(300), nullable=True)
    placed_by_name = Column(String(200), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)

    distributor = relationship("Distributor")
    customer = relationship("Customer")
    lines = relationship("DealerOrderLine", back_populates="order", cascade="all, delete-orphan", order_by="DealerOrderLine.line_no")


class DealerOrderLine(Base, TimestampMixin):
    __tablename__ = "dealer_order_lines"
    __table_args__ = (CheckConstraint("quantity > 0", name="ck_dealer_order_line_qty"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id = Column(UUID(as_uuid=True), ForeignKey("dealer_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    line_no = Column(Integer, nullable=False)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    quantity = Column(Numeric(14, 3), nullable=False)
    unit_price = Column(Numeric(14, 4), nullable=False)
    reserved_quantity = Column(Numeric(14, 3), nullable=False, default=0)
    delivered_quantity = Column(Numeric(14, 3), nullable=False, default=0)

    order = relationship("DealerOrder", back_populates="lines")
    product = relationship("Product")
