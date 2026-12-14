"""Field app screen timings (P-5, Kenya pilot).

The field app on the rep's phone measures how long each screen took (screen opened -> its data on screen), how many KB
it pulled and what network the phone reported (slow-2g / 2g / 3g / 4g), and sends them in batches. Supervisors read a
per-screen, per-network summary. Rows older than 60 days are removed by the daily step.

Revision ID: 20270103_0146
Revises: 20270102_0145
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20270103_0146"
down_revision = "20270102_0145"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "field_screen_timings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("screen", sa.String(40), nullable=False),
        sa.Column("ms", sa.Integer(), nullable=False),
        sa.Column("kb", sa.Numeric(10, 1), nullable=False),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.Column("net", sa.String(10), nullable=True),
        sa.Column("downlink", sa.Numeric(7, 2), nullable=True),
        sa.Column("rtt", sa.Integer(), nullable=True),
        sa.Column("saved_copy", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_field_screen_timings_user_id", "field_screen_timings", ["user_id"])
    op.create_index("ix_field_screen_timings_measured_at", "field_screen_timings", ["measured_at"])


def downgrade() -> None:
    op.drop_index("ix_field_screen_timings_measured_at", table_name="field_screen_timings")
    op.drop_index("ix_field_screen_timings_user_id", table_name="field_screen_timings")
    op.drop_table("field_screen_timings")
