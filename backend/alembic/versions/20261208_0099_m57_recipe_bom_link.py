"""M57.S01.T002 (audit E1): a recipe links the exact immutable BOM version it produces from; production orders snapshot it.

Additive only: recipes.bom_id and production_orders.bom_id (nullable, RESTRICT). A trigger copies the recipe's link into a
new production order when the writer did not set one, and refuses changing a snapshot once set. Existing rows keep NULL
(no link was ever recorded), nothing is switched or deleted."""
from alembic import op

revision = "20261208_0099"
down_revision = "20261207_0098"
branch_labels = None
depends_on = None

_TRIGGER = """
CREATE OR REPLACE FUNCTION production_orders_bom_snapshot() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.bom_id IS NULL THEN
      SELECT bom_id INTO NEW.bom_id FROM recipes WHERE id = NEW.recipe_id;
    END IF;
  ELSIF OLD.bom_id IS NOT NULL AND NEW.bom_id IS DISTINCT FROM OLD.bom_id THEN
    RAISE EXCEPTION 'production order % keeps the BOM version it was created with', OLD.id;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
---
DROP TRIGGER IF EXISTS trg_production_orders_bom_snapshot ON production_orders;
---
CREATE TRIGGER trg_production_orders_bom_snapshot BEFORE INSERT OR UPDATE OF bom_id ON production_orders
  FOR EACH ROW EXECUTE FUNCTION production_orders_bom_snapshot();
"""


def upgrade() -> None:
    for table in ("recipes", "production_orders"):
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS bom_id uuid")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS fk_{table}_bom_id")
        op.create_foreign_key(f"fk_{table}_bom_id", table, "advanced_boms", ["bom_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_recipes_bom_id", "recipes", ["bom_id"], if_not_exists=True)
    for stmt in _TRIGGER.split("---"):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_production_orders_bom_snapshot ON production_orders")
    op.execute("DROP FUNCTION IF EXISTS production_orders_bom_snapshot()")
    op.drop_index("ix_recipes_bom_id", table_name="recipes", if_exists=True)
    for table in ("production_orders", "recipes"):
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS bom_id")
