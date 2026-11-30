"""M57.S01.T014 (audit X3): supplier-item prices keep an effective-dated revision history with UoM, MOQ and currency.

supplier_item_prices stays the current row every reader uses. New: uom (backfilled from the material's unit), changed_by, and
supplier_item_price_revisions, written by a trigger for every writer whenever a commercial field changes (price, currency, UoM,
MOQ, pack size, validity). Revisions are immutable: no UPDATE, and DELETE only when the parent price row is purged by a master
hard delete (foreign-key cascade). Existing rows get revision 1 (their current values): nothing is lost or switched."""
from alembic import op

from app.db import tenancy as T

revision = "20261209_0100"
down_revision = "20261208_0099"
branch_labels = None
depends_on = None

_SQL = """
ALTER TABLE supplier_item_prices ADD COLUMN IF NOT EXISTS uom varchar(20);
---
ALTER TABLE supplier_item_prices ADD COLUMN IF NOT EXISTS changed_by uuid REFERENCES users(id) ON DELETE SET NULL;
---
UPDATE supplier_item_prices p SET uom = m.uom::text FROM materials m WHERE m.id = p.material_id AND p.uom IS NULL;
---
CREATE TABLE IF NOT EXISTS supplier_item_price_revisions (
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
  price_id uuid NOT NULL REFERENCES supplier_item_prices(id) ON DELETE CASCADE,
  revision_no integer NOT NULL,
  supplier_id uuid NOT NULL,
  material_id uuid NOT NULL,
  unit_price numeric(14,4) NOT NULL,
  currency varchar(10) NOT NULL,
  uom varchar(20),
  moq numeric(14,3) NOT NULL,
  pack_size numeric(14,3),
  valid_from date,
  valid_to date,
  changed_by uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT uq_sip_revision_no UNIQUE (price_id, revision_no)
);
---
CREATE INDEX IF NOT EXISTS ix_sip_revisions_supplier_material ON supplier_item_price_revisions (supplier_id, material_id, valid_from);
---
CREATE OR REPLACE FUNCTION supplier_item_price_revise() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND (NEW.unit_price, NEW.currency, NEW.uom, NEW.moq, NEW.pack_size, NEW.valid_from, NEW.valid_to)
       IS NOT DISTINCT FROM (OLD.unit_price, OLD.currency, OLD.uom, OLD.moq, OLD.pack_size, OLD.valid_from, OLD.valid_to) THEN
    RETURN NEW;
  END IF;
  INSERT INTO supplier_item_price_revisions (id, company_id, price_id, revision_no, supplier_id, material_id, unit_price, currency, uom,
                                             moq, pack_size, valid_from, valid_to, changed_by)
  VALUES (uuid_generate_v4(), NEW.company_id, NEW.id, COALESCE((SELECT max(revision_no) FROM supplier_item_price_revisions WHERE price_id = NEW.id), 0) + 1,
          NEW.supplier_id, NEW.material_id, NEW.unit_price, NEW.currency, NEW.uom, NEW.moq, NEW.pack_size, NEW.valid_from,
          NEW.valid_to, NEW.changed_by);
  RETURN NEW;
END $$ LANGUAGE plpgsql;
---
DROP TRIGGER IF EXISTS trg_supplier_item_price_revise ON supplier_item_prices;
---
CREATE TRIGGER trg_supplier_item_price_revise AFTER INSERT OR UPDATE ON supplier_item_prices
  FOR EACH ROW EXECUTE FUNCTION supplier_item_price_revise();
---
CREATE OR REPLACE FUNCTION supplier_item_price_revisions_immutable() RETURNS trigger AS $$
BEGIN
  -- depth 1 = a statement against this table; deeper = the foreign-key cascade of a purged price row
  IF TG_OP = 'UPDATE' OR pg_trigger_depth() <= 1 THEN
    RAISE EXCEPTION 'supplier_item_price_revisions is an immutable price history';
  END IF;
  RETURN OLD;
END $$ LANGUAGE plpgsql;
---
DROP TRIGGER IF EXISTS trg_sip_revisions_immutable ON supplier_item_price_revisions;
---
CREATE TRIGGER trg_sip_revisions_immutable BEFORE UPDATE OR DELETE ON supplier_item_price_revisions
  FOR EACH ROW EXECUTE FUNCTION supplier_item_price_revisions_immutable();
---
INSERT INTO supplier_item_price_revisions (id, company_id, price_id, revision_no, supplier_id, material_id, unit_price, currency, uom,
                                           moq, pack_size, valid_from, valid_to, created_at)
SELECT uuid_generate_v4(), p.company_id, p.id, 1, p.supplier_id, p.material_id, p.unit_price, p.currency, p.uom, p.moq, p.pack_size, p.valid_from, p.valid_to,
       COALESCE(p.updated_at, p.created_at, now())
FROM supplier_item_prices p
WHERE NOT EXISTS (SELECT 1 FROM supplier_item_price_revisions r WHERE r.price_id = p.id)
"""


def upgrade() -> None:
    bind = op.get_bind()
    stmts = _SQL.split("---")
    for stmt in stmts[:5]:      # columns, backfill, table, index
        op.execute(stmt)
    # the history belongs to the price's company (row-level security like every tenant table)
    T.apply_tenant_table(bind, "supplier_item_price_revisions", T.ensure_default_company(bind))
    T.convert_uniques(bind, "supplier_item_price_revisions")
    for stmt in stmts[5:]:      # triggers, revision 1 of existing rows
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_supplier_item_price_revise ON supplier_item_prices")
    op.execute("DROP FUNCTION IF EXISTS supplier_item_price_revise()")
    T.forget_tenant_table(op.get_bind(), "supplier_item_price_revisions")
    op.execute("DROP TABLE IF EXISTS supplier_item_price_revisions")
    op.execute("DROP FUNCTION IF EXISTS supplier_item_price_revisions_immutable()")
    op.execute("ALTER TABLE supplier_item_prices DROP COLUMN IF EXISTS changed_by")
    op.execute("ALTER TABLE supplier_item_prices DROP COLUMN IF EXISTS uom")
