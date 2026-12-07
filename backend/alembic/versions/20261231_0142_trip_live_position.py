"""Live delivery tracking: the driver's phone reports where the trip's vehicle is, so the customer sees it and a live arrival time.

Revision ID: 20261231_0142
Revises: 20261231_0141
"""
from alembic import op

revision = "20261231_0142"
down_revision = "20261231_0141"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE delivery_trips
            ADD COLUMN IF NOT EXISTS last_lat numeric(10,7) CHECK (last_lat BETWEEN -90 AND 90),
            ADD COLUMN IF NOT EXISTS last_lng numeric(10,7) CHECK (last_lng BETWEEN -180 AND 180),
            ADD COLUMN IF NOT EXISTS last_seen_at timestamptz""")


def downgrade() -> None:
    op.execute("ALTER TABLE delivery_trips DROP COLUMN IF EXISTS last_seen_at, DROP COLUMN IF EXISTS last_lng, DROP COLUMN IF EXISTS last_lat")
