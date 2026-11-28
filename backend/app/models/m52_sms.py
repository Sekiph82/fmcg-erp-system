"""M52 MK-2: SMS opt-out register, one row per phone (E.164 '+digits'), company-scoped.

status OPTED_OUT (the customer texted STOP, or staff recorded it) blocks every MARKETING / campaign SMS to that phone; OPTED_IN
(the customer's own START) lifts it. Transactional notices (OTP, order and delivery notices) never read this table.
company_id + RLS and the (company_id, phone) unique key are added by migration 20261202_0093 (tenant table)."""
import uuid

from sqlalchemy import Column, DateTime, String
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class SmsOptOut(Base):
    __tablename__ = "sms_opt_outs"

    id         = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone      = Column(String(20), nullable=False, unique=True, index=True)   # unique per company once migration 0093 converts it
    status     = Column(String(12), nullable=False)                            # OPTED_OUT | OPTED_IN
    source     = Column(String(100), nullable=True)                            # inbound:STOP | manual:<user> ...
    updated_at = Column(DateTime(timezone=True), nullable=False)
