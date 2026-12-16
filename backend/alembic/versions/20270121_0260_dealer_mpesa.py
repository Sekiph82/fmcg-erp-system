"""Dealer M-Pesa (M60.G10b, owner decision 2026-12-16): per-dealer receiving number with encrypted Daraja credentials, one receipt ledger.

New tenant tables dealer_mpesa_accounts and dealer_mpesa_payments (row-level security through apply_tenant_table). dealer_orders gains
pay_code (the short account number), paid_amount and payment_status; new dealer orders are paid by M-Pesa. The callback token hash of
an account becomes a public-resolver key (Safaricom's callbacks carry no session).

Revision ID: 20270121_0260
Revises: 20270123_0281
"""
import importlib.util
import pathlib

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270121_0260"
down_revision = "20270123_0281"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
TABLES = ("dealer_mpesa_accounts", "dealer_mpesa_payments")
KEY = ("dealer_mpesa_accounts", "callback_token_hash")


def _fn_resolve() -> str:   # the 0091 definition, generated from app.db.tenancy.RESOLVER_KEYS as there
    path = pathlib.Path(__file__).with_name("20261202_0091_m52_gate_fixes.py")
    spec = importlib.util.spec_from_file_location("m52_0091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._fn_resolve()


def _base(*cols):
    return [sa.Column("id", UUID, primary_key=True), *cols,
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)]


def _fk(name, target, ondelete, nullable=False):
    return sa.Column(name, UUID, sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def upgrade() -> None:
    op.create_table("dealer_mpesa_accounts", *_base(
        _fk("distributor_id", "distributors.id", "CASCADE"),
        sa.Column("kind", sa.String(10), nullable=False), sa.Column("shortcode", sa.String(20), nullable=False),
        sa.Column("till_number", sa.String(20)), sa.Column("account_rule", sa.String(20), nullable=False, server_default="order_code"),
        sa.Column("environment", sa.String(12), nullable=False, server_default="sandbox"),
        sa.Column("callback_token_hash", sa.String(64), nullable=False), sa.Column("credentials_enc", sa.Text),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("c2b_registered_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("distributor_id", name="uq_dealer_mpesa_account_dealer"),
        sa.UniqueConstraint("callback_token_hash", name="uq_dealer_mpesa_account_token"),
        sa.CheckConstraint("kind IN ('till','paybill')", name="ck_dealer_mpesa_kind"),
        sa.CheckConstraint("account_rule IN ('order_code','retailer_code')", name="ck_dealer_mpesa_rule"),
        sa.CheckConstraint("environment IN ('sandbox','production')", name="ck_dealer_mpesa_env")))

    op.create_table("dealer_mpesa_payments", *_base(
        _fk("distributor_id", "distributors.id", "CASCADE", True),
        sa.Column("direction", sa.String(10), nullable=False, server_default="in"), sa.Column("channel", sa.String(5), nullable=False),
        _fk("order_id", "dealer_orders.id", "SET NULL", True), _fk("customer_id", "customers.id", "SET NULL", True),
        sa.Column("phone", sa.String(30)), sa.Column("amount_requested", sa.Numeric(14, 2)), sa.Column("amount_paid", sa.Numeric(14, 2)),
        sa.Column("applied_amount", sa.Numeric(14, 2), nullable=False, server_default="0"), sa.Column("allocations", sa.Text),
        sa.Column("checkout_request_id", sa.String(100)), sa.Column("merchant_request_id", sa.String(100)),
        sa.Column("receipt_number", sa.String(30)), sa.Column("bill_ref", sa.String(100)),
        sa.Column("status", sa.String(12), nullable=False, server_default="PENDING"),
        sa.Column("match_status", sa.String(12), nullable=False, server_default="NONE"),
        sa.Column("review_status", sa.String(10), nullable=False, server_default="NONE"), sa.Column("review_note", sa.String(300)),
        sa.Column("result_code", sa.Integer), sa.Column("result_desc", sa.String(300)),
        sa.Column("paid_at", sa.DateTime(timezone=True)), sa.Column("created_by", sa.String(200)),
        sa.UniqueConstraint("checkout_request_id", name="uq_dealer_mpesa_checkout"),
        sa.CheckConstraint("direction IN ('in','upstream')", name="ck_dealer_mpesa_direction"),
        sa.CheckConstraint("channel IN ('stk','c2b')", name="ck_dealer_mpesa_channel"),
        sa.CheckConstraint("status IN ('PENDING','SUCCESS','FAILED','CANCELLED','TIMEOUT')", name="ck_dealer_mpesa_status"),
        sa.CheckConstraint("match_status IN ('NONE','MATCHED','PARTIAL','OVERPAID','UNMATCHED','RESOLVED')", name="ck_dealer_mpesa_match"),
        sa.CheckConstraint("review_status IN ('NONE','OPEN','RESOLVED')", name="ck_dealer_mpesa_review")))
    op.create_index("ix_dealer_mpesa_payments_distributor_id", "dealer_mpesa_payments", ["distributor_id"])
    op.create_index("ix_dealer_mpesa_payments_order_id", "dealer_mpesa_payments", ["order_id"])
    op.create_index("ix_dealer_mpesa_payments_review", "dealer_mpesa_payments", ["review_status"], postgresql_where=sa.text("review_status = 'OPEN'"))

    op.add_column("dealer_orders", sa.Column("pay_code", sa.String(12)))
    op.add_column("dealer_orders", sa.Column("paid_amount", sa.Numeric(16, 2), nullable=False, server_default="0"))
    op.add_column("dealer_orders", sa.Column("payment_status", sa.String(10), nullable=False, server_default="UNPAID"))
    op.alter_column("dealer_orders", "payment_method", server_default="mpesa")
    op.execute("UPDATE dealer_orders SET pay_code = upper(substr(md5(id::text), 1, 8)) WHERE pay_code IS NULL")
    op.execute("ALTER TABLE dealer_orders DROP CONSTRAINT IF EXISTS ck_dealer_order_payment_status")   # re-runnable (the tenancy migration test stamps back and upgrades again)
    op.execute("ALTER TABLE dealer_orders ADD CONSTRAINT ck_dealer_order_payment_status CHECK (payment_status IN ('UNPAID','PARTIAL','PAID','OVERPAID'))")

    bind = op.get_bind()
    company = T.ensure_default_company(bind)
    for t in TABLES:
        T.apply_tenant_table(bind, t, company)
    op.create_index("uq_dealer_mpesa_receipt", "dealer_mpesa_payments", ["company_id", "receipt_number"], unique=True,
                    postgresql_where=sa.text("receipt_number IS NOT NULL"))
    op.create_index("uq_dealer_orders_company_pay_code", "dealer_orders", ["company_id", "pay_code"], unique=True,
                    postgresql_where=sa.text("pay_code IS NOT NULL"))
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES (:t, :c) ON CONFLICT DO NOTHING"), {"t": KEY[0], "c": KEY[1]})
    op.execute(_fn_resolve())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("DELETE FROM m52_resolver_keys WHERE table_name = :t"), {"t": KEY[0]})
    for t in reversed(TABLES):
        T.forget_tenant_table(bind, t)
        op.execute(f"DROP TABLE IF EXISTS {t}")
    op.drop_index("uq_dealer_orders_company_pay_code", table_name="dealer_orders")
    op.execute("ALTER TABLE dealer_orders DROP CONSTRAINT IF EXISTS ck_dealer_order_payment_status")
    op.alter_column("dealer_orders", "payment_method", server_default="cash")
    for c in ("payment_status", "paid_amount", "pay_code"):
        op.drop_column("dealer_orders", c)
