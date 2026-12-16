"""M60 Brand Vault connector: Vault asset versions (full history), ERP approval state, requests to the Vault, reconciliation findings.

Four tenant tables (company_id, FORCE row level security). Nothing here is ever deleted by the application.

Revision ID: 20270115_0200
Revises: 20270105_0148
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270115_0200"
down_revision = "20270105_0148"
branch_labels = None
depends_on = None

TABLES = ("vault_sync_state", "vault_asset_versions", "vault_requests", "vault_mismatches")
U = postgresql.UUID(as_uuid=True)


def _pk():
    return sa.Column("id", U, primary_key=True)


def _ts(name="created_at"):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        "vault_sync_state", _pk(),
        sa.Column("feed_cursor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_poll_at", sa.DateTime(timezone=True)), sa.Column("last_ok_at", sa.DateTime(timezone=True)),
        sa.Column("last_sku_push_at", sa.DateTime(timezone=True)), sa.Column("last_error", sa.String(400)), _ts())
    op.create_table(
        "vault_asset_versions", _pk(),
        sa.Column("vault_version_id", sa.Integer(), nullable=False), sa.Column("vault_asset_id", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False), sa.Column("sku", sa.String(100)),
        sa.Column("packaging_item_code", sa.String(80)), sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("slot", sa.String(200)), sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False), sa.Column("mime", sa.String(100), nullable=False),
        sa.Column("vault_status", sa.String(20), nullable=False), sa.Column("vault_approver", sa.String(120)),
        sa.Column("vault_retired_reason", sa.String(200)),
        sa.Column("erp_status", sa.String(20), nullable=False, server_default="pending_approval"),
        sa.Column("erp_decided_by", sa.String(120)), sa.Column("erp_decided_at", sa.DateTime(timezone=True)),
        sa.Column("erp_decision_note", sa.String(400)), sa.Column("storage_key", sa.String(80)),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("last_event_seq", sa.Integer(), nullable=False, server_default="0"), _ts(), _ts("updated_at"))
    op.create_table(
        "vault_requests", _pk(),
        sa.Column("type", sa.String(40), nullable=False), sa.Column("sku", sa.String(100)), sa.Column("due_date", sa.Date()),
        sa.Column("requester", sa.String(120), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""), sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("source", sa.String(20), nullable=False, server_default="manual"), sa.Column("trigger_key", sa.String(160)),
        sa.Column("vault_request_id", sa.Integer()), sa.Column("push_pending", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("delivered_vault_version_id", sa.Integer()), sa.Column("reject_reason", sa.String(400)), _ts(), _ts("updated_at"))
    op.create_table(
        "vault_mismatches", _pk(),
        sa.Column("sku", sa.String(100)), sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False, server_default="warning"),
        sa.Column("source", sa.String(20), nullable=False, server_default="vault"), sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="open"), sa.Column("decision", sa.String(24)),
        sa.Column("decision_note", sa.String(400)), sa.Column("decided_by", sa.String(120)),
        sa.Column("decided_at", sa.DateTime(timezone=True)), _ts())
    bind = op.get_bind()
    cid = T.ensure_default_company(bind)
    for t in TABLES:
        T.apply_tenant_table(bind, t, cid)
    op.create_index("uq_vault_sync_state_company", "vault_sync_state", ["company_id"], unique=True)
    op.create_index("uq_vault_asset_versions_vault_id", "vault_asset_versions", ["company_id", "vault_version_id"], unique=True)
    op.create_index("ix_vault_asset_versions_sku", "vault_asset_versions", ["sku"])
    op.create_index("ix_vault_asset_versions_erp_status", "vault_asset_versions", ["erp_status"])
    op.create_index("ix_vault_requests_sku", "vault_requests", ["sku"])
    op.create_index("uq_vault_requests_trigger", "vault_requests", ["company_id", "trigger_key"], unique=True,
                    postgresql_where=sa.text("trigger_key IS NOT NULL"))
    op.create_index("ix_vault_mismatches_sku", "vault_mismatches", ["sku"])
    op.create_index("ix_vault_mismatches_fingerprint", "vault_mismatches", ["fingerprint"])
    op.create_index("ix_vault_mismatches_status", "vault_mismatches", ["status"])


def downgrade() -> None:
    bind = op.get_bind()
    for t in reversed(TABLES):
        T.forget_tenant_table(bind, t)
        op.execute(f"DROP TABLE IF EXISTS {t}")
