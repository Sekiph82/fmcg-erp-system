"""M56.S04.T001: Instagram comment-to-DM automations (social_automations) and their send log (social_dm_log), both tenant tables;
social_automations.link_slug becomes a public-resolver key (tracked link redirect) and app_resolve_company is rebuilt with it.

Revision ID: 20261231_0135
Revises: 20261231_0134
"""
import importlib.util
import pathlib

import sqlalchemy as sa
from alembic import op

from app.db import tenancy as T

revision = "20261231_0135"
down_revision = "20261231_0134"
branch_labels = None
depends_on = None

TABLES = ("social_automations", "social_dm_log")
STATUSES = ("PENDING", "SENT", "FAILED", "SKIPPED_RATE_LIMIT", "SKIPPED_DAILY_CAP", "SKIPPED_TOO_OLD", "SKIPPED_OPTED_OUT",
            "SKIPPED_PAUSED")


def _fn_resolve() -> str:   # the 0091 definition, generated from app.db.tenancy.RESOLVER_KEYS as there
    path = pathlib.Path(__file__).with_name("20261202_0091_m52_gate_fixes.py")
    spec = importlib.util.spec_from_file_location("m52_0091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._fn_resolve()


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS social_automations (
            id uuid PRIMARY KEY,
            channel_id uuid NOT NULL REFERENCES social_channels(id) ON DELETE CASCADE,
            name varchar(120) NOT NULL,
            media_ids json NOT NULL DEFAULT '[]',
            keywords json NOT NULL DEFAULT '[]',
            whole_word boolean NOT NULL DEFAULT true,
            message text NOT NULL,
            link_url varchar(500),
            link_slug varchar(24) NOT NULL UNIQUE,
            clicks integer NOT NULL DEFAULT 0,
            daily_cap integer NOT NULL DEFAULT 200 CHECK (daily_cap BETWEEN 1 AND 5000),
            status varchar(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'PENDING_APPROVAL', 'LIVE', 'PAUSED')),
            approval_id uuid,
            created_by varchar(100) NOT NULL,
            approved_by varchar(100),
            approved_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_social_automations_channel_id ON social_automations (channel_id)")
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS social_dm_log (
            id uuid PRIMARY KEY,
            automation_id uuid NOT NULL REFERENCES social_automations(id) ON DELETE CASCADE,
            comment_id varchar(120) NOT NULL,
            media_id varchar(120),
            commenter_id varchar(120),
            commenter_name varchar(200),
            comment_text text,
            commented_at timestamptz NOT NULL,
            matched_keyword varchar(120),
            status varchar(20) NOT NULL DEFAULT 'PENDING' CHECK (status IN ({statuses})),
            attempts integer NOT NULL DEFAULT 0,
            requeues integer NOT NULL DEFAULT 0,
            next_attempt_at timestamptz,
            error varchar(300),
            message_id varchar(120),
            sent_at timestamptz,
            clicks integer NOT NULL DEFAULT 0,
            lead_id uuid,
            created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_social_dm_log_automation_id ON social_dm_log (automation_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_social_dm_log_next_attempt_at ON social_dm_log (next_attempt_at)")
    bind = op.get_bind()
    company = T.ensure_default_company(bind)
    for t in TABLES:
        T.apply_tenant_table(bind, t, company)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_social_dm_log_comment ON social_dm_log (company_id, automation_id, comment_id)")
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES ('social_automations', 'link_slug') ON CONFLICT DO NOTHING"))
    op.execute(_fn_resolve())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("DELETE FROM m52_resolver_keys WHERE table_name = 'social_automations'"))
    for t in reversed(TABLES):
        T.forget_tenant_table(bind, t)
        op.execute(f"DROP TABLE IF EXISTS {t}")
