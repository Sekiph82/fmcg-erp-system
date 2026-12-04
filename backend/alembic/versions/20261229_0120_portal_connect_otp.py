"""M53.S01.T003: phone OTP sign-in to POVU CONNECT for customer/distributor portal users.

portal_users gets a normalized phone (generated, so every writer stays correct), the one-time code (HMAC only, never the code),
its expiry and the wrong-attempt count. phone_e164 is a public-resolver key: the sign-in request names only the phone.

Revision ID: 20261229_0120
Revises: 20261228_0119
"""
import sqlalchemy as sa
from alembic import op

revision = "20261229_0120"
down_revision = "20261228_0119"
branch_labels = None
depends_on = None

# digits only; a national number 0XXXXXXXXX becomes 254XXXXXXXXX (Kenya)  # ponytail: one default country, per-company code when needed
DIGITS = r"regexp_replace(phone, '\D', '', 'g')"
E164 = f"CASE WHEN {DIGITS} ~ '^0[0-9]{{9}}$' THEN '254' || substr({DIGITS}, 2) ELSE NULLIF({DIGITS}, '') END"


def upgrade() -> None:
    op.execute(f"ALTER TABLE portal_users ADD COLUMN IF NOT EXISTS phone_e164 varchar(20) GENERATED ALWAYS AS ({E164}) STORED")
    op.execute("ALTER TABLE portal_users ADD COLUMN IF NOT EXISTS connect_otp_hash varchar(64)")
    op.execute("ALTER TABLE portal_users ADD COLUMN IF NOT EXISTS connect_otp_expires_at timestamptz")
    op.execute("ALTER TABLE portal_users ADD COLUMN IF NOT EXISTS connect_otp_attempts integer NOT NULL DEFAULT 0")
    op.execute("CREATE INDEX IF NOT EXISTS ix_portal_users_phone_e164 ON portal_users (phone_e164)")
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES ('portal_users', 'phone_e164') ON CONFLICT DO NOTHING"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("DELETE FROM m52_resolver_keys WHERE table_name = 'portal_users' AND column_name = 'phone_e164'"))
    op.execute("DROP INDEX IF EXISTS ix_portal_users_phone_e164")
    for c in ("connect_otp_attempts", "connect_otp_expires_at", "connect_otp_hash", "phone_e164"):
        op.execute(f"ALTER TABLE portal_users DROP COLUMN IF EXISTS {c}")
