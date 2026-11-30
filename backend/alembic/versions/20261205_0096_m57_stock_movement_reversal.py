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
    drop_column_under_company_triggers("stock_movements", "reversal_of_id")


def drop_column_under_company_triggers(table: str, column: str) -> None:
    """A database built fresh from the baseline (create_all of the current models) already had this column when 0090 created
    the per-table company-reference triggers, so tr_company_refs(_upd) name it. Drop the column's foreign keys, rebuild those
    two triggers exactly as 0090 does for the remaining keys, then drop the column (a no-op on step-by-step upgraded databases)."""
    import importlib.util
    from pathlib import Path

    bind = op.get_bind()
    for (name,) in bind.execute(sa.text(
            "SELECT k.conname FROM pg_constraint k JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = ANY(k.conkey) "
            "WHERE k.contype = 'f' AND k.conrelid = CAST(:t AS regclass) AND a.attname = :c"), {"t": table, "c": column}).all():
        op.execute(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"')
    named = bind.execute(sa.text(
        "SELECT count(*) FROM pg_trigger t WHERE t.tgrelid = CAST(:t AS regclass) AND t.tgname = 'tr_company_refs_upd' "
        "AND pg_get_triggerdef(t.oid) LIKE :c"), {"t": table, "c": f"%{column}%"}).scalar()
    if named:
        spec = importlib.util.spec_from_file_location("m52_0090", Path(__file__).with_name("20261202_0090_m52_tenancy_no_bypass.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        q = m.T.q
        for trg in ("tr_company_refs", "tr_company_refs_upd"):
            op.execute(f"DROP TRIGGER IF EXISTS {trg} ON {q(table)}")
        pairs = m._fk_pairs(bind, table)
        if pairs:
            args = ", ".join("'" + f"{c}:{r}" + "'" for c, r in pairs)
            op.execute(f"CREATE TRIGGER tr_company_refs BEFORE INSERT ON {q(table)} "
                       f"FOR EACH ROW EXECUTE FUNCTION app_check_company_refs({args})")
            cols = ["company_id"] + [c for c, _ in pairs]
            when = " OR ".join(f"OLD.{q(c)} IS DISTINCT FROM NEW.{q(c)}" for c in cols)
            op.execute(f"CREATE TRIGGER tr_company_refs_upd BEFORE UPDATE OF {', '.join(q(c) for c in cols)} ON {q(table)} "
                       f"FOR EACH ROW WHEN ({when}) EXECUTE FUNCTION app_check_company_refs({args})")
    if bind.execute(sa.text("SELECT to_regclass('m52_tenancy_log') IS NOT NULL")).scalar():
        # 0088 logged the baseline's unique key on this column for its own downgrade; that key goes away with the column
        bind.execute(sa.text("DELETE FROM m52_tenancy_log WHERE table_name = :t AND kind IN ('unique_constraint', 'unique_index') "
                             "AND definition ~ :c"), {"t": table, "c": rf"\m{column}\M"})
    op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}")
