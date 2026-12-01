"""M57.S01.T019 (audit E2 + E3).

E2: downtime was captured in five stores without a common key (downtime_logs, downtime_events, sf_downtime_logs,
downtime_intelligence, breakdown_records), so OEE and downtime reports each read a different subset. `downtime_records` is the one
canonical model: one row per source event, (source, source_id) unique, written by an AFTER INSERT/UPDATE/DELETE trigger on every
store in the writer's own transaction (every writer: API, services, imports, seeds). The stores keep their workflows, ids and history
(nothing is collapsed or deleted); existing rows are mirrored by the backfill. Readers (order OEE, production report, downtime by
machine) read the canonical table.

E3: exec_production_orders had no link to the planning/costing order ledger (production_orders). New column production_order_id
(FK, RESTRICT): backfilled from source_document_id when it names a production order, else from an equal order_no of the same company;
filled the same way for every new writer by a BEFORE trigger; once set it never changes and the product must match. Unlinked execution
orders stay (no data loss) and are listed by the reconciliation endpoint. Linking an execution order also links its shop-floor
downtime in the canonical table.
"""
from alembic import op

from app.db import tenancy as T

revision = "20261219_0110"
down_revision = "20261218_0109"
branch_labels = None
depends_on = None

TABLE = "downtime_records"

_SQL = r"""
ALTER TABLE exec_production_orders ADD COLUMN IF NOT EXISTS production_order_id uuid
  REFERENCES production_orders(id) ON DELETE RESTRICT;
---
CREATE INDEX IF NOT EXISTS ix_exec_production_orders_production_order_id ON exec_production_orders (production_order_id);
---
CREATE OR REPLACE FUNCTION exec_order_link() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE po_product uuid;
BEGIN
  IF TG_OP = 'UPDATE' AND OLD.production_order_id IS NOT NULL
     AND NEW.production_order_id IS DISTINCT FROM OLD.production_order_id THEN
    RAISE EXCEPTION 'exec_order_link_immutable: execution order % stays linked to production order %', OLD.id, OLD.production_order_id
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.production_order_id IS NULL AND NEW.source_document_id IS NOT NULL THEN
    SELECT id INTO NEW.production_order_id FROM production_orders
     WHERE id = NEW.source_document_id AND (NEW.product_id IS NULL OR product_id IS NULL OR product_id = NEW.product_id);
  END IF;
  IF NEW.production_order_id IS NOT NULL AND NEW.product_id IS NOT NULL THEN
    SELECT product_id INTO po_product FROM production_orders WHERE id = NEW.production_order_id;
    IF po_product IS NOT NULL AND po_product <> NEW.product_id THEN
      RAISE EXCEPTION 'exec_order_product_mismatch: execution order product differs from production order %', NEW.production_order_id
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END $f$;
---
DROP TRIGGER IF EXISTS trg_exec_order_link ON exec_production_orders;
---
CREATE TRIGGER trg_exec_order_link BEFORE INSERT OR UPDATE ON exec_production_orders
  FOR EACH ROW EXECUTE FUNCTION exec_order_link();
---
UPDATE exec_production_orders e SET production_order_id = p.id FROM production_orders p
 WHERE e.production_order_id IS NULL AND e.source_document_id = p.id
   AND (e.product_id IS NULL OR p.product_id IS NULL OR e.product_id = p.product_id);
---
UPDATE exec_production_orders e SET production_order_id = p.id FROM production_orders p
 WHERE e.production_order_id IS NULL AND e.order_no = p.order_no AND e.company_id = p.company_id
   AND (e.product_id IS NULL OR p.product_id IS NULL OR e.product_id = p.product_id);
---
CREATE OR REPLACE FUNCTION downtime_canonical_sync() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE
  src text := TG_ARGV[0]; po uuid; xpo uuid; wc uuid; asset uuid; mref text; lref text; st timestamptz;
  et timestamptz; dur numeric; cat text; rcode text; rsn text; lost numeric;
BEGIN
  IF TG_OP = 'DELETE' THEN
    DELETE FROM downtime_records WHERE source = src AND source_id = OLD.id;
    RETURN NULL;
  END IF;
  IF src = 'production_log' THEN
    po := NEW.production_order_id; mref := NEW.machine_id; st := NEW.start_time; et := NEW.end_time;
    dur := NEW.duration_minutes; cat := NEW.reason::text; rsn := NEW.notes;
  ELSIF src = 'work_center_event' THEN
    po := (SELECT production_order_id FROM work_orders WHERE id = NEW.work_order_id); wc := NEW.work_center_id;
    mref := NEW.machine_id; st := NEW.start_time; et := NEW.end_time; dur := NEW.duration_min; cat := NEW.category::text;
    rcode := NEW.reason_code; rsn := NEW.reason; lost := NEW.impact_units;
  ELSIF src = 'shop_floor' THEN
    xpo := NEW.production_order_id; po := (SELECT production_order_id FROM exec_production_orders WHERE id = xpo);
    mref := COALESCE(NEW.machine_name, NEW.machine_id::text); lref := NEW.line_id; st := COALESCE(NEW.start_time, NEW.created_at, now());
    et := NEW.end_time; dur := NEW.duration_minutes; cat := NEW.downtime_category; rsn := NEW.root_reason;
  ELSIF src = 'machine_intelligence' THEN
    po := COALESCE(NEW.production_order_id, (SELECT production_order_id FROM work_orders WHERE id = NEW.work_order_id));
    mref := (SELECT machine_code FROM machines WHERE id = NEW.machine_id); st := NEW.start_time; et := NEW.end_time;
    dur := NEW.duration_minutes; cat := NEW.downtime_class::text; rcode := NEW.reason_code; rsn := NEW.root_cause; lost := NEW.units_lost;
  ELSE  -- breakdown
    po := NEW.production_order_id; asset := NEW.asset_id; mref := (SELECT asset_no FROM assets WHERE id = NEW.asset_id);
    st := NEW.start_time; et := NEW.end_time; dur := NEW.downtime_minutes; cat := 'BREAKDOWN'; rcode := NEW.reason_code; rsn := NEW.reason;
  END IF;
  IF dur IS NULL AND et IS NOT NULL THEN
    dur := round((extract(epoch FROM (et - st)) / 60)::numeric, 2);
  END IF;
  INSERT INTO downtime_records AS d (id, company_id, source, source_id, production_order_id, exec_production_order_id, work_center_id,
      asset_id, machine_ref, line_ref, start_time, end_time, duration_minutes, category, reason_code, reason, units_lost, created_at,
      updated_at)
  VALUES (gen_random_uuid(), NEW.company_id, src, NEW.id, po, xpo, wc, asset, left(mref, 200), left(lref, 50), st, et, dur,
          left(cat, 60), rcode, rsn, lost, now(), now())
  ON CONFLICT (source, source_id) DO UPDATE SET
    production_order_id = EXCLUDED.production_order_id, exec_production_order_id = EXCLUDED.exec_production_order_id,
    work_center_id = EXCLUDED.work_center_id, asset_id = EXCLUDED.asset_id, machine_ref = EXCLUDED.machine_ref,
    line_ref = EXCLUDED.line_ref, start_time = EXCLUDED.start_time, end_time = EXCLUDED.end_time,
    duration_minutes = EXCLUDED.duration_minutes, category = EXCLUDED.category, reason_code = EXCLUDED.reason_code,
    reason = EXCLUDED.reason, units_lost = EXCLUDED.units_lost, updated_at = now();
  RETURN NULL;
END $f$;
---
CREATE OR REPLACE FUNCTION exec_order_downtime_relink() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
  UPDATE downtime_records SET production_order_id = NEW.production_order_id, updated_at = now()
   WHERE exec_production_order_id = NEW.id AND production_order_id IS DISTINCT FROM NEW.production_order_id;
  RETURN NULL;
END $f$;
---
DROP TRIGGER IF EXISTS trg_exec_order_downtime_relink ON exec_production_orders;
---
CREATE TRIGGER trg_exec_order_downtime_relink AFTER UPDATE OF production_order_id ON exec_production_orders
  FOR EACH ROW EXECUTE FUNCTION exec_order_downtime_relink()
"""

