"""M57.S01.T020 (audit E4): the one canonical sales target model.

Field daily targets, commission targets and CRM quotas stay the capture stores of their modules; each row is mirrored here (one row
per store row, (source, source_id) unique) by a database trigger in the writer's transaction (migration 20261220_0111). Never written
by the application; readers compare targets of one person/scope and period here.
"""
import uuid

from sqlalchemy import Column, Date, DateTime, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class SalesTarget(Base):
    __tablename__ = "sales_targets"
    __table_args__ = (UniqueConstraint("source", "source_id", name="uq_sales_targets_source"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source = Column(String(20), nullable=False)            # field_daily | commission | crm_quota
    source_id = Column(UUID(as_uuid=True), nullable=False)
    scope_type = Column(String(20), nullable=False)        # REP | TEAM | TERRITORY | COMPANY | DISTRIBUTOR
    scope_ref = Column(String(100), nullable=False)
    user_id = Column(UUID(as_uuid=True), nullable=True, index=True)   # the person, when the scope is one rep
    rep_id = Column(UUID(as_uuid=True), nullable=True)                # field sales rep (daily targets)
    period_label = Column(String(20), nullable=True)
    period_start = Column(Date, nullable=True, index=True)
    period_end = Column(Date, nullable=True)
    metric = Column(String(20), nullable=False)            # AMOUNT (money) | VALUE (commission target value)
    target_value = Column(Numeric(18, 4), nullable=False)
    target_orders = Column(Integer, nullable=True)
    currency = Column(String(10), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)
