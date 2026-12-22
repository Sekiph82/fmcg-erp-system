"""M57.S03.T001 commit-ordered change feed (see services/ecosystem_feed.py). Both are tenant tables."""
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Identity, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base


class SyncChangeEvent(Base):
    """One change of a contract entity, written by a database trigger in the writer's transaction (sequence NULL). The feed's
    sequencer numbers committed rows per company, gap-free, in commit order (sequence, version, committed_at)."""
    __tablename__ = "sync_change_events"
    __table_args__ = (UniqueConstraint("sequence", name="uq_sync_change_events_sequence"),
                      Index("ix_sync_change_events_record", "record_id", "sequence"),
                      Index("ix_sync_change_events_pending", "id", postgresql_where=text("sequence IS NULL")))

    id = Column(BigInteger, Identity(), primary_key=True)          # insert order: the tiebreak inside one sequencing batch
    event_id = Column(UUID(as_uuid=True), nullable=False, server_default=text("uuid_generate_v4()"))
    entity = Column(String(30), nullable=False)
    record_id = Column(UUID(as_uuid=True), nullable=False)
    op = Column(String(10), nullable=False)                         # upsert | tombstone
    data = Column(JSONB, nullable=True)
    sequence = Column(BigInteger, nullable=True)
    version = Column(Integer, nullable=True)
    committed_at = Column(DateTime(timezone=True), nullable=True)


class SyncCommand(Base):
    """M57.S03.T002: every accepted command and its outcome (idempotency per company and key; the outcome is replayed)."""
    __tablename__ = "sync_commands"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_sync_commands_idempotency_key"),)

    id = Column(UUID(as_uuid=True), primary_key=True)                # the contract command_id
    idempotency_key = Column(String(128), nullable=False)
    payload_sha256 = Column(String(64), nullable=False)
    type = Column(String(40), nullable=False)
    status = Column(String(20), nullable=False)                      # applied | pending_approval | rejected
    service_account_id = Column(UUID(as_uuid=True), nullable=False)
    issued_by_subject = Column(String(255), nullable=False)
    target_id = Column(UUID(as_uuid=True), nullable=True)            # contract target.id (the record a proposal changes)
    expected_version = Column(Integer, nullable=True)                # M60 INT-019: the target version the client edited, re-checked on approval
    payload_digest = Column(String(64), nullable=True)               # M60 INT-019: sha256 of the payload as submitted (re-verified on approval)
    payload = Column(JSONB, nullable=False)
    result = Column(JSONB, nullable=False)
    received_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    decision = Column(String(10), nullable=True)                     # approved | rejected (staff decision on a proposal)
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)


class SyncSnapshot(Base):
    """A consistent snapshot handed to a client at one sequence (pages are rebuilt from the event log as of that sequence)."""
    __tablename__ = "sync_snapshots"

    id = Column(UUID(as_uuid=True), primary_key=True)
    as_of_sequence = Column(BigInteger, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    # re-score 28: the service account that took the snapshot; only it reads its pages and confirms it complete (NULL: taken before
    # 20270202_0400, open to the company's accounts as before)
    service_account_id = Column(UUID(as_uuid=True), ForeignKey("service_accounts.id", ondelete="CASCADE"), nullable=True)


class EcosystemCrosswalk(Base):
    """M57.S03.T004: explicit mapping ERP record (UUID + code) <-> FormuLab/PackLab id. Never derived from names; created only by an
    ERP decision on a crosswalk.link proposal (four-eyes) and published in the change feed as entity `crosswalk`."""
    __tablename__ = "ecosystem_crosswalks"
    # per company in the database (migration 20270127_0340, own audit A07): (company_id, system, entity, external_id)
    __table_args__ = (UniqueConstraint("system", "entity", "external_id", name="uq_ecosystem_crosswalks_external"),)

    id = Column(UUID(as_uuid=True), primary_key=True)
    entity = Column(String(30), nullable=False)
    erp_id = Column(UUID(as_uuid=True), nullable=False)
    erp_code = Column(String(100), nullable=False)
    system = Column(String(20), nullable=False)
    external_id = Column(String(200), nullable=False)
    status = Column(String(10), nullable=False, default="active")      # active | retired | conflict
    linked_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    linked_by = Column(UUID(as_uuid=True), nullable=True)
    command_id = Column(UUID(as_uuid=True), nullable=True)