_SOURCES = {"downtime_logs": "production_log", "downtime_events": "work_center_event", "sf_downtime_logs": "shop_floor",
            "downtime_intelligence": "machine_intelligence", "breakdown_records": "breakdown"}


def upgrade() -> None:
    from app.db.base import Base
    import app.models.production  # noqa: F401
    bind = op.get_bind()
    Base.metadata.tables[TABLE].create(bind=bind, checkfirst=True)
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    for stmt in _SQL.split("---"):
        op.execute(stmt)
    for table, src in _SOURCES.items():
        op.execute(f"DROP TRIGGER IF EXISTS trg_downtime_canonical ON {table}")
        op.execute(f"CREATE TRIGGER trg_downtime_canonical AFTER INSERT OR UPDATE OR DELETE ON {table} "
                   f"FOR EACH ROW EXECUTE FUNCTION downtime_canonical_sync('{src}')")
        # backfill: fire the mirror once per existing row without touching the store's own columns or other triggers
        op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
        op.execute(f"ALTER TABLE {table} ENABLE TRIGGER trg_downtime_canonical")
        op.execute(f"UPDATE {table} SET id = id")
        op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")


def downgrade() -> None:
    for table in _SOURCES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_downtime_canonical ON {table}")
    op.execute("DROP TRIGGER IF EXISTS trg_exec_order_downtime_relink ON exec_production_orders")
    op.execute("DROP TRIGGER IF EXISTS trg_exec_order_link ON exec_production_orders")
    op.execute("DROP FUNCTION IF EXISTS downtime_canonical_sync()")
    op.execute("DROP FUNCTION IF EXISTS exec_order_downtime_relink()")
    op.execute("DROP FUNCTION IF EXISTS exec_order_link()")
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
    op.execute("DROP INDEX IF EXISTS ix_exec_production_orders_production_order_id")
    op.execute("ALTER TABLE exec_production_orders DROP COLUMN IF EXISTS production_order_id")
