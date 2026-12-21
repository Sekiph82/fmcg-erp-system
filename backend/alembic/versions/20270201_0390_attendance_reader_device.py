"""M58.S01.T002 (owner 2026-12-21): every gate reader is bound to one device.

HR makes a one-time pairing code (15 minutes) for a reader; the gate device signs in with a hr.attendance_scan account, types the
code and receives a device key, which the ERP keeps only as a SHA-256 hash. A reader without a paired device records nothing, and
a paired reader accepts scans only with its device key. Re-pairing replaces the key; unpairing removes it.

Revision ID: 20270201_0390
Revises: 20270131_0380
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20270201_0390"
down_revision = "20270131_0380"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("attendance_terminals", sa.Column("device_key_hash", sa.String(64), nullable=True))
    op.add_column("attendance_terminals", sa.Column("device_label", sa.String(120), nullable=True))
    op.add_column("attendance_terminals", sa.Column("device_bound_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("attendance_terminals", sa.Column("device_bound_by", postgresql.UUID(as_uuid=True),
                                                    sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True))
    op.add_column("attendance_terminals", sa.Column("pairing_code_hash", sa.String(64), nullable=True))
    op.add_column("attendance_terminals", sa.Column("pairing_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_attendance_terminals_pairing_code_hash", "attendance_terminals", ["pairing_code_hash"])


def downgrade() -> None:
    op.drop_index("ix_attendance_terminals_pairing_code_hash", table_name="attendance_terminals")
    for c in ("pairing_expires_at", "pairing_code_hash", "device_bound_by", "device_bound_at", "device_label", "device_key_hash"):
        op.drop_column("attendance_terminals", c)
