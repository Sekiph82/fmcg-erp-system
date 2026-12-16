"""M60.G4 accountant package: a saved, scheduled export of the finance documents an external accountant needs
(invoices, receipts, purchases, supplier payments, customer/supplier balances, GL journal) and where it is delivered."""
import uuid

from sqlalchemy import JSON, Boolean, Column, DateTime, String, Text, func
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class AccountantExportJob(Base):
    __tablename__ = "accountant_export_jobs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(100), nullable=False)
    file_format = Column(String(10), nullable=False, default="xlsx")           # xlsx | zip (one CSV per dataset + manifest)
    datasets = Column(JSON, nullable=False, default=list)
    period = Column(String(20), nullable=False, default="previous_month")      # previous_month | previous_week | yesterday | month_to_date | year_to_date
    frequency = Column(String(10), nullable=False, default="monthly")          # manual | daily | weekly | monthly
    delivery = Column(JSON, nullable=False, default=dict)                      # {"emails": [...], "channel_id": "...", "folder_file_prefix": "..."}
    active = Column(Boolean, nullable=False, default=True)
    next_run_at = Column(DateTime(timezone=True), nullable=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    last_status = Column(String(12), nullable=True)                            # DONE | FAILED
    last_detail = Column(Text, nullable=True)
    last_period = Column(String(30), nullable=True)
    last_files = Column(JSON, nullable=False, default=list)
    created_by = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
