"""M52 R-E22 M-Pesa reversal / refund of a completed sales-order STK payment (Daraja Reversal API).

One reversal per M-Pesa transaction (unique mpesa_transaction_id); the Daraja result callback is matched by the
OriginatorConversationID we generated, and a replayed or late result never changes a settled row (COMPLETED / FAILED).
company_id + RLS are added by migration 20261202_0092 (tenant table)."""
import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class MpesaReversal(Base):
    __tablename__ = "mpesa_reversals"

    id                         = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mpesa_transaction_id       = Column(UUID(as_uuid=True), ForeignKey("mpesa_transactions.id", ondelete="RESTRICT"), nullable=False, unique=True)
    receipt_number             = Column(String(100), nullable=False)              # the M-Pesa receipt being reversed (Daraja TransactionID)
    amount                     = Column(Numeric(16, 2), nullable=False)
    reason                     = Column(String(255), nullable=False)
    status                     = Column(String(12), nullable=False, default="REQUESTED")   # REQUESTED | ACCEPTED | COMPLETED | FAILED | REJECTED
    originator_conversation_id = Column(String(64), nullable=False, unique=True)
    conversation_id            = Column(String(64), nullable=True)
    result_code                = Column(String(20), nullable=True)
    result_desc                = Column(Text, nullable=True)
    reversal_receipt           = Column(String(100), nullable=True)               # the new receipt Safaricom issues for the reversal
    requested_by_id            = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at                 = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at               = Column(DateTime(timezone=True), nullable=True)
