"""M56.S06.T001: voice AI agent sessions (voice_ai_sessions, a tenant table) and the dialled number (DID) a voice queue answers
on, with an opt-in for the AI agent. voice_queues.did and voice_ai_sessions.id become public-resolver keys: the voice-agent
worker's internal calls find their company from the DID at call start and from the session id afterwards.

Revision ID: 20261231_0138
Revises: 20261231_0137
"""
import importlib.util
import pathlib

import sqlalchemy as sa
from alembic import op

from app.db import tenancy as T

revision = "20261231_0138"
down_revision = "20261231_0137"
branch_labels = None
depends_on = None

KEYS = (("voice_queues", "did"), ("voice_ai_sessions", "id"))


def _fn_resolve() -> str:   # the 0091 definition, generated from app.db.tenancy.RESOLVER_KEYS as there
    path = pathlib.Path(__file__).with_name("20261202_0091_m52_gate_fixes.py")
    spec = importlib.util.spec_from_file_location("m52_0091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._fn_resolve()


def upgrade() -> None:
    op.execute("ALTER TABLE voice_queues ADD COLUMN IF NOT EXISTS did varchar(20)")
    op.execute("ALTER TABLE voice_queues ADD COLUMN IF NOT EXISTS ai_agent boolean NOT NULL DEFAULT false")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_voice_queues_did ON voice_queues (did) WHERE did IS NOT NULL")
    op.execute("""
        CREATE TABLE IF NOT EXISTS voice_ai_sessions (
            id uuid PRIMARY KEY,
            room varchar(120) NOT NULL,
            queue_id uuid REFERENCES voice_queues(id) ON DELETE SET NULL,
            call_id uuid REFERENCES call_logs(id) ON DELETE SET NULL,
            chat_session_id uuid REFERENCES crm_chat_sessions(id) ON DELETE SET NULL,
            caller varchar(20) NOT NULL,
            language varchar(2) NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'sw', 'tr')),
            consent boolean,
            status varchar(12) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'TRANSFERRED', 'ENDED', 'ABANDONED')),
            turns integer NOT NULL DEFAULT 0,
            started_at timestamptz NOT NULL,
            last_turn_at timestamptz NOT NULL,
            ended_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_voice_ai_sessions_room ON voice_ai_sessions (room)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_voice_ai_sessions_status ON voice_ai_sessions (status, last_turn_at)")
    bind = op.get_bind()
    T.apply_tenant_table(bind, "voice_ai_sessions", T.ensure_default_company(bind))
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        for t, c in KEYS:
            bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES (:t, :c) ON CONFLICT DO NOTHING"), {"t": t, "c": c})
    op.execute(_fn_resolve())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        for t, c in KEYS:
            bind.execute(sa.text("DELETE FROM m52_resolver_keys WHERE table_name = :t AND column_name = :c"), {"t": t, "c": c})
    T.forget_tenant_table(bind, "voice_ai_sessions")
    op.execute("DROP TABLE IF EXISTS voice_ai_sessions")
    op.execute("DROP INDEX IF EXISTS ux_voice_queues_did")
    for col in ("did", "ai_agent"):
        op.execute(f"ALTER TABLE voice_queues DROP COLUMN IF EXISTS {col}")
