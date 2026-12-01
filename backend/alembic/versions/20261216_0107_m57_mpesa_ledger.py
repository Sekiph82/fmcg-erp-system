"""M57.S01.T006 (audit E9): one M-Pesa STK transaction ledger across the three payment paths.

integration_mpesa_transactions becomes the canonical ledger (one row per STK push, every channel). Payment links/integrations
already write it (channel `integration`). The sales-order (mpesa_transactions) and van-sales (van_mpesa_payments) paths keep their
channel tables (their workflows and history are unchanged: nothing is collapsed or deleted) and an AFTER trigger mirrors every
insert/update into the ledger in the same transaction, keyed by (channel, source_id). Existing rows are mirrored by the backfill.
A checkout id already used by another channel never blocks the payment: the mirror row is kept without it and flagged
(`error_message`), so the reconciliation view shows it.
"""
from alembic import op

revision = "20261216_0107"
down_revision = "20261215_0106"
branch_labels = None
depends_on = None

_SQL = """
ALTER TABLE integration_mpesa_transactions ADD COLUMN IF NOT EXISTS channel varchar(20) NOT NULL DEFAULT 'integration';
---
ALTER TABLE integration_mpesa_transactions ADD COLUMN IF NOT EXISTS source_id uuid;
---
CREATE UNIQUE INDEX IF NOT EXISTS uq_integration_mpesa_channel_source ON integration_mpesa_transactions (channel, source_id)
  WHERE source_id IS NOT NULL;
---
CREATE OR REPLACE FUNCTION mpesa_ledger_sync() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE
  ch text := TG_ARGV[0]; st text; entity uuid; ref text; checkout text; merchant text; receipt text; code int; descr text;
  initiator uuid;
BEGIN
  IF ch = 'sales_order' THEN
    st := upper(NEW.status::text); entity := NEW.so_id; checkout := NEW.mpesa_request_id; merchant := NULL;
    receipt := NEW.mpesa_reference; code := NEW.result_code; descr := NEW.result_description; initiator := NEW.initiated_by_id;
    ref := COALESCE((SELECT order_no FROM sales_orders WHERE id = NEW.so_id), NEW.so_id::text);
  ELSE
    st := upper(NEW.status); entity := NEW.txn_id; checkout := NEW.checkout_request_id; merchant := NEW.merchant_request_id;
    receipt := NEW.mpesa_receipt_no; descr := NEW.result_desc; initiator := NULL;
    code := CASE WHEN NEW.result_code ~ '^-?[0-9]+$' THEN NEW.result_code::int END;
    ref := COALESCE((SELECT txn_no FROM van_sales_txns WHERE id = NEW.txn_id), NEW.txn_id::text);
  END IF;
  st := CASE WHEN st = 'COMPLETED' THEN 'SUCCESS'
             WHEN st IN ('PENDING', 'SUCCESS', 'FAILED', 'CANCELLED', 'TIMEOUT', 'REVERSED') THEN st ELSE 'PENDING' END;
  BEGIN
    INSERT INTO integration_mpesa_transactions AS l (id, company_id, channel, source_id, phone_number, amount, currency,
        merchant_reference, checkout_request_id, merchant_request_id, mpesa_receipt_number, related_entity_type, related_entity_id,
        status, result_code, result_description, retry_count, initiated_by_id, created_at, updated_at)
    VALUES (uuid_generate_v4(), NEW.company_id, ch, NEW.id, NEW.phone_number, NEW.amount, 'KES', ref, checkout, merchant, receipt, ch,
            entity, st::integrations_mpesatxstatus, code, descr, 0, initiator, now(), now())
    ON CONFLICT (channel, source_id) WHERE source_id IS NOT NULL DO UPDATE SET
      phone_number = EXCLUDED.phone_number, amount = EXCLUDED.amount, checkout_request_id = EXCLUDED.checkout_request_id,
      merchant_request_id = EXCLUDED.merchant_request_id, mpesa_receipt_number = EXCLUDED.mpesa_receipt_number,
      status = EXCLUDED.status, result_code = EXCLUDED.result_code, result_description = EXCLUDED.result_description,
      error_message = NULL, updated_at = now();
  EXCEPTION WHEN unique_violation THEN   -- the checkout id is already in the ledger under another channel
    INSERT INTO integration_mpesa_transactions AS l (id, company_id, channel, source_id, phone_number, amount, currency,
        merchant_reference, merchant_request_id, mpesa_receipt_number, related_entity_type, related_entity_id, status, result_code,
        result_description, error_message, retry_count, initiated_by_id, created_at, updated_at)
    VALUES (uuid_generate_v4(), NEW.company_id, ch, NEW.id, NEW.phone_number, NEW.amount, 'KES', ref, merchant, receipt, ch, entity,
            st::integrations_mpesatxstatus, code, descr, 'duplicate_checkout_id: ' || checkout, 0, initiator, now(), now())
    ON CONFLICT (channel, source_id) WHERE source_id IS NOT NULL DO UPDATE SET
      status = EXCLUDED.status, mpesa_receipt_number = EXCLUDED.mpesa_receipt_number, result_code = EXCLUDED.result_code,
      result_description = EXCLUDED.result_description, error_message = EXCLUDED.error_message, updated_at = now();
  END;
  RETURN NULL;
END $f$;
---
DROP TRIGGER IF EXISTS trg_mpesa_ledger_sync ON mpesa_transactions;
---
CREATE TRIGGER trg_mpesa_ledger_sync AFTER INSERT OR UPDATE ON mpesa_transactions
  FOR EACH ROW EXECUTE FUNCTION mpesa_ledger_sync('sales_order');
---
DROP TRIGGER IF EXISTS trg_mpesa_ledger_sync ON van_mpesa_payments;
---
CREATE TRIGGER trg_mpesa_ledger_sync AFTER INSERT OR UPDATE ON van_mpesa_payments
  FOR EACH ROW EXECUTE FUNCTION mpesa_ledger_sync('van_sales');
---
UPDATE mpesa_transactions SET status = status;
---
UPDATE van_mpesa_payments SET status = status
"""


def upgrade() -> None:
    for stmt in _SQL.split("---"):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_mpesa_ledger_sync ON mpesa_transactions")
    op.execute("DROP TRIGGER IF EXISTS trg_mpesa_ledger_sync ON van_mpesa_payments")
    op.execute("DROP FUNCTION IF EXISTS mpesa_ledger_sync()")
    op.execute("DELETE FROM integration_mpesa_transactions WHERE channel <> 'integration'")
    op.execute("DROP INDEX IF EXISTS uq_integration_mpesa_channel_source")
    op.execute("ALTER TABLE integration_mpesa_transactions DROP COLUMN IF EXISTS source_id")
    op.execute("ALTER TABLE integration_mpesa_transactions DROP COLUMN IF EXISTS channel")
