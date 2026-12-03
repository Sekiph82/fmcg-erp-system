"""M57.S01.T020 (audit E4, E5, E6, E10). Nothing is collapsed or deleted; every link is kept by the database for every writer
(API, services, imports, scripts) and existing rows are backfilled.

E4 targets: field daily targets (daily_targets), commission targets (commission_targets) and CRM quotas (sales_quotas) stay the
capture stores of their modules; `sales_targets` is the one canonical target model (type + period + person/scope), one row per
store row, mirrored by triggers in the writer's transaction. The target reconciliation view reads it.
E5 trips: fleet_trips.delivery_trip_id (present, never filled) is filled: a fleet trip and a delivery trip with the same date and the
same vehicle plate are linked when the match is unique; either side may be created first; ambiguous or unmatched trips stay unlinked
and are listed by the trip reconciliation view.
E6 vehicles: every fleet vehicle is a CMMS asset (assets.fleet_vehicle_id, kept in step by a trigger); fleet maintenance records
carry the vehicle's asset (fleet_maintenance_records.asset_id), so CMMS cost analytics include vehicles.
E10 spare parts: every spare part is a stock item (material of type CONSUMABLE, code SP-<part_no>) in the company's maintenance store
(warehouse MAINT-STORE); the stock ledger owns the quantity: spare_parts.current_stock is a mirror of the ledger balance written by a
trigger on stocks and cannot be overwritten directly. Opening balances become ADJUSTMENT movements (reference SP-OPEN-<part_no>).
"""
from alembic import op

from app.db import tenancy as T

revision = "20261220_0111"
down_revision = "20261219_0110"
branch_labels = None
depends_on = None

TABLE = "sales_targets"

