"""M58.S01.T001 attendance at a registered gate reader, using the existing M42 business-card QR (owner directive 2026-12-05,
GitHub issue #3). No new QR, card or credential: the reader scans the card's public URL, the server resolves the slug and records
a punch only when the signed-in employee has just sent a fresh GPS fix inside that site's geofence. All tables are tenant tables
(company_id + FORCE RLS via migration 0140)."""
import uuid

from sqlalchemy import Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class AttendanceSite(Base):
    """A workplace with a geofence and its own time zone (no real factory assumed)."""
    __tablename__ = "attendance_sites"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(120), nullable=False)
    lat = Column(Numeric(10, 7), nullable=False)
    lng = Column(Numeric(10, 7), nullable=False)
    radius_m = Column(Integer, nullable=False, default=150)
    max_accuracy_m = Column(Integer, nullable=False, default=100)
    timezone = Column(String(60), nullable=False, default="Africa/Nairobi")
    trusted_networks = Column(String(500))   # M58.S01.T002: optional CIDR list a location check must come from
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AttendanceTerminal(Base):
    """A company-owned fixed reader at a site; each one records one direction (IN or OUT)."""
    __tablename__ = "attendance_terminals"
    __table_args__ = (CheckConstraint("direction IN ('IN', 'OUT')", name="ck_attendance_terminal_direction"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    site_id = Column(UUID(as_uuid=True), ForeignKey("attendance_sites.id"), nullable=False)
    name = Column(String(120), nullable=False)
    direction = Column(String(3), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    last_seen_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    # M58.S01.T002 (owner 2026-12-21): the one device this reader accepts scans from (see migration 0390)
    device_key_hash = Column(String(64))   # SHA-256 of the device key; the key itself is never stored
    device_label = Column(String(120))
    device_bound_at = Column(DateTime(timezone=True))
    device_bound_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    pairing_code_hash = Column(String(64), index=True)   # one-time code HR hands to the device, 15 minutes
    pairing_expires_at = Column(DateTime(timezone=True))


class AttendanceLocationCheck(Base):
    """Short-lived, single-use evidence: the signed-in employee's fresh fix inside a site. Deleted after the retention period."""
    __tablename__ = "attendance_location_checks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id = Column(UUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False)
    site_id = Column(UUID(as_uuid=True), ForeignKey("attendance_sites.id"), nullable=False)
    lat = Column(Numeric(10, 7), nullable=False)
    lng = Column(Numeric(10, 7), nullable=False)
    accuracy_m = Column(Numeric(8, 1), nullable=False)
    distance_m = Column(Numeric(8, 1), nullable=False)
    fix_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    consumed_at = Column(DateTime(timezone=True))
    flags = Column(String(200))   # M58.S01.T002: signs of a faked location (svc.GPS_FLAGS), comma separated
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AttendancePunch(Base):
    """One IN/OUT event. Never deleted or edited: a correction voids it through an approved exception (history kept)."""
    __tablename__ = "attendance_punches"
    __table_args__ = (CheckConstraint("direction IN ('IN', 'OUT')", name="ck_attendance_punch_direction"),
                      CheckConstraint("source IN ('READER', 'EXCEPTION')", name="ck_attendance_punch_source"),
                      UniqueConstraint("terminal_id", "request_id", name="uq_attendance_punch_request"))

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id = Column(UUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False)
    site_id = Column(UUID(as_uuid=True), ForeignKey("attendance_sites.id"), nullable=False)
    terminal_id = Column(UUID(as_uuid=True), ForeignKey("attendance_terminals.id"))
    direction = Column(String(3), nullable=False)
    punched_at = Column(DateTime(timezone=True), nullable=False)
    work_date = Column(Date, nullable=False)   # local shift day; overnight shifts keep their start day
    source = Column(String(10), nullable=False)
    evidence_id = Column(UUID(as_uuid=True), ForeignKey("attendance_location_checks.id", ondelete="SET NULL"), unique=True)
    accuracy_m = Column(Numeric(8, 1))
    distance_m = Column(Numeric(8, 1))
    gps_flags = Column(String(200))   # M58.S01.T002: flags of the location check this punch used
    request_id = Column(String(80))
    exception_id = Column(UUID(as_uuid=True))
    recorded_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    voided_at = Column(DateTime(timezone=True))
    void_exception_id = Column(UUID(as_uuid=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AttendanceException(Base):
    """A manager-approved correction: add a punch (GPS failure, no phone) or void a wrong one. Approver is a second person."""
    __tablename__ = "attendance_exceptions"
    __table_args__ = (CheckConstraint("kind IN ('ADD', 'VOID')", name="ck_attendance_exception_kind"),
                      CheckConstraint("status IN ('PENDING', 'APPROVED', 'REJECTED')", name="ck_attendance_exception_status"))

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind = Column(String(5), nullable=False)
    employee_id = Column(UUID(as_uuid=True), ForeignKey("hr_employees.id", ondelete="CASCADE"), nullable=False)
    site_id = Column(UUID(as_uuid=True), ForeignKey("attendance_sites.id"))
    punch_id = Column(UUID(as_uuid=True), ForeignKey("attendance_punches.id"))
    direction = Column(String(3))
    punched_at = Column(DateTime(timezone=True))
    reason = Column(Text, nullable=False)
    status = Column(String(10), nullable=False, default="PENDING")
    requested_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    decided_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    decided_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
