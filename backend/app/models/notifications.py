from __future__ import annotations
import uuid
from datetime import datetime, date, timezone
from enum import Enum as PyEnum
from sqlalchemy import (
    Column, String, Boolean, DateTime, Date,
    ForeignKey, Text, Integer, Enum, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from app.db.base import Base


class NotificationType(str, PyEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    APPROVAL_REQUIRED = "approval_required"
    TASK_ASSIGNED = "task_assigned"
    REMINDER = "reminder"
    SYSTEM_ALERT = "system_alert"
    ANNOUNCEMENT = "announcement"


class NotificationPriority(str, PyEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class NotificationChannel(str, PyEnum):
    IN_APP = "in_app"
    EMAIL = "email"
    SMS = "sms"
    WHATSAPP = "whatsapp"


class NotificationStatus(str, PyEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    READ = "read"


class NCNotifAIAgentType(str, PyEnum):
    OPTIMIZER = "optimizer"
    BEHAVIOR_ANALYZER = "behavior_analyzer"


class NCNotifAIRecStatus(str, PyEnum):
    PENDING = "pending"
    ACKNOWLEDGED = "acknowledged"
    ACTIONED = "actioned"
    DISMISSED = "dismissed"


class Notification(Base):
    __tablename__ = "nc_notifications"

    notification_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(String(100), nullable=False)
    user_name = Column(String(200), nullable=True)
    title = Column(String(300), nullable=False)
    message = Column(Text, nullable=False)
    notification_type = Column(Enum(NotificationType, name="system_notificationtype"), nullable=False)
    priority = Column(Enum(NotificationPriority), default=NotificationPriority.NORMAL, nullable=False)
    channel = Column(Enum(NotificationChannel), default=NotificationChannel.IN_APP, nullable=False)
    status = Column(Enum(NotificationStatus), default=NotificationStatus.PENDING, nullable=False)
    reference_type = Column(String(100), nullable=True)
    reference_id = Column(String(200), nullable=True)
    module = Column(String(100), nullable=True)
    read_flag = Column(Boolean, default=False)
    read_at = Column(DateTime, nullable=True)
    sent_at = Column(DateTime, nullable=True)
    scheduled_for = Column(DateTime, nullable=True)
    retry_count = Column(Integer, default=0)
    error_message = Column(Text, nullable=True)
    created_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class NotificationPreference(Base):
    __tablename__ = "nc_notification_preferences"

    preference_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(String(100), nullable=False)
    notification_type = Column(Enum(NotificationType, name="system_notificationtype"), nullable=False)
    channel = Column(Enum(NotificationChannel), nullable=False)
    enabled_flag = Column(Boolean, default=True)
    muted_until = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "notification_type", "channel", name="uq_nc_pref_user_type_channel"),
    )


class NotificationTemplate(Base):
    __tablename__ = "nc_notification_templates"

    template_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_code = Column(String(100), unique=True, nullable=False)
    template_name = Column(String(200), nullable=False)
    notification_type = Column(Enum(NotificationType, name="system_notificationtype"), nullable=False)
    channel = Column(Enum(NotificationChannel), default=NotificationChannel.IN_APP, nullable=False)
    title_template = Column(String(300), nullable=False)
    message_template = Column(Text, nullable=False)
    language = Column(String(10), default="en")
    active_flag = Column(Boolean, default=True)
    module = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class NotificationSchedule(Base):
    __tablename__ = "nc_notification_schedules"

    schedule_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(String(100), nullable=False)
    title = Column(String(300), nullable=False)
    message = Column(Text, nullable=False)
    notification_type = Column(Enum(NotificationType, name="system_notificationtype"), default=NotificationType.REMINDER, nullable=False)
    channel = Column(Enum(NotificationChannel), default=NotificationChannel.IN_APP, nullable=False)
    scheduled_for = Column(DateTime, nullable=False)
    recurring = Column(Boolean, default=False)
    recurrence_days = Column(Integer, nullable=True)
    reference_type = Column(String(100), nullable=True)
    reference_id = Column(String(200), nullable=True)
    active_flag = Column(Boolean, default=True)
    last_sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class NCNotifAIRecommendation(Base):
    __tablename__ = "nc_ai_recommendations"

    rec_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_type = Column(Enum(NCNotifAIAgentType), nullable=False)
    status = Column(Enum(NCNotifAIRecStatus), default=NCNotifAIRecStatus.PENDING, nullable=False)
    title = Column(String(300), nullable=False)
    body = Column(Text, nullable=False)
    user_id = Column(String(100), nullable=True)
    score = Column(Integer, nullable=True)
    actioned_by = Column(String(200), nullable=True)
    actioned_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class ConnectNotice(Base):
    """M54.S01.T001: the POVU CONNECT (Matrix) notice of one ERP notification (connect_notify). Tenant table (company_id by
    migration 20261231_0123). queued -> sent (homeserver stored the event) | failed (retried) | no_account (no CONNECT account)."""
    __tablename__ = "connect_notices"

    notification_id = Column(UUID(as_uuid=True), primary_key=True)
    status = Column(String(20), nullable=False, default="queued")
    room_id = Column(String(255), nullable=True)
    event_id = Column(String(255), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    error = Column(String(200), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime(timezone=True), nullable=True)


class ConnectPartnerEvent(Base):
    """M54.S01.T001: one customer/distributor business event posted to the customer's CONNECT room (connect_partner_events).
    key = <so|sh|inv|pay>:<row id>:<state>; tenant table (migration 20261231_0124)."""
    __tablename__ = "connect_partner_events"

    key = Column(String(120), primary_key=True)
    status = Column(String(20), nullable=False, default="queued")
    room_id = Column(String(255), nullable=True)
    event_id = Column(String(255), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    error = Column(String(200), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime(timezone=True), nullable=True)


class ConnectAssistantRoom(Base):
    """M54.S01.T003: the private "POVU Assistant" chat of one portal user (partner signed in to POVU CONNECT by phone). Messages the
    person writes there go to the website chat service agent through its CRM chat session (same grounding, limits, hand-off and CRM
    inbox); staff replies from the CRM inbox come back into the room. Global table: the assistant worker resolves the company per room."""
    __tablename__ = "connect_assistant_rooms"

    room_id = Column(String(255), primary_key=True)
    portal_user_id = Column(UUID(as_uuid=True), ForeignKey("portal_users.id", ondelete="CASCADE"), nullable=False, index=True)
    matrix_user_id = Column(String(255), nullable=False)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    crm_session_id = Column(UUID(as_uuid=True), ForeignKey("crm_chat_sessions.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class ConnectSyncState(Base):
    """M54.S01.T003: where a CONNECT worker's Matrix /sync stopped (next_batch), so a restart resumes without replaying or losing messages."""
    __tablename__ = "connect_sync_state"

    name = Column(String(40), primary_key=True)
    next_batch = Column(Text, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