_SQL = r"""
CREATE OR REPLACE FUNCTION sales_target_sync() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE src text := TG_ARGV[0]; scope text; sref text; uid uuid; rep uuid; lbl text; ps date; pe date; metric text; val numeric;
        orders int; cur text;
BEGIN
  IF TG_OP = 'DELETE' THEN
    DELETE FROM sales_targets WHERE source = src AND source_id = OLD.id;
    RETURN NULL;
  END IF;
  IF src = 'field_daily' THEN
    scope := 'REP'; rep := NEW.rep_id; sref := NEW.rep_id::text; uid := (SELECT user_id FROM sales_reps WHERE id = NEW.rep_id);
    ps := NEW.target_date; pe := NEW.target_date; lbl := NEW.target_date::text; metric := 'AMOUNT'; val := NEW.target_amount;
    orders := NEW.target_orders; cur := NEW.currency;
  ELSIF src = 'commission' THEN
    scope := CASE NEW.applies_to WHEN 'SALES_REP' THEN 'REP' WHEN 'TEAM' THEN 'TEAM' ELSE NEW.applies_to END;
    sref := NEW.entity_id::text; lbl := NEW.period; metric := 'VALUE'; val := NEW.target_value;
    IF NEW.applies_to = 'SALES_REP' THEN uid := (SELECT id FROM users WHERE id = NEW.entity_id); END IF;
    IF NEW.period ~ '^[0-9]{4}-[0-9]{2}$' THEN
      ps := to_date(NEW.period || '-01', 'YYYY-MM-DD'); pe := (ps + interval '1 month - 1 day')::date;
    ELSIF NEW.period ~ '^[0-9]{4}-Q[1-4]$' THEN
      ps := make_date(left(NEW.period, 4)::int, (right(NEW.period, 1)::int - 1) * 3 + 1, 1); pe := (ps + interval '3 months - 1 day')::date;
    ELSIF NEW.period ~ '^[0-9]{4}$' THEN
      ps := make_date(NEW.period::int, 1, 1); pe := make_date(NEW.period::int, 12, 31);
    END IF;
  ELSE  -- crm_quota
    scope := NEW.scope_type; sref := NEW.scope_ref; lbl := NEW.period_type; ps := NEW.period_start; pe := NEW.period_end;
    metric := 'AMOUNT'; val := NEW.target_amount; cur := NEW.currency;
    IF NEW.scope_type = 'REP' AND NEW.scope_ref ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
      uid := (SELECT id FROM users WHERE id = NEW.scope_ref::uuid);
    END IF;
  END IF;
  INSERT INTO sales_targets AS t (id, company_id, source, source_id, scope_type, scope_ref, user_id, rep_id, period_label, period_start,
      period_end, metric, target_value, target_orders, currency, created_at, updated_at)
  VALUES (gen_random_uuid(), NEW.company_id, src, NEW.id, scope, sref, uid, rep, lbl, ps, pe, metric, val, orders, cur, now(), now())
  ON CONFLICT (source, source_id) DO UPDATE SET scope_type = EXCLUDED.scope_type, scope_ref = EXCLUDED.scope_ref,
    user_id = EXCLUDED.user_id, rep_id = EXCLUDED.rep_id, period_label = EXCLUDED.period_label, period_start = EXCLUDED.period_start,
    period_end = EXCLUDED.period_end, metric = EXCLUDED.metric, target_value = EXCLUDED.target_value,
    target_orders = EXCLUDED.target_orders, currency = EXCLUDED.currency, updated_at = now();
  RETURN NULL;
END $f$;
---
CREATE OR REPLACE FUNCTION fleet_norm_plate(p text) RETURNS text LANGUAGE sql IMMUTABLE AS $f$
  SELECT nullif(upper(regexp_replace(coalesce(p, ''), '[^A-Za-z0-9]', '', 'g')), '')
$f$;
---
CREATE OR REPLACE FUNCTION fleet_trip_link() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE plate text; hits uuid[];
BEGIN
  IF NEW.delivery_trip_id IS NULL THEN
    plate := fleet_norm_plate((SELECT plate_number FROM fleet_vehicles WHERE id = NEW.vehicle_id));
    hits := ARRAY(SELECT d.id FROM delivery_trips d WHERE d.trip_date = NEW.trip_date AND fleet_norm_plate(d.vehicle_plate) = plate
                  AND NOT EXISTS (SELECT 1 FROM fleet_trips f WHERE f.delivery_trip_id = d.id AND f.id <> NEW.id) LIMIT 2);
    IF cardinality(hits) = 1 THEN NEW.delivery_trip_id := hits[1]; END IF;
  END IF;
  RETURN NEW;
END $f$;
---
CREATE OR REPLACE FUNCTION delivery_trip_link() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE hits uuid[];
BEGIN
  IF EXISTS (SELECT 1 FROM fleet_trips WHERE delivery_trip_id = NEW.id) OR fleet_norm_plate(NEW.vehicle_plate) IS NULL THEN
    RETURN NULL;
  END IF;
  hits := ARRAY(SELECT f.id FROM fleet_trips f JOIN fleet_vehicles v ON v.id = f.vehicle_id
                WHERE f.delivery_trip_id IS NULL AND f.trip_date = NEW.trip_date
                  AND fleet_norm_plate(v.plate_number) = fleet_norm_plate(NEW.vehicle_plate) LIMIT 2);
  IF cardinality(hits) = 1 AND (SELECT count(*) FROM delivery_trips d WHERE d.trip_date = NEW.trip_date
        AND fleet_norm_plate(d.vehicle_plate) = fleet_norm_plate(NEW.vehicle_plate)) = 1 THEN
    UPDATE fleet_trips SET delivery_trip_id = NEW.id WHERE id = hits[1];
  END IF;
  RETURN NULL;
END $f$;
---
DROP TRIGGER IF EXISTS trg_fleet_trip_link ON fleet_trips;
---
CREATE TRIGGER trg_fleet_trip_link BEFORE INSERT OR UPDATE OF vehicle_id, trip_date, delivery_trip_id ON fleet_trips
  FOR EACH ROW EXECUTE FUNCTION fleet_trip_link();
---
DROP TRIGGER IF EXISTS trg_delivery_trip_link ON delivery_trips;
---
CREATE TRIGGER trg_delivery_trip_link AFTER INSERT OR UPDATE OF vehicle_plate, trip_date ON delivery_trips
  FOR EACH ROW EXECUTE FUNCTION delivery_trip_link();
---
ALTER TABLE assets ADD COLUMN IF NOT EXISTS fleet_vehicle_id uuid REFERENCES fleet_vehicles(id) ON DELETE SET NULL;
---
CREATE UNIQUE INDEX IF NOT EXISTS ux_assets_fleet_vehicle_id ON assets (fleet_vehicle_id) WHERE fleet_vehicle_id IS NOT NULL;
---
ALTER TABLE fleet_maintenance_records ADD COLUMN IF NOT EXISTS asset_id uuid REFERENCES assets(id) ON DELETE SET NULL;
---
CREATE INDEX IF NOT EXISTS ix_fleet_maintenance_records_asset_id ON fleet_maintenance_records (asset_id);
---
CREATE OR REPLACE FUNCTION fleet_vehicle_asset_sync() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE aid uuid; ano text := 'VEH-' || NEW.vehicle_code;
        st assetstatus := CASE NEW.status::text WHEN 'MAINTENANCE' THEN 'UNDER_MAINTENANCE' WHEN 'INACTIVE' THEN 'DECOMMISSIONED'
                                                ELSE 'ACTIVE' END::assetstatus;
        nm text := left(trim(both ' ' FROM coalesce(nullif(trim(both ' ' FROM coalesce(NEW.make, '') || ' ' || coalesce(NEW.model, '')), ''),
                                                   initcap(replace(NEW.vehicle_type::text, '_', ' '))) || ' ' || NEW.plate_number), 255);
BEGIN
  SELECT id INTO aid FROM assets WHERE fleet_vehicle_id = NEW.id;
  IF aid IS NULL THEN
    SELECT id INTO aid FROM assets WHERE asset_no = ano AND fleet_vehicle_id IS NULL;
  END IF;
  IF aid IS NULL THEN
    INSERT INTO assets (id, company_id, asset_no, name, asset_type, serial_no, manufacturer, model, install_date, location, status,
                        fleet_vehicle_id, notes, created_at, updated_at)
    VALUES (gen_random_uuid(), NEW.company_id, ano, nm, 'VEHICLE', NEW.plate_number, NEW.make, NEW.model, NEW.purchase_date, 'Fleet',
            st, NEW.id, 'CMMS asset of fleet vehicle ' || NEW.vehicle_code || ' (kept in step with the fleet register)', now(), now());
  ELSE
    UPDATE assets SET fleet_vehicle_id = NEW.id, name = nm, asset_type = 'VEHICLE', serial_no = NEW.plate_number,
           manufacturer = NEW.make, model = NEW.model, install_date = NEW.purchase_date, status = st, updated_at = now()
     WHERE id = aid;
  END IF;
  RETURN NULL;
END $f$;
---
DROP TRIGGER IF EXISTS trg_fleet_vehicle_asset ON fleet_vehicles;
---
CREATE TRIGGER trg_fleet_vehicle_asset AFTER INSERT OR UPDATE ON fleet_vehicles
  FOR EACH ROW EXECUTE FUNCTION fleet_vehicle_asset_sync();
---
CREATE OR REPLACE FUNCTION fleet_maintenance_asset() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
  NEW.asset_id := (SELECT id FROM assets WHERE fleet_vehicle_id = NEW.vehicle_id);
  RETURN NEW;
END $f$;
---
DROP TRIGGER IF EXISTS trg_fleet_maintenance_asset ON fleet_maintenance_records;
---
CREATE TRIGGER trg_fleet_maintenance_asset BEFORE INSERT OR UPDATE OF vehicle_id, asset_id ON fleet_maintenance_records
  FOR EACH ROW EXECUTE FUNCTION fleet_maintenance_asset();
---
CREATE OR REPLACE FUNCTION spare_stock_mirror() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE mid uuid := COALESCE(NEW.material_id, OLD.material_id);
BEGIN
  IF mid IS NULL OR NOT EXISTS (SELECT 1 FROM spare_parts WHERE material_id = mid) THEN
    RETURN NULL;
  END IF;
  UPDATE spare_parts sp SET current_stock = COALESCE((
      SELECT sum(s.quantity_on_hand) FROM stocks s JOIN warehouses w ON w.id = s.warehouse_id
       WHERE s.material_id = mid AND s.stock_type = 'MATERIAL' AND w.code = 'MAINT-STORE' AND w.company_id = sp.company_id), 0),
     updated_at = now()
   WHERE sp.material_id = mid;
  RETURN NULL;
END $f$;
---
DROP TRIGGER IF EXISTS trg_spare_stock_mirror ON stocks;
---
CREATE TRIGGER trg_spare_stock_mirror AFTER INSERT OR UPDATE OR DELETE ON stocks
  FOR EACH ROW EXECUTE FUNCTION spare_stock_mirror();
---
CREATE OR REPLACE FUNCTION spare_stock_guard() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
  IF NEW.current_stock IS DISTINCT FROM OLD.current_stock AND pg_trigger_depth() < 2 AND OLD.material_id IS NOT NULL THEN
    RAISE EXCEPTION 'spare_stock_is_ledger_owned: change the stock of spare part % with a stock movement in MAINT-STORE', OLD.part_no
      USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.material_id IS NOT NULL AND NEW.material_id IS DISTINCT FROM OLD.material_id THEN
    RAISE EXCEPTION 'spare_material_link_immutable: spare part % stays linked to its stock item', OLD.part_no
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $f$;
---
DROP TRIGGER IF EXISTS trg_spare_stock_guard ON spare_parts;
---
CREATE TRIGGER trg_spare_stock_guard BEFORE UPDATE ON spare_parts FOR EACH ROW EXECUTE FUNCTION spare_stock_guard()
"""

