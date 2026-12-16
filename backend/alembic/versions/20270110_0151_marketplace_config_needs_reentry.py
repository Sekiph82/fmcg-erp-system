"""Marketplace connector configs: secrets live in the encrypted provider-credentials store, never in config_json (M60 INT-002).

Before, a secret typed into a connector config was replaced by "***" and the real value was lost. Every installation whose
config_json holds a masked value ("***") gets {"credentials": {"needs_reentry": true}} and the masked keys are removed, so the
console shows "needs re-entry" until the secret is entered under Integrations > Provider keys. Idempotent.

Revision ID: 20270110_0151
Revises: 20270110_0150
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "20270110_0151"
down_revision = "20270110_0150"
branch_labels = None
depends_on = None


def _clean(cfg: dict) -> tuple[dict, bool]:
    hit = False
    out = {}
    for k, v in cfg.items():
        if v == "***":
            hit = True
        elif isinstance(v, dict):
            sub, h = _clean(v)
            hit = hit or h
            out[k] = sub
        else:
            out[k] = v
    return out, hit


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.exec_driver_sql(
        "SELECT id, config_json FROM integration_plugin_installations WHERE config_json LIKE '%***%'").fetchall()
    for row_id, raw in rows:
        try:
            cfg = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(cfg, dict):
            continue
        cleaned, hit = _clean(cfg)
        if not hit:
            continue
        creds = dict(cleaned.get("credentials") or {})
        creds["needs_reentry"] = True
        cleaned["credentials"] = creds
        bind.execute(sa.text("UPDATE integration_plugin_installations SET config_json = :c WHERE id = :i"),
                     {"c": json.dumps(cleaned), "i": row_id})


def downgrade() -> None:
    """Lost secrets cannot be restored."""
