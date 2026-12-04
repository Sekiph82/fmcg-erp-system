"""M53.S01.T003: portal_users.connect_deprovisioned_at (partner CONNECT account closed while the person or account is not active),
and app_resolve_company rebuilt with the current resolver keys: its allow-list is compiled into the function (migration 0091), so the
keys added later only in m52_resolver_keys (ecosystem_artifacts.id in 0104, portal_users.phone_e164 in 0120) never resolved.

Revision ID: 20261230_0121
Revises: 20261229_0120
"""
import importlib.util
import pathlib

from alembic import op

revision = "20261230_0121"
down_revision = "20261229_0120"
branch_labels = None
depends_on = None


def _fn_resolve() -> str:   # the 0091 definition, generated from app.db.tenancy.RESOLVER_KEYS as there
    path = pathlib.Path(__file__).with_name("20261202_0091_m52_gate_fixes.py")
    spec = importlib.util.spec_from_file_location("m52_0091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._fn_resolve()


def upgrade() -> None:
    op.execute("ALTER TABLE portal_users ADD COLUMN IF NOT EXISTS connect_deprovisioned_at timestamptz")
    op.execute(_fn_resolve())


def downgrade() -> None:
    op.execute("ALTER TABLE portal_users DROP COLUMN IF EXISTS connect_deprovisioned_at")