_SOURCES = {"daily_targets": "field_daily", "commission_targets": "commission", "sales_quotas": "crm_quota"}

# E10 backfill: one maintenance store per company, a stock item per spare part, the opening balance as a ledger movement.
_E10_BACKFILL = r"""
INSERT INTO warehouses (id, company_id, code, name, warehouse_type, is_active, created_at, updated_at)
SELECT gen_random_uuid(), c.id, 'MAINT-STORE', 'Maintenance store (spare parts)', 'RAW_MATERIAL', true, now(), now()
  FROM companies c
 WHERE EXISTS (SELECT 1 FROM spare_parts sp WHERE sp.company_id = c.id)
   AND NOT EXISTS (SELECT 1 FROM warehouses w WHERE w.code = 'MAINT-STORE' AND w.company_id = c.id);
---
INSERT INTO materials (id, company_id, code, name, material_type, uom, is_active, lead_time_days, minimum_order_qty, reorder_point,
                       created_at, updated_at)
SELECT gen_random_uuid(), sp.company_id, left('SP-' || sp.part_no, 50), left(sp.name, 255), 'CONSUMABLE',
       CASE WHEN upper(sp.unit) IN ('PCS','KG','G','L','ML','BOX','CARTON','PALLET') THEN upper(sp.unit) ELSE 'PCS' END::unitofmeasure,
       sp.is_active, COALESCE(sp.lead_time_days, 0), 0, COALESCE(sp.reorder_level, 0), now(), now()
  FROM spare_parts sp
 WHERE sp.material_id IS NULL
   AND NOT EXISTS (SELECT 1 FROM materials m WHERE m.code = left('SP-' || sp.part_no, 50) AND m.company_id = sp.company_id);
---
UPDATE spare_parts sp SET material_id = m.id FROM materials m
 WHERE sp.material_id IS NULL AND m.code = left('SP-' || sp.part_no, 50) AND m.company_id = sp.company_id;
---
INSERT INTO stock_movements (id, company_id, reference_number, movement_type, stock_type, movement_date, material_id,
                             destination_warehouse_id, quantity, unit_cost, total_cost, accounting_status, notes, created_at, updated_at)
SELECT gen_random_uuid(), sp.company_id, left('SP-OPEN-' || sp.part_no, 100), 'ADJUSTMENT', 'MATERIAL', current_date, sp.material_id,
       w.id, sp.current_stock, sp.unit_cost, sp.current_stock * sp.unit_cost, 'NOT_REQUIRED',
       'M57.S01.T020 opening balance of spare part ' || sp.part_no || ' moved into the stock ledger', now(), now()
  FROM spare_parts sp JOIN warehouses w ON w.code = 'MAINT-STORE' AND w.company_id = sp.company_id
 WHERE sp.current_stock > 0
   AND NOT EXISTS (SELECT 1 FROM stocks s WHERE s.material_id = sp.material_id AND s.warehouse_id = w.id);
---
INSERT INTO stocks (id, company_id, stock_type, warehouse_id, material_id, quantity_on_hand, quantity_reserved, quantity_available,
                    is_blocked, created_at, updated_at)
SELECT gen_random_uuid(), sp.company_id, 'MATERIAL', w.id, sp.material_id, sp.current_stock, 0, sp.current_stock, false, now(), now()
  FROM spare_parts sp JOIN warehouses w ON w.code = 'MAINT-STORE' AND w.company_id = sp.company_id
 WHERE sp.current_stock > 0
   AND NOT EXISTS (SELECT 1 FROM stocks s WHERE s.material_id = sp.material_id AND s.warehouse_id = w.id)
"""


