import uuid
import enum
from sqlalchemy import (
    Column, String, Text, Numeric, Integer, Boolean,
    ForeignKey, Enum, DateTime,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.db.base import Base, TimestampMixin


class POSSessionStatus(str, enum.Enum):
    OPEN   = "OPEN"
    CLOSED = "CLOSED"


class POSPaymentMethod(str, enum.Enum):
    CASH   = "CASH"
    MPESA  = "MPESA"
    CARD   = "CARD"
    SPLIT  = "SPLIT"


class POSSaleStatus(str, enum.Enum):
    COMPLETED = "COMPLETED"
    VOIDED    = "VOIDED"
    HELD      = "HELD"       # M56.S02.T001 suspended cart, resumable at the same register until held_until
    RELEASED  = "RELEASED"   # an expired hold, let go by the hold-expiry job


class POSSession(Base, TimestampMixin):
    """A cashier's shift session at a register."""
    __tablename__ = "pos_sessions"

    id             = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_no     = Column(String(50), unique=True, nullable=False, index=True)
    cashier_id     = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    register_id    = Column(String(50), nullable=False, default="REGISTER-1")
    warehouse_id   = Column(UUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=True)   # stock leaves / returns here
    status         = Column(Enum(POSSessionStatus), nullable=False, default=POSSessionStatus.OPEN, index=True)
    opened_at      = Column(DateTime(timezone=True), nullable=False)
    closed_at      = Column(DateTime(timezone=True), nullable=True)
    opening_float  = Column(Numeric(12, 2), nullable=False, default=0)  # cash in drawer at open
    closing_cash   = Column(Numeric(12, 2), nullable=True)              # actual cash counted at close
    expected_cash  = Column(Numeric(12, 2), nullable=True)              # opening_float + cash sales
    cash_difference = Column(Numeric(12, 2), nullable=True)             # closing_cash - expected_cash
    total_sales    = Column(Numeric(14, 2), nullable=False, default=0)
    total_transactions = Column(Integer, nullable=False, default=0)
    notes          = Column(Text, nullable=True)

    cashier = relationship("User", foreign_keys=[cashier_id])
    sales   = relationship("POSSale", back_populates="session")


class POSSale(Base, TimestampMixin):
    """Single POS sale transaction."""
    __tablename__ = "pos_sales"

    id             = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sale_no        = Column(String(50), unique=True, nullable=False, index=True)
    session_id     = Column(UUID(as_uuid=True), ForeignKey("pos_sessions.id", ondelete="RESTRICT"), nullable=False, index=True)
    cashier_id     = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    customer_id    = Column(UUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL"), nullable=True)
    payment_method = Column(Enum(POSPaymentMethod), nullable=False, default=POSPaymentMethod.CASH)
    status         = Column(Enum(POSSaleStatus), nullable=False, default=POSSaleStatus.COMPLETED, index=True)

    subtotal       = Column(Numeric(14, 2), nullable=False, default=0)
    discount_total = Column(Numeric(14, 2), nullable=False, default=0)
    tax_total      = Column(Numeric(14, 2), nullable=False, default=0)
    sale_total     = Column(Numeric(14, 2), nullable=False, default=0)
    amount_paid    = Column(Numeric(14, 2), nullable=True)
    change_given   = Column(Numeric(14, 2), nullable=True)

    mpesa_ref      = Column(String(100), nullable=True)
    notes          = Column(Text, nullable=True)
    # M56.S02.T001 returns and holds
    sale_type        = Column(String(10), nullable=False, default="SALE")   # SALE | RETURN
    original_sale_id = Column(UUID(as_uuid=True), ForeignKey("pos_sales.id", ondelete="RESTRICT"), nullable=True, index=True)
    register_id      = Column(String(50), nullable=True)
    held_until       = Column(DateTime(timezone=True), nullable=True)
    # M56.S02.T002 KRA eTIMS retail receipt (etims_connector; simulation until the provider is activated)
    etims_status     = Column(String(20), nullable=True)
    etims_receipt_no = Column(String(100), nullable=True)
    etims_qr         = Column(String(500), nullable=True)

    session  = relationship("POSSession", back_populates="sales")
    cashier  = relationship("User", foreign_keys=[cashier_id])
    customer = relationship("Customer", foreign_keys=[customer_id])
    lines    = relationship("POSSaleLine", back_populates="sale", cascade="all, delete-orphan",
                            order_by="POSSaleLine.line_no")
    payments = relationship("POSPayment", back_populates="sale", cascade="all, delete-orphan")


class POSSaleLine(Base, TimestampMixin):
    """Line item in a POS sale."""
    __tablename__ = "pos_sale_lines"

    id          = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sale_id     = Column(UUID(as_uuid=True), ForeignKey("pos_sales.id", ondelete="CASCADE"), nullable=False, index=True)
    line_no     = Column(Integer, nullable=False)
    product_id  = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    qty         = Column(Numeric(14, 3), nullable=False)
    unit_price  = Column(Numeric(14, 4), nullable=False)
    discount_pct = Column(Numeric(6, 4), nullable=False, default=0)
    discount_amount = Column(Numeric(14, 2), nullable=False, default=0)   # fixed discount for the whole line, before tax
    returned_qty = Column(Numeric(14, 3), nullable=False, default=0)      # how much of this line came back (SALE lines)
    original_line_id = Column(UUID(as_uuid=True), ForeignKey("pos_sale_lines.id", ondelete="RESTRICT"), nullable=True)   # RETURN lines
    tax_rate    = Column(Numeric(6, 4), nullable=False, default=16)  # 16% VAT
    line_total  = Column(Numeric(14, 4), nullable=False)

    sale    = relationship("POSSale", back_populates="lines")
    product = relationship("Product", foreign_keys=[product_id])


class POSPayment(Base, TimestampMixin):
    """M56.S02.T001 one tender of a sale: SPLIT is several rows. Change is paid on cash only."""
    __tablename__ = "pos_payments"

    id          = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sale_id     = Column(UUID(as_uuid=True), ForeignKey("pos_sales.id", ondelete="CASCADE"), nullable=False, index=True)
    method      = Column(String(10), nullable=False)   # CASH | MPESA | CARD
    amount      = Column(Numeric(14, 2), nullable=False)
    reference   = Column(String(100), nullable=True)   # card slip / M-Pesa receipt
    mpesa_transaction_id = Column(UUID(as_uuid=True), ForeignKey("integration_mpesa_transactions.id", ondelete="RESTRICT"),
                                  nullable=True, unique=True)

    sale = relationship("POSSale", back_populates="payments")


class POSCashMovement(Base, TimestampMixin):
    """M56.S02.T002 cash taken out of the drawer during a shift: a DROP to the safe or a PAYOUT (petty expense)."""
    __tablename__ = "pos_cash_movements"

    id         = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(UUID(as_uuid=True), ForeignKey("pos_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind       = Column(String(10), nullable=False)   # DROP | PAYOUT
    amount     = Column(Numeric(14, 2), nullable=False)
    reason     = Column(String(200), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class POSSessionReport(Base, TimestampMixin):
    """M56.S02.T002 X (mid-shift) or Z (close) report. Totals are computed by the server only; a Z whose variance is over
    POS_CASHUP_VARIANCE_LIMIT waits for a second person with pos.cashup_approve."""
    __tablename__ = "pos_session_reports"

    id          = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id  = Column(UUID(as_uuid=True), ForeignKey("pos_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind        = Column(String(1), nullable=False)    # X | Z
    report_no   = Column(String(50), nullable=False)
    status      = Column(String(20), nullable=False, default="FINAL")   # FINAL | PENDING_APPROVAL | APPROVED
    totals      = Column(JSONB, nullable=False)
    variance    = Column(Numeric(14, 2), nullable=True)   # largest absolute tender variance (Z only)
    created_by  = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
