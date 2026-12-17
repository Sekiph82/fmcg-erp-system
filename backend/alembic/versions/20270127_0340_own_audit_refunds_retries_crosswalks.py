"""Own audit of the integrator (M60.S04.T009) A03, A06 and A07.

- card_payments.reversed_amount: the amount already reversed after provider refunds. A second Stripe dashboard refund after a partial
  one reverses only what is new (it used to be ignored once the payment was REVERSED).
- integration_mpesa_transactions.previous_checkout_ids: the CheckoutRequestIDs of earlier STK pushes of a retried transaction, so a
  late callback of the first prompt still finds its transaction.
- ecosystem_crosswalks: the specialist-id key is unique per company (company_id, system, entity, external_id). The global key made a
  second company's link fail with an IntegrityError that also revealed the id existed in another company.

Downgrade drops both columns and restores the global key (it fails if two companies now link the same specialist id).

Revision ID: 20270127_0340
Revises: 20270127_0330
"""
from alembic import op

revision = "20270127_0340"
down_revision = "20270127_0330"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE card_payments ADD COLUMN IF NOT EXISTS reversed_amount NUMERIC(16, 2) NOT NULL DEFAULT '0'")
    # payments already reversed before this column: a partial provider reversal recorded its amount in the status text
    # ("Partly reversed at the provider (X of Y ..."); every other reversal was booked for the full amount
    op.execute(r"""UPDATE card_payments SET reversed_amount = COALESCE(
                     substring(status_description from 'Partly reversed at the provider \(([0-9]+(?:\.[0-9]+)?) of')::numeric, amount)
                   WHERE status = 'REVERSED'""")
    op.execute("ALTER TABLE integration_mpesa_transactions "
               "ADD COLUMN IF NOT EXISTS previous_checkout_ids VARCHAR(200)[] NOT NULL DEFAULT '{}'::varchar[]")
    op.execute("""
      DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conrelid = 'ecosystem_crosswalks'::regclass AND c.contype = 'u'
                       AND pg_get_constraintdef(c.oid) ILIKE '%(company_id, system, entity, external_id)%') THEN
          ALTER TABLE ecosystem_crosswalks DROP CONSTRAINT IF EXISTS uq_ecosystem_crosswalks_external;
          ALTER TABLE ecosystem_crosswalks ADD CONSTRAINT uq_ecosystem_crosswalks_external
            UNIQUE (company_id, system, entity, external_id);
        END IF;
      END $$;""")


def downgrade() -> None:
    op.execute("ALTER TABLE ecosystem_crosswalks DROP CONSTRAINT IF EXISTS uq_ecosystem_crosswalks_external")
    op.execute("ALTER TABLE ecosystem_crosswalks ADD CONSTRAINT uq_ecosystem_crosswalks_external UNIQUE (system, entity, external_id)")
    op.execute("ALTER TABLE integration_mpesa_transactions DROP COLUMN IF EXISTS previous_checkout_ids")
    op.execute("ALTER TABLE card_payments DROP COLUMN IF EXISTS reversed_amount")
