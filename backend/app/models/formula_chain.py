"""M60 (INT-119..123): the FormuLab <-> ERP chain records kept by the ERP: pilot batches and their published results, stability
studies received from FormuLab, and approved-claim uses. Tenant tables (company_id by migration)."""
import uuid

from sqlalchemy import (JSON, Boolean, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base, TimestampMixin


class PilotBatchRecord(Base, TimestampMixin):
    """Working record of a PILOT production order: measurements with units and limits, scrap. Editable until approved."""
    __tablename__ = "pilot_batch_records"
    __table_args__ = (UniqueConstraint("production_order_id", name="uq_pilot_batch_records_order"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_order_id = Column(UUID(as_uuid=True), ForeignKey("production_orders.id", ondelete="RESTRICT"), nullable=False)
    release_import_id = Column(UUID(as_uuid=True), ForeignKey("formula_release_imports.id", ondelete="RESTRICT"), nullable=False,
                               index=True)
    measurements = Column(JSON, nullable=False, default=list)   # [{attribute,value,unit,method,temperature_c,spindle,speed,spec_min,spec_max,in_spec}]
    scrap_qty = Column(Numeric(14, 3), nullable=True)
    scrap_uom = Column(String(20), nullable=True)
    scrap_reason = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)
    status = Column(String(10), nullable=False, default="open")   # open | approved
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class PilotBatchResult(Base):
    """The approved, immutable pilot result published to FormuLab as feed entity `pilot_batch_result` (a row exists only once
    approved). Decimals are strings, timestamps ISO-8601 Z, quantities {value, unit} as in the contract."""
    __tablename__ = "pilot_batch_results"
    __table_args__ = (UniqueConstraint("production_order_id", name="uq_pilot_batch_results_order"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    record_id = Column(UUID(as_uuid=True), ForeignKey("pilot_batch_records.id", ondelete="RESTRICT"), nullable=False)
    release_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    release_import_id = Column(UUID(as_uuid=True), ForeignKey("formula_release_imports.id", ondelete="RESTRICT"), nullable=False)
    production_order_id = Column(UUID(as_uuid=True), ForeignKey("production_orders.id", ondelete="RESTRICT"), nullable=False)
    production_order_no = Column(String(50), nullable=False)
    batch_no = Column(String(100), nullable=True)
    planned = Column(JSON, nullable=False)
    actual = Column(JSON, nullable=False)
    yield_pct = Column(String(20), nullable=False)
    scrap = Column(JSON, nullable=True)
    scrap_reason = Column(Text, nullable=True)
    measurements = Column(JSON, nullable=False)
    verdict = Column(String(25), nullable=False)    # passed | passed_with_deviations | failed
    notes = Column(Text, nullable=True)
    approver = Column(JSON, nullable=False)          # {subject, name, role}
    approver_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(String(30), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class StabilityStudy(Base, TimestampMixin):
    """A reviewed stability study FormuLab sent for a formula release (command formula_release.stability_result)."""
    __tablename__ = "stability_studies"
    __table_args__ = (UniqueConstraint("release_id", "study_id", name="uq_stability_studies_release_study"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    release_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    release_import_id = Column(UUID(as_uuid=True), ForeignKey("formula_release_imports.id", ondelete="RESTRICT"), nullable=False,
                               index=True)
    study_id = Column(String(200), nullable=False)
    status = Column(String(30), nullable=False)
    has_open_critical_failure = Column(Boolean, nullable=False, default=False)
    failure_types = Column(JSON, nullable=True)
    reviewer = Column(JSON, nullable=False)
    reviewed_at = Column(String(30), nullable=False)
    conditions = Column(JSON, nullable=False)
    time_points = Column(JSON, nullable=False)
    results = Column(JSON, nullable=False)           # one row per measured attribute
    conclusion = Column(Text, nullable=True)
    shelf_life_justification = Column(Text, nullable=True)
    shelf_life_days = Column(Integer, nullable=True)
    payload_sha256 = Column(String(64), nullable=False)
    supersedes_study_id = Column(String(200), nullable=True)      # contract 1.8.0: the study this corrected one replaces
    superseded_by_id = Column(UUID(as_uuid=True), ForeignKey("stability_studies.id", ondelete="SET NULL"), nullable=True, index=True)


class ReconciliationFinding(Base, TimestampMixin):
    """M60 (INT-118): one open reconciliation condition between the ERP and FormuLab (see services/formulab_reconciliation)."""
    __tablename__ = "formulab_reconciliation_findings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ref = Column(String(120), nullable=False)
    kind = Column(String(30), nullable=False)
    record_type = Column(String(40), nullable=False)
    record_id = Column(String(60), nullable=False)
    detail = Column(JSON, nullable=False)
    status = Column(String(14), nullable=False, default="open")      # open | acknowledged | cleared
    first_seen_at = Column(DateTime(timezone=True), nullable=False)
    last_seen_at = Column(DateTime(timezone=True), nullable=False)
    alarmed_at = Column(DateTime(timezone=True), nullable=True)
    cleared_at = Column(DateTime(timezone=True), nullable=True)
    acknowledged_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)


class PilotBatchLimit(Base, TimestampMixin):
    """M60 G7b: the company's pilot batch maximum (one row per company; no row = defaults 250 kg / 2000 pcs)."""
    __tablename__ = "pilot_batch_limits"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    max_mass_kg = Column(Numeric(14, 3), nullable=False)
    max_count_pcs = Column(Numeric(14, 0), nullable=False)
    updated_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
