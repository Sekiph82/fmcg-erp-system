"""M57.S03.T003 identity for FormuLab/PackLab desktops and services (ERP stays an OIDC client of the company IdP).

- IdentityLink: an IdP subject (issuer + sub) is linked to exactly one ERP user. Approval evidence names this subject.
- IdentityDevice: a desktop installation a user registered; a Bearer request from a desktop must name an active device of the
  token's user (X-Device-Id), so revoking the device stops that installation at once.
- ServiceAccount: a non-human client (IdP client-credentials client id) with explicit scopes and one company; never a user.
"""
import uuid

from sqlalchemy import JSON, BigInteger, Boolean, Column, DateTime, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base

DEVICE_APPS = ("formulab", "packlab")


class IdentityLink(Base):
    __tablename__ = "identity_links"
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_identity_links_issuer_subject"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    issuer = Column(String(500), nullable=False)
    subject = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    connect_deprovisioned_at = Column(DateTime(timezone=True), nullable=True)   # M53.S01.T003: CONNECT account deactivated


class IdentityDevice(Base):
    __tablename__ = "identity_devices"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    app = Column(String(20), nullable=False)                 # formulab | packlab
    name = Column(String(120), nullable=False)               # e.g. "QC lab PC 2"
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    client_version = Column(String(100), nullable=True)      # M57.S03.T009: X-Client-Version of the last call
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revoked_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ServiceAccount(Base):
    __tablename__ = "service_accounts"
    __table_args__ = (UniqueConstraint("client_id", name="uq_service_accounts_client_id"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(120), nullable=False)
    client_id = Column(String(255), nullable=False)          # the IdP client (azp / client_id claim)
    app = Column(String(20), nullable=False)                 # formulab | packlab
    # read before any company is active (authentication), so the table is global and the company is explicit
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True)
    scopes = Column(JSON, nullable=False, default=list)
    is_active = Column(Boolean, nullable=False, default=True)
    # M57.S03.T009 sync health: last call, client version (X-Client-Version) and how far the feed was read
    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    client_version = Column(String(100), nullable=True)
    last_feed_sequence = Column(BigInteger, nullable=True)
    last_feed_at = Column(DateTime(timezone=True), nullable=True)
    acked_sequence = Column(BigInteger, nullable=True)           # M60 INT-023: the highest sequence the client confirmed it APPLIED
    acked_at = Column(DateTime(timezone=True), nullable=True)
    # INT-N010: set once the client acknowledged with a cursor or confirmed a snapshot complete (contract 1.9.0); from then on an
    # acknowledgement needs a cursor and a snapshot is handed only on its completion
    ack_strict = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ConnectRoom(Base):
    """M53.S01.T003: the POVU CONNECT business room of one ERP access scope inside one company (team rooms)."""
    __tablename__ = "connect_rooms"
    __table_args__ = (UniqueConstraint("company_id", "scope_type", "scope_id", name="uq_connect_rooms_scope"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    scope_type = Column(String(80), nullable=False)
    scope_id = Column(String(120), nullable=False)
    room_id = Column(String(255), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
