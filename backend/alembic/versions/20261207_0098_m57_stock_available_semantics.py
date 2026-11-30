"""M57.S01.T016: one definition of available stock, enforced in the database for every writer.

physical = quantity_on_hand; reserved = quantity_reserved; quarantine = physical when the stock row is blocked or its lot is in
quarantine, else 0; available = max(physical - reserved - quarantine, 0) (contract v1 stock_balance). About 35 code paths wrote
quantity_available themselves (most as on_hand - reserved, ignoring blocks and lot quarantine; imports and seeds as on_hand). A
BEFORE INSERT/UPDATE trigger now computes it, a lot quarantine change recomputes its stock rows, and existing rows are recomputed."""
from alembic import op

revision = "20261207_0098"
down_revision = "20261206_0097"
branch_labels = None
depends_on = None

_STATEMENTS = [
    """
CREATE OR REPLACE FUNCTION stocks_available() RETURNS trigger AS $$
DECLARE q numeric;
BEGIN
  q := CASE WHEN NEW.is_blocked OR EXISTS (SELECT 1 FROM lots l WHERE l.id = NEW.lot_id AND l.is_quarantine)
            THEN NEW.quantity_on_hand ELSE 0 END;
  NEW.quantity_available := GREATEST(NEW.quantity_on_hand - COALESCE(NEW.quantity_reserved, 0) - q, 0);
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS trg_stocks_available ON stocks",   # replay-safe (m52 tenancy 0087 round trip)
    """CREATE TRIGGER trg_stocks_available BEFORE INSERT OR UPDATE ON stocks
  FOR EACH ROW EXECUTE FUNCTION stocks_available()""",
    """
CREATE OR REPLACE FUNCTION lots_quarantine_restock() RETURNS trigger AS $$
BEGIN
  UPDATE stocks SET quantity_on_hand = quantity_on_hand WHERE lot_id = NEW.id;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS trg_lots_quarantine_restock ON lots",
    """CREATE TRIGGER trg_lots_quarantine_restock AFTER UPDATE OF is_quarantine ON lots
  FOR EACH ROW WHEN (OLD.is_quarantine IS DISTINCT FROM NEW.is_quarantine) EXECUTE FUNCTION lots_quarantine_restock()""",
    "UPDATE stocks SET quantity_on_hand = quantity_on_hand",
]


def upgrade() -> None:
    for statement in _STATEMENTS:   # asyncpg runs one statement per call
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_lots_quarantine_restock ON lots")
    op.execute("DROP FUNCTION IF EXISTS lots_quarantine_restock()")
    op.execute("DROP TRIGGER IF EXISTS trg_stocks_available ON stocks")
    op.execute("DROP FUNCTION IF EXISTS stocks_available()")