def upgrade() -> None:
    from app.db.base import Base
    import app.models.sales_targets  # noqa: F401
    bind = op.get_bind()
    Base.metadata.tables[TABLE].create(bind=bind, checkfirst=True)
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    for stmt in _SQL.split("---"):
        op.execute(stmt)
    for table, src in _SOURCES.items():
        op.execute(f"DROP TRIGGER IF EXISTS trg_sales_target_sync ON {table}")
        op.execute(f"CREATE TRIGGER trg_sales_target_sync AFTER INSERT OR UPDATE OR DELETE ON {table} "
                   f"FOR EACH ROW EXECUTE FUNCTION sales_target_sync('{src}')")
        _fire(table, "trg_sales_target_sync")
    _fire("fleet_trips", "trg_fleet_trip_link", "SET trip_date = trip_date WHERE delivery_trip_id IS NULL")
    _fire("fleet_vehicles", "trg_fleet_vehicle_asset")
    _fire("fleet_maintenance_records", "trg_fleet_maintenance_asset", "SET vehicle_id = vehicle_id")
    for stmt in _E10_BACKFILL.split("---"):
        op.execute(stmt)


def _fire(table: str, trigger: str, update: str = "SET id = id") -> None:
    """Backfill: run one trigger once per existing row, without the table's other user triggers (sync capture, guards)."""
    op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
    op.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")
    op.execute(f"UPDATE {table} {update}")
    op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")


