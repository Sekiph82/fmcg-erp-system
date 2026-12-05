"""M56.S04.T002: missed-call text-back (voice_textbacks, a tenant table), queue language / booking page / text overrides and the
agent's availability preset. voice_textbacks.phone_number becomes a public-resolver key (an inbound SMS reply finds its company).

Revision ID: 20261231_0136
Revises: 20261231_0135
"""
import importlib.util
import pathlib

import sqlalchemy as sa
from alembic import op

from app.db import tenancy as T

revision = "20261231_0136"
down_revision = "20261231_0135"
branch_labels = None
depends_on = None


def _fn_resolve() -> str:   # the 0091 definition, generated from app.db.tenancy.RESOLVER_KEYS as there
    path = pathlib.Path(__file__).with_name("20261202_0091_m52_gate_fixes.py")
    spec = importlib.util.spec_from_file_location("m52_0091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._fn_resolve()


def upgrade() -> None:
    op.execute("ALTER TABLE voice_queues ADD COLUMN IF NOT EXISTS language varchar(2) NOT NULL DEFAULT 'en' "
               "CHECK (language IN ('en', 'sw', 'tr'))")
    op.execute("ALTER TABLE voice_queues ADD COLUMN IF NOT EXISTS booking_page_id uuid REFERENCES booking_pages(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE voice_queues ADD COLUMN IF NOT EXISTS textback_templates jsonb NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE voice_agent_presence ADD COLUMN IF NOT EXISTS preset varchar(10) "
               "CHECK (preset IN ('AVAILABLE', 'IN_MEETING', 'DRIVING', 'AT_LUNCH', 'CUSTOM'))")
    op.execute("ALTER TABLE voice_agent_presence ADD COLUMN IF NOT EXISTS custom_text varchar(160)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS voice_textbacks (
            id uuid PRIMARY KEY,
            phone_number varchar(50) NOT NULL,
            callback_id uuid REFERENCES voice_callbacks(id) ON DELETE SET NULL,
            call_id uuid REFERENCES call_logs(id) ON DELETE SET NULL,
            queue_id uuid REFERENCES voice_queues(id) ON DELETE SET NULL,
            customer_id uuid REFERENCES customers(id) ON DELETE SET NULL,
            language varchar(2) NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'sw', 'tr')),
            preset varchar(10) NOT NULL DEFAULT 'AVAILABLE',
            body text NOT NULL,
            status varchar(20) NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING', 'SENT', 'FAILED', 'SKIPPED_OPTED_OUT', 'NOT_CONFIGURED')),
            missed_count integer NOT NULL DEFAULT 1,
            attempts integer NOT NULL DEFAULT 0,
            next_attempt_at timestamptz,
            provider varchar(16),
            provider_message_id varchar(64),
            cost varchar(32),
            error varchar(300),
            sent_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    for col in ("phone_number", "customer_id", "next_attempt_at"):
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_voice_textbacks_{col} ON voice_textbacks ({col})")
    bind = op.get_bind()
    T.apply_tenant_table(bind, "voice_textbacks", T.ensure_default_company(bind))
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES ('voice_textbacks', 'phone_number') ON CONFLICT DO NOTHING"))
    op.execute(_fn_resolve())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("DELETE FROM m52_resolver_keys WHERE table_name = 'voice_textbacks'"))
    T.forget_tenant_table(bind, "voice_textbacks")
    op.execute("DROP TABLE IF EXISTS voice_textbacks")
    for col in ("preset", "custom_text"):
        op.execute(f"ALTER TABLE voice_agent_presence DROP COLUMN IF EXISTS {col}")
    for col in ("language", "booking_page_id", "textback_templates"):
        op.execute(f"ALTER TABLE voice_queues DROP COLUMN IF EXISTS {col}")
