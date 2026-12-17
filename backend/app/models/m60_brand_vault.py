"""M60 Brand Vault connector: local copies of Vault asset versions (full history, never deleted), the ERP approval that makes a
version active, requests to the Vault, reconciliation findings for the responsible manager, and the feed position.

All four are tenant tables (company_id and row level security come from the migration)."""
import uuid

from sqlalchemy import JSON, BigInteger, Boolean, Column, Date, DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


def _id():
    return Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _ts():
    return Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class VaultSyncState(Base):
    """One row per company: Vault change-feed cursor and last sync outcome."""
    __tablename__ = "vault_sync_state"

    id              = _id()
    feed_cursor     = Column(Integer, nullable=False, default=0)
    last_poll_at    = Column(DateTime(timezone=True), nullable=True)
    last_ok_at      = Column(DateTime(timezone=True), nullable=True)
    last_sku_push_at = Column(DateTime(timezone=True), nullable=True)
    last_error      = Column(String(400), nullable=True)
    created_at      = _ts()


class VaultAssetVersion(Base):
    """A Vault asset version as ERP knows it. Active in ERP/CONNECT/Shop only when erp_status == 'active' (a manager approved it)."""
    __tablename__ = "vault_asset_versions"

    id                  = _id()
    vault_version_id    = Column(Integer, nullable=False)
    vault_asset_id      = Column(Integer, nullable=False)
    revision            = Column(Integer, nullable=False)
    sku                 = Column(String(100), nullable=True, index=True)       # null = brand level (logo, characters, icons)
    packaging_item_code = Column(String(80), nullable=True)
    kind                = Column(String(40), nullable=False)
    slot                = Column(String(200), nullable=True)
    sha256              = Column(String(64), nullable=False)
    size                = Column(BigInteger, nullable=False)
    mime                = Column(String(100), nullable=False)
    vault_status        = Column(String(20), nullable=False)                    # draft | qa | approved | retired (as last seen)
    vault_approver      = Column(String(120), nullable=True)
    vault_retired_reason = Column(String(200), nullable=True)
    erp_status          = Column(String(20), nullable=False, default="pending_approval", index=True)
    # pending_approval | active | rejected | superseded | retired | checksum_failed
    erp_decided_by      = Column(String(120), nullable=True)
    erp_decided_at      = Column(DateTime(timezone=True), nullable=True)
    erp_decision_note   = Column(String(400), nullable=True)
    storage_key         = Column(String(80), nullable=True)                     # content-addressed local copy (sha256), verified
    verified_at         = Column(DateTime(timezone=True), nullable=True)
    last_event_seq      = Column(Integer, nullable=False, default=0)
    created_at          = _ts()
    updated_at          = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class VaultRequest(Base):
    """ERP -> Vault request (image needed, label design needed, ...). Pushed to the Vault; its status comes back through the feed."""
    __tablename__ = "vault_requests"

    id                  = _id()
    type                = Column(String(40), nullable=False)
    sku                 = Column(String(100), nullable=True, index=True)
    due_date            = Column(Date, nullable=True)
    requester           = Column(String(120), nullable=False, default="")
    status              = Column(String(20), nullable=False, default="open")  # open | in_progress | delivered | accepted | rejected
    notes               = Column(Text, nullable=False, default="")
    payload             = Column(JSON, nullable=False, default=dict)
    source              = Column(String(20), nullable=False, default="manual")   # manual | trigger
    trigger_key         = Column(String(160), nullable=True)                     # idempotency of automatic requests
    vault_request_id    = Column(Integer, nullable=True)
    push_pending        = Column(Boolean, nullable=False, default=True)
    delivered_vault_version_id = Column(Integer, nullable=True)
    last_event_seq      = Column(Integer, nullable=False, default=0, server_default="0")   # INT-N012: Vault feed sequence last applied
    reject_reason       = Column(String(400), nullable=True)
    created_at          = _ts()
    updated_at          = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class VaultMismatch(Base):
    """A difference between ERP, the CONNECT/Shop product card and the Vault, routed to the responsible manager. Never auto-fixed."""
    __tablename__ = "vault_mismatches"

    id          = _id()
    sku         = Column(String(100), nullable=True, index=True)
    kind        = Column(String(40), nullable=False)
    severity    = Column(String(10), nullable=False, default="warning")      # info | warning | critical
    source      = Column(String(20), nullable=False, default="vault")       # vault | connect | shop
    details     = Column(JSON, nullable=False, default=dict)
    fingerprint = Column(String(64), nullable=False, index=True)
    status      = Column(String(12), nullable=False, default="open", index=True)   # open | resolved | dismissed
    decision    = Column(String(24), nullable=True)                          # accept_erp | accept_vault | fix_in_source | dismiss
    decision_note = Column(String(400), nullable=True)
    decided_by  = Column(String(120), nullable=True)
    decided_at  = Column(DateTime(timezone=True), nullable=True)
    created_at  = _ts()
