"""Third integrator audit INT-N010 (owner decision 2026-12-21, option A): strict feed acknowledgement per service account.

A client that once acknowledged with a cursor (it carries the feed epoch) or confirmed a snapshot as complete is strict from then
on: an acknowledgement without a cursor is refused (a delayed sequence-only ack from before a restore can no longer be taken for
the new feed), and a snapshot counts as handed only when the client confirms it complete. Older clients keep working unchanged.

Revision ID: 20270130_0370
Revises: 20270129_0360
"""
import sqlalchemy as sa
from alembic import op

revision = "20270130_0370"
down_revision = "20270129_0360"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("service_accounts", sa.Column("ack_strict", sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    op.drop_column("service_accounts", "ack_strict")
