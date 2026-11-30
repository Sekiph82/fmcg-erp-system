"""M57.S01.T009 (audit E11): the stock movement ledger is immutable; a mistaken movement is undone by a reversal movement.

Adds stock_movements.reversal_of_id (unique: a movement is reversed at most once) and a trigger that refuses DELETE and any change
of the quantity-bearing columns. Reference number and notes stay editable (PATCH /inventory/movements/{id})."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261205_0096"
down_revision = "20261204_0095"
branch_labels = None
depends_on = None

_GUARD = """
CREATE OR REPLACE FUNCTION stock_movements_immutable() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'stock_movements is an immutable ledger: post a reversal movement instead of deleting %', OLD.id;
  END IF;
  IF (NEW.quantity, NEW.movement_type, NEW.stock_type, NEW.product_id, NEW.material_id, NEW.lot_id,
      NEW.source_warehouse_id, NEW.destination_warehouse_id, NEW.movement_date, NEW.reversal_of_id)
     IS DISTINCT FROM
     (OLD.quantity, OLD.movement_type, OLD.stock_type, OLD.product_id, OLD.material_id, OLD.lot_id,
      OLD.source_warehouse_id, OLD.destination_warehouse_id, OLD.movement_date, OLD.reversal_of_id) THEN
    RAISE EXCEPTION 'stock_movements is an immutable ledger: quantity, item, lot, warehouses and date of % cannot change', OLD.id;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
---
CREATE TRIGGER trg_stock_movements_immutable BEFORE UPDATE OR DELETE ON stock_movements
  FOR EACH ROW EXECUTE FUNCTION stock_movements_immutable();
"""


def upgrade() -> None:
    # idempotent: the tenancy round-trip test (m52 t017) replays this migration on a database that went down to 0087 and back
    op.execute("ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS reversal_of_id uuid")
    op.execute("ALTER TABLE stock_movements DROP CONSTRAINT IF EXISTS fk_stock_movements_reversal_of_id")
    op.create_foreign_key("fk_stock_movements_reversal_of_id", "stock_movements", "stock_movements",
                          ["reversal_of_id"], ["id"], ondelete="RESTRICT")
    op.execute("ALTER TABLE stock_movements DROP CONSTRAINT IF EXISTS uq_stock_movements_reversal_of_id")
    op.execute("DROP INDEX IF EXISTS uq_stock_movements_reversal_of_id")
    op.create_unique_constraint("uq_stock_movements_reversal_of_id", "stock_movements", ["reversal_of_id"])
    op.execute("DROP TRIGGER IF EXISTS trg_stock_movements_immutable ON stock_movements")
    for statement in _GUARD.split("---"):   # asyncpg runs one statement per call
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_stock_movements_immutable ON stock_movements")
    op.execute("DROP FUNCTION IF EXISTS stock_movements_immutable()")
    op.execute("ALTER TABLE stock_movements DROP CONSTRAINT IF EXISTS uq_stock_movements_reversal_of_id")
    op.execute("DROP INDEX IF EXISTS uq_stock_movements_reversal_of_id")
    op.execute("ALTER TABLE stock_movements DROP CONSTRAINT IF EXISTS fk_stock_movements_reversal_of_id")
    op.execute("ALTER TABLE stock_movements DROP COLUMN IF EXISTS reversal_of_id")
