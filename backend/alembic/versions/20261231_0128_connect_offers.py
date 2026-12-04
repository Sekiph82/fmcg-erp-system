"""M54.S01.T003: consented offers in POVU CONNECT. portal_accounts.connect_offers (+ when it last changed): the partner's own
opt-in to promotions/announcements in their CONNECT business room (off by default); crm_email_campaigns.connect: the segment
campaign is also posted there (consented accounts only, quiet hours respected).

Revision ID: 20261231_0128
Revises: 20261231_0127
"""
from alembic import op

revision = "20261231_0128"
down_revision = "20261231_0127"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE portal_accounts ADD COLUMN IF NOT EXISTS connect_offers boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE portal_accounts ADD COLUMN IF NOT EXISTS connect_offers_at timestamptz")
    op.execute("ALTER TABLE crm_email_campaigns ADD COLUMN IF NOT EXISTS connect boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE crm_email_campaigns DROP COLUMN IF EXISTS connect")
    op.execute("ALTER TABLE portal_accounts DROP COLUMN IF EXISTS connect_offers_at")
    op.execute("ALTER TABLE portal_accounts DROP COLUMN IF EXISTS connect_offers")
