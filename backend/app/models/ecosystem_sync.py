"""M57.S03.T001 commit-ordered change feed (see services/ecosystem_feed.py). Both are tenant tables."""
from sqlalchemy import BigInteger, Column, DateTime, Identity, Index, Integer, String, UniqueConstraint, text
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


class SyncSnapshot(Base):
    """A consistent snapshot handed to a client at one sequence (pages are rebuilt from the event log as of that sequence)."""
    __tablename__ = "sync_snapshots"

    id = Column(UUID(as_uuid=True), primary_key=True)
    as_of_sequence = Column(BigInteger, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
