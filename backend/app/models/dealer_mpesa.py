"""M60.G10b dealer M-Pesa (owner decision 2026-12-16: dealers are paid through M-Pesa, not cash on delivery).

Each distributor / sub-dealer can have its own receiving number (Buy Goods till or Paybill) with its own Daraja credentials, stored
encrypted (Fernet, the provider-credentials pattern). Money in from a retailer for a dealer order, and money a dealer pays the company
(Paybill, account = dealer code), is kept as one receipt ledger (dealer_mpesa_payments): one row per STK push or C2B confirmation,
idempotent on the M-Pesa receipt number. Receipts that cannot be matched, and overpayments, wait in a review queue.
"""
import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base, TimestampMixin

ACCOUNT_KINDS = ("till", "paybill")
ACCOUNT_RULES = ("order_code", "retailer_code")
PAYMENT_STATUSES = ("PENDING", "SUCCESS", "FAILED", "CANCELLED", "TIMEOUT")
MATCH_STATUSES = ("NONE", "MATCHED", "PARTIAL", "OVERPAID", "UNMATCHED", "RESOLVED")


class DealerMpesaAccount(Base, TimestampMixin):
    """A dealer's own M-Pesa receiving number. credentials_enc holds {consumer_key, consumer_secret, passkey, callback_token} (encrypted)."""
    __tablename__ = "dealer_mpesa_accounts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    distributor_id = Column(UUID(as_uuid=True), ForeignKey("distributors.id", ondelete="CASCADE"), nullable=False, unique=True)
    kind = Column(String(10), nullable=False)                    # till (Buy Goods) | paybill
    shortcode = Column(String(20), nullable=False)               # Paybill number, or the till's store / head-office number
    till_number = Column(String(20), nullable=True)              # Buy Goods till (PartyB) when it differs from the store number
    account_rule = Column(String(20), nullable=False, default="order_code")   # what the payer types as the account: order_code | retailer_code
    environment = Column(String(12), nullable=False, default="sandbox")
    callback_token_hash = Column(String(64), nullable=False, unique=True)
    credentials_enc = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    c2b_registered_at = Column(DateTime(timezone=True), nullable=True)


class DealerMpesaPayment(Base, TimestampMixin):
    """One M-Pesa receipt (or a push that has not answered yet). direction in = a retailer paid the dealer; upstream = the dealer paid the company."""
    __tablename__ = "dealer_mpesa_payments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    distributor_id = Column(UUID(as_uuid=True), ForeignKey("distributors.id", ondelete="CASCADE"), nullable=True, index=True)   # none: nobody identified yet
    direction = Column(String(10), nullable=False, default="in")
    channel = Column(String(5), nullable=False)                  # stk | c2b
    order_id = Column(UUID(as_uuid=True), ForeignKey("dealer_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    customer_id = Column(UUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL"), nullable=True)
    phone = Column(String(30), nullable=True)
    amount_requested = Column(Numeric(14, 2), nullable=True)
    amount_paid = Column(Numeric(14, 2), nullable=True)
    applied_amount = Column(Numeric(14, 2), nullable=False, default=0)
    allocations = Column(Text, nullable=True)                    # JSON [{order_id | invoice_no, amount}]
    checkout_request_id = Column(String(100), nullable=True, unique=True)
    merchant_request_id = Column(String(100), nullable=True)
    receipt_number = Column(String(30), nullable=True)
    bill_ref = Column(String(100), nullable=True)
    status = Column(String(12), nullable=False, default="PENDING")
    match_status = Column(String(12), nullable=False, default="NONE")
    review_status = Column(String(10), nullable=False, default="NONE")   # NONE | OPEN | RESOLVED
    review_note = Column(String(300), nullable=True)
    result_code = Column(Integer, nullable=True)
    result_desc = Column(String(300), nullable=True)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(String(200), nullable=True)