def downgrade() -> None:
    for table in _SOURCES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_sales_target_sync ON {table}")
    op.execute("DROP TRIGGER IF EXISTS trg_fleet_trip_link ON fleet_trips")
    op.execute("DROP TRIGGER IF EXISTS trg_delivery_trip_link ON delivery_trips")
    op.execute("DROP TRIGGER IF EXISTS trg_fleet_vehicle_asset ON fleet_vehicles")
    op.execute("DROP TRIGGER IF EXISTS trg_fleet_maintenance_asset ON fleet_maintenance_records")
    op.execute("DROP TRIGGER IF EXISTS trg_spare_stock_mirror ON stocks")
    op.execute("DROP TRIGGER IF EXISTS trg_spare_stock_guard ON spare_parts")
    for fn in ("sales_target_sync", "fleet_trip_link", "delivery_trip_link", "fleet_vehicle_asset_sync", "fleet_maintenance_asset",
               "spare_stock_mirror", "spare_stock_guard"):
        op.execute(f"DROP FUNCTION IF EXISTS {fn}()")
    op.execute("DROP FUNCTION IF EXISTS fleet_norm_plate(text)")
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
    op.execute("ALTER TABLE fleet_maintenance_records DROP COLUMN IF EXISTS asset_id")
    op.execute("DROP INDEX IF EXISTS ux_assets_fleet_vehicle_id")
    op.execute("ALTER TABLE assets DROP COLUMN IF EXISTS fleet_vehicle_id")
    # Kept on downgrade (data, not schema): fleet_trips.delivery_trip_id values, vehicle assets, spare-part stock items, the
    # MAINT-STORE warehouse and the opening movements; spare_parts.current_stock keeps the last mirrored value.
