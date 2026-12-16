"""M60 (INT-120 / C1): safety data sheet (SDS) records for finished products and raw materials.

ERP keeps only the FINAL SDS PDF (FormuLab writes sections 1,2,3,16; an authorised person completes 4-15 there). Each revision
is a row: a new revision of the same subject/source/language supersedes the previous `current` one and the old rows stay."""
import uuid

from sqlalchemy import (JSON, Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, String, Text)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base, TimestampMixin

SDS_SOURCES = ("formulab", "supplier", "internal")
SDS_REVIEW_YEARS = 3


class SdsRecord(Base, TimestampMixin):
    __tablename__ = "sds_records"
    __table_args__ = (
        CheckConstraint("(product_id IS NOT NULL) <> (material_id IS NOT NULL)", name="ck_sds_one_subject"),
        CheckConstraint("document_id IS NOT NULL OR artifact_id IS NOT NULL", name="ck_sds_has_file"),
        Index("ix_sds_subject_current", "product_id", "material_id", "source", "language", "status"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=True, index=True)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="CASCADE"), nullable=True, index=True)
    source = Column(String(20), nullable=False)               # formulab | supplier | internal
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    language = Column(String(10), nullable=False, default="en")
    revision_no = Column(Integer, nullable=False, default=1)  # ERP counter per subject/source/language
    revision_label = Column(String(50), nullable=True)        # the issuer's own revision number
    revision_date = Column(Date, nullable=False)
    review_due_date = Column(Date, nullable=False)            # revision_date + 3 years unless set
    status = Column(String(12), nullable=False, default="current", index=True)   # current | superseded
    superseded_at = Column(DateTime(timezone=True), nullable=True)
    supersedes_id = Column(UUID(as_uuid=True), ForeignKey("sds_records.id", ondelete="SET NULL"), nullable=True)
    document_id = Column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    artifact_id = Column(UUID(as_uuid=True), ForeignKey("ecosystem_artifacts.id", ondelete="SET NULL"), nullable=True)
    content_sha256 = Column(String(64), nullable=True)
    file_name = Column(String(255), nullable=True)
    dangerous_goods = Column(Boolean, nullable=False, default=False)
    un_number = Column(String(20), nullable=True)
    hazard_class = Column(String(30), nullable=True)
    sds_data = Column(JSON, nullable=True)                    # product_name, cas_numbers, h_statements, signal_word (comparison)
    formula_release_import_id = Column(UUID(as_uuid=True), nullable=True)
    review_notified_at = Column(DateTime(timezone=True), nullable=True)
    note = Column(Text, nullable=True)
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
