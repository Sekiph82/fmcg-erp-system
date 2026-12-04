"""M54.S02.T001: phone OTP sign-in to POVU CONNECT for supplier portal users (same rule as partners, migration 0120).

sp_users gets the generated normalized phone, the one-time code (HMAC only), its expiry and the wrong-attempt count, plus
connect_deprovisioned_at; phone_e164 is a public-resolver key (the sign-in request names only the phone), so app_resolve_company is
rebuilt from app.db.tenancy.RESOLVER_KEYS (its allow-list is compiled in, see 0121).

Revision ID: 20261231_0129
Revises: 20261231_0128
"""
import importlib.util
import pathlib

import sqlalchemy as sa
from alembic import op

revision = "20261231_0129"
down_revision = "20261231_0128"
branch_labels = None
depends_on = None

DIGITS = r"regexp_replace(phone, '\D', '', 'g')"
E164 = f"CASE WHEN {DIGITS} ~ '^0[0-9]{{9}}$' THEN '254' || substr({DIGITS}, 2) ELSE NULLIF({DIGITS}, '') END"


def _fn_resolve() -> str:
    path = pathlib.Path(__file__).with_name("20261202_0091_m52_gate_fixes.py")
    spec = importlib.util.spec_from_file_location("m52_0091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._fn_resolve()


def upgrade() -> None:
    op.execute(f"ALTER TABLE sp_users ADD COLUMN IF NOT EXISTS phone_e164 varchar(20) GENERATED ALWAYS AS ({E164}) STORED")
    op.execute("ALTER TABLE sp_users ADD COLUMN IF NOT EXISTS connect_otp_hash varchar(64)")
    op.execute("ALTER TABLE sp_users ADD COLUMN IF NOT EXISTS connect_otp_expires_at timestamptz")
    op.execute("ALTER TABLE sp_users ADD COLUMN IF NOT EXISTS connect_otp_attempts integer NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE sp_users ADD COLUMN IF NOT EXISTS connect_deprovisioned_at timestamptz")
    op.execute("CREATE INDEX IF NOT EXISTS ix_sp_users_phone_e164 ON sp_users (phone_e164)")
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES ('sp_users', 'phone_e164') ON CONFLICT DO NOTHING"))
    op.execute(_fn_resolve())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("DELETE FROM m52_resolver_keys WHERE table_name = 'sp_users' AND column_name = 'phone_e164'"))
    op.execute("DROP INDEX IF EXISTS ix_sp_users_phone_e164")
    for c in ("connect_deprovisioned_at", "connect_otp_attempts", "connect_otp_expires_at", "connect_otp_hash", "phone_e164"):
        op.execute(f"ALTER TABLE sp_users DROP COLUMN IF EXISTS {c}")
