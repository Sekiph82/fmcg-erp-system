"""Stripe refund company resolution (M60 INT-R019).

A Stripe charge.refunded event names the PaymentIntent (card_payments.confirmation_code), not the Checkout Session we issued, so on a
multi-company server it resolved to no company and was acknowledged as unknown. card_payments.confirmation_code becomes a public
resolver key (PaymentIntent ids are globally unique at Stripe) with an index for the lookup.

Downgrade removes the key from the allow-list table and the resolver function, and drops the index.

Revision ID: 20270127_0330
Revises: 20270127_0320
"""
import importlib.util
import pathlib

import sqlalchemy as sa
from alembic import op

revision = "20270127_0330"
down_revision = "20270127_0320"
branch_labels = None
depends_on = None

KEY = ("card_payments", "confirmation_code")


def _fn_resolve() -> str:   # the 0091 definition, generated from app.db.tenancy.RESOLVER_KEYS as there
    path = pathlib.Path(__file__).with_name("20261202_0091_m52_gate_fixes.py")
    spec = importlib.util.spec_from_file_location("m52_0091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._fn_resolve()


def upgrade() -> None:
    bind = op.get_bind()
    op.execute("CREATE INDEX IF NOT EXISTS ix_card_payments_confirmation_code ON card_payments (confirmation_code)")
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES (:t, :c) ON CONFLICT DO NOTHING"), {"t": KEY[0], "c": KEY[1]})
    op.execute(_fn_resolve())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("DELETE FROM m52_resolver_keys WHERE table_name = :t AND column_name = :c"), {"t": KEY[0], "c": KEY[1]})
    op.execute(_fn_resolve().replace(f"('{KEY[0]}', '{KEY[1]}'), ", "").replace(f", ('{KEY[0]}', '{KEY[1]}')", ""))
    op.execute("DROP INDEX IF EXISTS ix_card_payments_confirmation_code")
