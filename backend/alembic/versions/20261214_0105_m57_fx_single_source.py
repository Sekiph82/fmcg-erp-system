"""M57.S01.T015 (audit E12): exchange_rates is the one effective-dated FX source.

- purchase_orders snapshot the rate they use: exchange_rate_id + exchange_rate_date. A foreign-currency order saved without a rate
  (NULL or the 1.0 default) takes the rate effective on its order date (trigger, every writer); a typed rate stays as a manual
  document rate and is linked only when it equals the effective rate.
- A rate referenced by a purchase order, landed-cost header/line or revaluation run cannot be changed or deleted any more
  (history); a correction is a new dated rate.
- The currency registry (currencies.exchange_rate) was a second, undated rate store: its non-default rates are migrated into
  exchange_rates (MANUAL, dated by the row's last change) when that currency has no rate there yet; the API now writes and reads
  the registry rate through exchange_rates."""
from alembic import op

revision = "20261214_0105"
down_revision = "20261213_0104"
branch_labels = None
depends_on = None

_SQL = """
ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS exchange_rate_id uuid REFERENCES exchange_rates(id) ON DELETE SET NULL;
---
ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS exchange_rate_date date;
---
CREATE OR REPLACE FUNCTION exchange_rate_in_use(rid uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT EXISTS (SELECT 1 FROM purchase_orders WHERE exchange_rate_id = rid)
      OR EXISTS (SELECT 1 FROM lc_headers WHERE exchange_rate_id = rid)
      OR EXISTS (SELECT 1 FROM lc_lines WHERE exchange_rate_id = rid)
      OR EXISTS (SELECT 1 FROM currency_revaluation_runs WHERE rate_id = rid)
$$;
---
CREATE OR REPLACE FUNCTION exchange_rates_history_guard() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'DELETE' OR (NEW.rate_to_kes, NEW.currency, NEW.rate_date) IS DISTINCT FROM (OLD.rate_to_kes, OLD.currency, OLD.rate_date) THEN
    IF exchange_rate_in_use(OLD.id) THEN
      RAISE EXCEPTION 'exchange rate % % of % is used by documents; record a new dated rate instead', OLD.currency, OLD.rate_to_kes, OLD.rate_date;
    END IF;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
---
DROP TRIGGER IF EXISTS trg_exchange_rates_history ON exchange_rates;
---
CREATE TRIGGER trg_exchange_rates_history BEFORE UPDATE OR DELETE ON exchange_rates
  FOR EACH ROW EXECUTE FUNCTION exchange_rates_history_guard();
---
CREATE OR REPLACE FUNCTION purchase_orders_fx_snapshot() RETURNS trigger AS $$
DECLARE
  base text;
  r record;
BEGIN
  SELECT upper(c.base_currency) INTO base FROM companies c WHERE c.id = NEW.company_id;
  base := COALESCE(base, 'KES');
  IF upper(NEW.currency) = base OR base <> 'KES' THEN   -- exchange_rates holds rates to KES
    NEW.exchange_rate_id := NULL; NEW.exchange_rate_date := NULL;
    RETURN NEW;
  END IF;
  SELECT id, rate_date, rate_to_kes INTO r FROM exchange_rates
   WHERE currency = upper(NEW.currency) AND rate_date <= NEW.order_date
   ORDER BY rate_date DESC LIMIT 1;
  IF NEW.exchange_rate IS NULL OR NEW.exchange_rate = 1 THEN
    IF FOUND THEN
      NEW.exchange_rate := r.rate_to_kes; NEW.exchange_rate_id := r.id; NEW.exchange_rate_date := r.rate_date;
    ELSE
      NEW.exchange_rate := COALESCE(NEW.exchange_rate, 1); NEW.exchange_rate_id := NULL; NEW.exchange_rate_date := NULL;
    END IF;
  ELSIF FOUND AND r.rate_to_kes = NEW.exchange_rate THEN
    NEW.exchange_rate_id := r.id; NEW.exchange_rate_date := r.rate_date;
  ELSE
    NEW.exchange_rate_id := NULL; NEW.exchange_rate_date := NULL;   -- a typed document rate
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
---
DROP TRIGGER IF EXISTS trg_purchase_orders_fx_snapshot ON purchase_orders;
---
CREATE TRIGGER trg_purchase_orders_fx_snapshot BEFORE INSERT OR UPDATE OF currency, order_date, exchange_rate, company_id
  ON purchase_orders FOR EACH ROW EXECUTE FUNCTION purchase_orders_fx_snapshot();
---
INSERT INTO exchange_rates (id, currency, rate_date, rate_to_kes, source, notes, created_at, updated_at)
SELECT uuid_generate_v4(), upper(c.code), COALESCE(c.updated_at, c.created_at, now())::date, c.exchange_rate, 'MANUAL',
       'Migrated from the currency registry (M57.S01.T015)', now(), now()
FROM currencies c
WHERE NOT c.is_base AND c.exchange_rate IS NOT NULL AND c.exchange_rate > 0 AND c.exchange_rate <> 1 AND upper(c.code) <> 'KES'
  AND NOT EXISTS (SELECT 1 FROM exchange_rates e WHERE e.currency = upper(c.code))
"""


def upgrade() -> None:
    for stmt in _SQL.split("---"):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_purchase_orders_fx_snapshot ON purchase_orders")
    op.execute("DROP FUNCTION IF EXISTS purchase_orders_fx_snapshot()")
    op.execute("DROP TRIGGER IF EXISTS trg_exchange_rates_history ON exchange_rates")
    op.execute("DROP FUNCTION IF EXISTS exchange_rates_history_guard()")
    op.execute("DROP FUNCTION IF EXISTS exchange_rate_in_use(uuid)")
    op.execute("ALTER TABLE purchase_orders DROP COLUMN IF EXISTS exchange_rate_date")
    # a fresh-baseline database names this FK column in its company-reference triggers (see 0096)
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("m57_0096", Path(__file__).with_name("20261205_0096_m57_stock_movement_reversal.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.drop_column_under_company_triggers("purchase_orders", "exchange_rate_id")
