"""IoT edge collector: domain events (checkweigher, weighbridge, vision, lab, RFID) reported by the factory edge.

Tenant table (company_id, FORCE row level security).

Revision ID: 20270118_0230
Revises: 20270105_0148
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270118_0230"
down_revision = "20270105_0148"
branch_labels = None
depends_on = None

TABLE = "iot_edge_events"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("device_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("iot_devices.id", ondelete="SET NULL")),
        sa.Column("device_code", sa.String(100), nullable=False),
        sa.Column("message_id", sa.String(255)),
        sa.Column("event_type", sa.String(60), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("review_status", sa.String(20), nullable=False, server_default="RECORDED"),
        sa.Column("linked_ref_type", sa.String(60)),
        sa.Column("linked_ref_id", sa.String(100)),
        sa.Column("created_at", sa.DateTime()),
    )
    op.create_index("ix_iot_edge_events_device_id", TABLE, ["device_id"])
    op.create_index("ix_iot_edge_events_device_code", TABLE, ["device_code"])
    op.create_index("ix_iot_edge_events_review_status", TABLE, ["review_status"])
    op.create_index("ix_iot_edge_events_type_time", TABLE, ["event_type", "occurred_at"])
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))


def downgrade() -> None:
    bind = op.get_bind()
    T.forget_tenant_table(bind, TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
