"""M56.S01.T001 document templates (pdfme template JSON, rendered by the internal pdf-render sidecar). Tenant table
(migration 20261231_0130): a company sees and renders only its own templates."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base

DOC_TYPES = ("SALES_INVOICE", "DELIVERY_NOTE", "POS_RECEIPT", "QUOTE", "PO", "GRN", "PAYSLIP", "LOT_LABEL")


class DocumentTemplate(Base):
    __tablename__ = "document_templates"
    __table_args__ = (UniqueConstraint("company_id", "doc_type", "locale", "version", name="uq_document_templates_version"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    doc_type = Column(String(30), nullable=False)
    locale = Column(String(5), nullable=False, default="en")
    version = Column(Integer, nullable=False)
    status = Column(String(12), nullable=False, default="DRAFT")      # DRAFT -> APPROVED (second person) ; RETIRED when superseded
    name = Column(String(120), nullable=False)
    template_json = Column(JSONB, nullable=False)
    sample_inputs = Column(JSONB, nullable=True)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
