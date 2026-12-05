"""M56.S06.T002: voice flows (versioned, approved), outbound AI campaigns with contacts, an idempotent attempt ledger and a DNC
list; voice AI sessions can follow a flow. All tenant tables (company_id + FORCE RLS). voice_campaign_attempts.id becomes a
public-resolver key: the voice-agent worker reports a dial result and opens the answered call by attempt id.

Revision ID: 20261231_0139
Revises: 20261231_0138
"""
import importlib.util
import pathlib

import sqlalchemy as sa
from alembic import op

from app.db import tenancy as T

revision = "20261231_0139"
down_revision = "20261231_0138"
branch_labels = None
depends_on = None

TABLES = ("voice_ai_flows", "voice_dnc", "voice_campaigns", "voice_campaign_contacts", "voice_campaign_attempts")
KEY = ("voice_campaign_attempts", "id")


def _fn_resolve() -> str:   # the 0091 definition, generated from app.db.tenancy.RESOLVER_KEYS as there
    path = pathlib.Path(__file__).with_name("20261202_0091_m52_gate_fixes.py")
    spec = importlib.util.spec_from_file_location("m52_0091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._fn_resolve()


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS voice_ai_flows (
            id uuid PRIMARY KEY,
            key varchar(60) NOT NULL,
            version integer NOT NULL,
            purpose varchar(20) NOT NULL,
            spec jsonb NOT NULL,
            status varchar(10) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'APPROVED', 'RETIRED')),
            created_by uuid REFERENCES users(id) ON DELETE SET NULL,
            approved_by uuid REFERENCES users(id) ON DELETE SET NULL,
            approved_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (key, version))""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS voice_dnc (
            id uuid PRIMARY KEY,
            phone varchar(20) NOT NULL UNIQUE,
            reason varchar(200),
            added_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS voice_campaigns (
            id uuid PRIMARY KEY,
            name varchar(120) NOT NULL,
            flow_id uuid NOT NULL REFERENCES voice_ai_flows(id),
            queue_id uuid REFERENCES voice_queues(id) ON DELETE SET NULL,
            language varchar(2) NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'sw', 'tr')),
            status varchar(10) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'RUNNING', 'PAUSED', 'DONE')),
            consent_basis varchar(300) NOT NULL,
            window_start smallint NOT NULL DEFAULT 8,
            window_end smallint NOT NULL DEFAULT 19,
            days varchar(7) NOT NULL DEFAULT '012345',          -- Python weekdays: Monday=0 .. Sunday=6 (off by default)
            holidays jsonb NOT NULL DEFAULT '[]',
            max_attempts smallint NOT NULL DEFAULT 3,
            retry_minutes integer NOT NULL DEFAULT 120,
            max_concurrent smallint NOT NULL DEFAULT 2,
            created_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS voice_campaign_contacts (
            id uuid PRIMARY KEY,
            campaign_id uuid NOT NULL REFERENCES voice_campaigns(id) ON DELETE CASCADE,
            phone varchar(20) NOT NULL,
            customer_id uuid REFERENCES customers(id) ON DELETE SET NULL,
            crm_record_id uuid REFERENCES crm_records(id) ON DELETE SET NULL,
            dunning_case_id uuid REFERENCES dunning_cases(id) ON DELETE SET NULL,
            state varchar(10) NOT NULL DEFAULT 'PENDING'
                CHECK (state IN ('PENDING', 'DIALING', 'IN_CALL', 'DONE', 'DNC', 'EXHAUSTED')),
            attempts smallint NOT NULL DEFAULT 0,
            next_attempt_at timestamptz,
            outcome varchar(20),
            result jsonb NOT NULL DEFAULT '{}',
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (campaign_id, phone))""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_voice_campaign_contacts_due ON voice_campaign_contacts (campaign_id, state, next_attempt_at)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS voice_campaign_attempts (
            id uuid PRIMARY KEY,
            campaign_id uuid NOT NULL REFERENCES voice_campaigns(id) ON DELETE CASCADE,
            contact_id uuid NOT NULL REFERENCES voice_campaign_contacts(id) ON DELETE CASCADE,
            status varchar(12) NOT NULL DEFAULT 'QUEUED'
                CHECK (status IN ('QUEUED', 'DIALING', 'ANSWERED', 'NO_ANSWER', 'BUSY', 'VOICEMAIL', 'FAILED', 'COMPLETED')),
            provider_ref varchar(120),
            error varchar(300),
            session_id uuid REFERENCES voice_ai_sessions(id) ON DELETE SET NULL,
            dialed_at timestamptz,
            answered_at timestamptz,
            ended_at timestamptz,
            wrapup_draft text,
            wrapup_confirmed_by uuid REFERENCES users(id) ON DELETE SET NULL,
            wrapup_confirmed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_voice_campaign_attempts_c ON voice_campaign_attempts (campaign_id, status)")
    op.execute("ALTER TABLE voice_ai_sessions ADD COLUMN IF NOT EXISTS flow_id uuid REFERENCES voice_ai_flows(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE voice_ai_sessions ADD COLUMN IF NOT EXISTS flow_state jsonb")
    op.execute("ALTER TABLE voice_ai_sessions ADD COLUMN IF NOT EXISTS attempt_id uuid REFERENCES voice_campaign_attempts(id) ON DELETE SET NULL")
    bind = op.get_bind()
    company = T.ensure_default_company(bind)
    for t in TABLES:
        T.apply_tenant_table(bind, t, company)
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES (:t, :c) ON CONFLICT DO NOTHING"), {"t": KEY[0], "c": KEY[1]})
    op.execute(_fn_resolve())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("DELETE FROM m52_resolver_keys WHERE table_name = :t AND column_name = :c"), {"t": KEY[0], "c": KEY[1]})
    for col in ("attempt_id", "flow_state", "flow_id"):
        op.execute(f"ALTER TABLE voice_ai_sessions DROP COLUMN IF EXISTS {col}")
    for t in reversed(TABLES):
        T.forget_tenant_table(bind, t)
        op.execute(f"DROP TABLE IF EXISTS {t}")
