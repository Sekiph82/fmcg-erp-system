"""M57.S03.T006 ERP packaging specifications imported from PackLab releases (see services/packaging_import.py)."""
import uuid

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class PackagingSpec(Base):
    """M57.S03.T006: an ERP packaging specification imported from a validated PackLab release (DRAFT until an independent ERP
    approval). A spec with any `designed` (CAD/dieline nominal) dimension needs first-article metric_verified QC evidence first."""
    __tablename__ = "packaging_specs"
    __table_args__ = (UniqueConstraint("release_id", name="uq_packaging_specs_release_id"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    release_id = Column(UUID(as_uuid=True), nullable=False)
    material_id = Column(UUID(as_uuid=True), ForeignKey("materials.id", ondelete="RESTRICT"), nullable=False, index=True)
    source_asset_id = Column(String(100), nullable=False)
    source_revision_id = Column(String(200), nullable=False)
    family = Column(String(40), nullable=False)
    dimensions = Column(JSON, nullable=False)
    release_body = Column(JSON, nullable=False)          # the released spec as digested (without release_id/approval)
    content_sha256 = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False, default="DRAFT")    # DRAFT | APPROVED
    needs_first_article = Column(Integer, nullable=False, default=0)   # count of designed dimensions
    first_article = Column(JSON, nullable=True)
    first_article_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    first_article_at = Column(DateTime(timezone=True), nullable=True)
    approver_subject = Column(String(255), nullable=False)
    source_approver_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    released_at = Column(DateTime(timezone=True), nullable=False)
    service_account_id = Column(UUID(as_uuid=True), ForeignKey("service_accounts.id", ondelete="RESTRICT"), nullable=False)
    imported_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))



class PackagingQcResult(Base):
    """Contract 1.3.0 packaging_spec.qc_result: PackLab QC measurements of a released spec with the ERP's own verdict against the
    released tolerances. Never changes the spec's status or first article (an ERP person records those)."""
    __tablename__ = "packaging_qc_results"
    __table_args__ = (UniqueConstraint("spec_id", "inspection_id", name="uq_packaging_qc_results_spec_inspection"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    spec_id = Column(UUID(as_uuid=True), ForeignKey("packaging_specs.id", ondelete="RESTRICT"), nullable=False, index=True)
    inspection_id = Column(String(200), nullable=False)
    inspected_at = Column(DateTime(timezone=True), nullable=False)
    inspector_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    payload_sha256 = Column(String(64), nullable=False)
    measurements = Column(JSON, nullable=False)
    results = Column(JSON, nullable=False)              # per dimension: in_tolerance, metric_verified, pass
    verdict = Column(String(10), nullable=False)        # pass | fail (ERP decision)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
