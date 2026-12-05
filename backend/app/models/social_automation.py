"""M56.S04.T001 Instagram comment-to-DM automations and their send log (tenant tables, company_id + FORCE RLS).

An automation answers a keyword comment on the company's own Instagram post with one private reply. It goes LIVE only after a
second editor approved exactly its current content (marketing_send_guard, kind SOCIAL_DM); any edit sends it back to DRAFT.
One social_dm_log row per (automation, comment) is the dedupe key: a replayed webhook never sends twice."""
import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class SocialAutomation(Base):
    __tablename__ = "social_automations"

    id            = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    channel_id    = Column(UUID(as_uuid=True), ForeignKey("social_channels.id", ondelete="CASCADE"), nullable=False, index=True)
    name          = Column(String(120), nullable=False)
    media_ids     = Column(JSON, nullable=False, default=list)    # the own posts it watches; empty = every own post
    keywords      = Column(JSON, nullable=False, default=list)
    whole_word    = Column(Boolean, nullable=False, default=True)
    message       = Column(Text, nullable=False)                  # {username} and {link} merge tags
    link_url      = Column(String(500), nullable=True)            # the tracked destination of {link}
    link_slug     = Column(String(24), nullable=False, unique=True)
    clicks        = Column(Integer, nullable=False, default=0)
    daily_cap     = Column(Integer, nullable=False, default=200)
    status        = Column(String(16), nullable=False, default="DRAFT")   # DRAFT | PENDING_APPROVAL | LIVE | PAUSED
    approval_id   = Column(UUID(as_uuid=True), nullable=True)
    created_by    = Column(String(100), nullable=False)
    approved_by   = Column(String(100), nullable=True)
    approved_at   = Column(DateTime(timezone=True), nullable=True)
    created_at    = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at    = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class SocialDMLog(Base):
    __tablename__ = "social_dm_log"

    id              = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    automation_id   = Column(UUID(as_uuid=True), ForeignKey("social_automations.id", ondelete="CASCADE"), nullable=False, index=True)
    comment_id      = Column(String(120), nullable=False)
    media_id        = Column(String(120), nullable=True)
    commenter_id    = Column(String(120), nullable=True)
    commenter_name  = Column(String(200), nullable=True)
    comment_text    = Column(Text, nullable=True)
    commented_at    = Column(DateTime(timezone=True), nullable=False)
    matched_keyword = Column(String(120), nullable=True)
    # PENDING | SENT | FAILED | SKIPPED_RATE_LIMIT | SKIPPED_DAILY_CAP | SKIPPED_TOO_OLD | SKIPPED_OPTED_OUT | SKIPPED_PAUSED
    status          = Column(String(20), nullable=False, default="PENDING")
    attempts        = Column(Integer, nullable=False, default=0)
    requeues        = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime(timezone=True), nullable=True, index=True)
    error           = Column(String(300), nullable=True)
    message_id      = Column(String(120), nullable=True)
    sent_at         = Column(DateTime(timezone=True), nullable=True)
    clicks          = Column(Integer, nullable=False, default=0)
    lead_id         = Column(UUID(as_uuid=True), nullable=True)
    created_at      = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
