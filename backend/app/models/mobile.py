"""Mobile Apps Support Layer — push tokens and app sessions."""
from __future__ import annotations
import uuid
from datetime import datetime
from enum import Enum as PyEnum
from sqlalchemy import Column, String, Boolean, DateTime, Enum, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from app.db.base import Base


class MobilePlatform(str, PyEnum):
    IOS = "ios"
    ANDROID = "android"
    WEB = "web"


class MobilePushToken(Base):
    __tablename__ = "mobile_push_tokens"

    push_token_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(String(100), nullable=False, index=True)
    device_id = Column(String(255), nullable=False)
    device_name = Column(String(255), nullable=True)
    platform = Column(Enum(MobilePlatform), nullable=False)
    token = Column(Text, nullable=False)
    active_flag = Column(Boolean, default=True, nullable=False)
    app_version = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_seen_at = Column(DateTime, default=datetime.utcnow)


class MobileAppSession(Base):
    __tablename__ = "mobile_app_sessions"

    session_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(String(100), nullable=False, index=True)
    device_id = Column(String(255), nullable=False)
    device_name = Column(String(255), nullable=True)
    platform = Column(Enum(MobilePlatform), nullable=True)
    os_version = Column(String(100), nullable=True)
    app_version = Column(String(50), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    last_sync_at = Column(DateTime, default=datetime.utcnow)
    created_at = Column(DateTime, default=datetime.utcnow)



class WebPushSubscription(Base):
    """Browser push subscription of one installed PWA (M37.S03.T001)."""
    __tablename__ = "web_push_subscriptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    endpoint = Column(String(1000), nullable=False, unique=True)
    p256dh = Column(String(200), nullable=False)
    auth = Column(String(100), nullable=False)
    user_agent = Column(String(300), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: __import__("datetime").datetime.now(__import__("datetime").timezone.utc))
    last_sent_at = Column(DateTime(timezone=True), nullable=True)
class WebPushSetting(Base):
    """M54.S01.T001: one person's push choices. Lock-screen preview is off by default (no business text or personal data on a
    locked screen); quiet hours hold non-critical pushes until the window ends (hours in the person's time zone)."""
    __tablename__ = "web_push_settings"

    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    show_preview = Column(Boolean, nullable=False, default=False)
    quiet_start = Column(Integer, nullable=True)   # hour 0-23, both set = quiet window (may cross midnight)
    quiet_end = Column(Integer, nullable=True)
    time_zone = Column(String(64), nullable=False, default="Africa/Nairobi")


class WebPushDelivery(Base):
    """M54.S01.T001: one push of one message (tag) to one device. Status only moves on evidence: queued -> accepted (the push
    gateway took it) -> shown / clicked (receipt from the device's service worker); failed / held / gone otherwise.
    Unique per (subscription, tag) so a message is never pushed twice to the same device. The id is the receipt token."""
    __tablename__ = "web_push_deliveries"
    __table_args__ = (UniqueConstraint("subscription_id", "tag", name="uq_web_push_delivery"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    subscription_id = Column(UUID(as_uuid=True), ForeignKey("web_push_subscriptions.id", ondelete="SET NULL"), nullable=True)
    user_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    tag = Column(String(100), nullable=False, index=True)
    payload = Column(Text, nullable=False)
    critical = Column(Boolean, nullable=False, default=False)
    status = Column(String(20), nullable=False, default="queued")
    attempts = Column(Integer, nullable=False, default=0)
    error = Column(String(200), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: __import__("datetime").datetime.now(__import__("datetime").timezone.utc))
    updated_at = Column(DateTime(timezone=True), nullable=True)


class ConnectPushSubscription(Base):
    """M54.S01.T001: browser push subscription of one POVU CONNECT app (staff or partner Matrix account). Synapse's pusher calls the
    ERP push gateway (/public/matrix-push/_matrix/push/v1/notify) with the pusher data, which carries a per-subscription token
    (only its SHA-256 is kept here); the gateway then sends a generic Web Push with the ERP VAPID key."""
    __tablename__ = "connect_push_subscriptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    matrix_user_id = Column(String(255), nullable=False, index=True)
    endpoint = Column(String(1000), nullable=False, unique=True)
    p256dh = Column(String(200), nullable=False)
    auth = Column(String(100), nullable=False)
    token_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: __import__("datetime").datetime.now(__import__("datetime").timezone.utc))
    last_sent_at = Column(DateTime(timezone=True), nullable=True)
    last_status = Column(String(40), nullable=True)
