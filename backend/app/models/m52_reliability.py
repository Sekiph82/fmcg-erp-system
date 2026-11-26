"""M52.S01.T004 central dead-letter store: one row per work item that exhausted its retries (OPEN) or whose outcome is not
known (NEEDS_RECONCILIATION), plus an append-only trail of every replay / reconciliation / discard decision.
Payloads and messages are stored already redacted (app.core.safe_log); ``mode`` keeps local-simulated work apart from real
provider traffic. Evidence tables: downgrade archives them."""
import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base


class M52DeadLetter(Base):
    __tablename__ = "m52_dead_letters"
    __table_args__ = (Index("ix_m52_dl_status_source", "status", "source"),)

    id              = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source          = Column(String(60), nullable=False)          # replayer key: webhook_delivery | social_post | connector ...
    kind            = Column(String(20), nullable=False)          # FAILED | UNKNOWN_OUTCOME
    status          = Column(String(24), nullable=False, default="OPEN")   # OPEN | REPLAYING | REPLAYED | NEEDS_RECONCILIATION | RECONCILED_DELIVERED | DISCARDED
    provider        = Column(String(60), nullable=True)
    mode            = Column(String(20), nullable=False)          # LOCAL_SIMULATED | REAL | OFF (egress mode when it failed)
    reference_type  = Column(String(40), nullable=True)
    reference_id    = Column(String(80), nullable=True)
    idempotency_key = Column(String(200), nullable=False, unique=True)   # same failing unit of work is one row, never two
    correlation_id  = Column(String(64), nullable=True)
    error_code      = Column(String(60), nullable=True)
    error_message   = Column(Text, nullable=True)                 # redacted
    payload         = Column(JSONB, nullable=True)                # redacted
    attempts        = Column(Integer, nullable=False, default=1)
    replay_count    = Column(Integer, nullable=False, default=0)
    first_failed_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_failed_at  = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    resolved_by     = Column(String(100), nullable=True)
    resolved_at     = Column(DateTime(timezone=True), nullable=True)
    resolution_note = Column(Text, nullable=True)


class M52DeadLetterEvent(Base):
    __tablename__ = "m52_dead_letter_events"

    id             = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dead_letter_id = Column(UUID(as_uuid=True), ForeignKey("m52_dead_letters.id", ondelete="CASCADE"), nullable=False, index=True)
    action         = Column(String(30), nullable=False)           # RECORDED | REPLAY_STARTED | REPLAY_OK | REPLAY_FAILED | REPLAY_UNKNOWN | RECONCILED | DISCARDED
    actor          = Column(String(100), nullable=True)
    correlation_id = Column(String(64), nullable=True)
    detail         = Column(Text, nullable=True)                  # redacted
    created_at     = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
