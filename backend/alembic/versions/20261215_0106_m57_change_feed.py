"""M57.S03.T001: commit-ordered per-company change feed for the contract entities.

sync_change_events is written by one AFTER trigger per source table in the writer's own transaction (every writer: ORM, bulk SQL,
scripts), so an event exists exactly when its change commits. Only a whitelisted projection is published (no bank, M-Pesa, tax or
contact data, no costs or selling prices). is_active = false or a DELETE is a tombstone; a material is a `packaging_item` while its
type is PACKAGING (a type change tombstones the old entity). Existing rows get one upsert each (unsequenced; the feed's sequencer
numbers them like any other committed change). sync_snapshots holds the consistent snapshots handed to clients. Tenant tables.
"""
import sqlalchemy as sa
from alembic import op

from app.db import tenancy as T

revision = "20261215_0106"
down_revision = "20261214_0105"
branch_labels = None
depends_on = None

# source table -> (entity, published columns). Keep in step with services/ecosystem_feed.py FEED_ENTITIES.
SOURCES = {
    "products": ("product", "id,sku,barcode,name,description,category,uom,units_per_carton,weight_kg,shelf_life_days,is_active"),
    "materials": ("material", "id,code,name,description,material_type,uom,weight_kg,minimum_order_qty,lead_time_days,supplier_id,"
                              "is_active"),
    "suppliers": ("supplier", "id,code,name,city,country,lead_time_days,is_preferred,supplier_category,qualification_status,"
                              "risk_level,approved_from,approved_until,is_active"),
    "supplier_item_prices": ("supplier_price", "id,supplier_id,material_id,unit_price,currency,uom,moq,pack_size,lead_time_days,"
                                               "priority,valid_from,valid_to,is_active"),
    "warehouses": ("warehouse", "id,code,name,warehouse_type,city,country,is_active"),
    "exchange_rates": ("fx_rate", "id,currency,rate_date,rate_to_kes,source"),
}

_FUNCS = """
CREATE OR REPLACE FUNCTION sync_project(j jsonb, fields text) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $f$
  SELECT COALESCE(jsonb_object_agg(key, value), '{}'::jsonb) FROM jsonb_each(j) WHERE key = ANY(string_to_array(fields, ','))
$f$;
---
CREATE OR REPLACE FUNCTION sync_entity(base text, j jsonb) RETURNS text LANGUAGE sql IMMUTABLE AS $f$
  SELECT CASE WHEN base = 'material' AND j->>'material_type' = 'PACKAGING' THEN 'packaging_item' ELSE base END
$f$;
---
CREATE OR REPLACE FUNCTION sync_capture() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE
  n jsonb; o jsonb; e_new text; e_old text; live_new boolean; live_old boolean;
BEGIN
  IF TG_OP <> 'DELETE' THEN
    n := sync_project(to_jsonb(NEW), TG_ARGV[1]); e_new := sync_entity(TG_ARGV[0], n);
    live_new := COALESCE((n->>'is_active')::boolean, true);
  END IF;
  IF TG_OP <> 'INSERT' THEN
    o := sync_project(to_jsonb(OLD), TG_ARGV[1]); e_old := sync_entity(TG_ARGV[0], o);
    live_old := COALESCE((o->>'is_active')::boolean, true);
  END IF;
  IF TG_OP = 'UPDATE' AND (n = o OR (NOT live_new AND NOT live_old AND e_new = e_old)) THEN
    RETURN NULL;   -- nothing published changed (or a dead record stays dead)
  END IF;
  IF TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND e_old <> e_new AND live_old) THEN
    INSERT INTO sync_change_events (company_id, entity, record_id, op)
    VALUES (OLD.company_id, e_old, OLD.id, 'tombstone');
  END IF;
  IF TG_OP <> 'DELETE' THEN
    INSERT INTO sync_change_events (company_id, entity, record_id, op, data)
    VALUES (NEW.company_id, e_new, NEW.id, CASE WHEN live_new THEN 'upsert' ELSE 'tombstone' END, CASE WHEN live_new THEN n END);
  END IF;
  RETURN NULL;
END $f$;
"""


def upgrade() -> None:
    from app.db.base import Base
    import app.models.ecosystem_sync  # noqa: F401
    bind = op.get_bind()
    company = T.ensure_default_company(bind)
    for table in ("sync_change_events", "sync_snapshots"):
        Base.metadata.tables[table].create(bind=bind, checkfirst=True)
        T.apply_tenant_table(bind, table, company)
        T.convert_uniques(bind, table)
        # derived data: removing a company removes its feed (RESTRICT would block deleting a company whose rows were deleted)
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {table}_company_id_fkey")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {table}_company_id_fkey FOREIGN KEY (company_id) "
                   f"REFERENCES companies(id) ON DELETE CASCADE")
    for stmt in _FUNCS.split("---"):
        op.execute(stmt)
    for table, (entity, fields) in SOURCES.items():
        bind.execute(sa.text(
            f"INSERT INTO sync_change_events (company_id, entity, record_id, op, data) "
            f"SELECT t.company_id, sync_entity(:e, p.j), t.id, "
            f"CASE WHEN COALESCE((p.j->>'is_active')::boolean, true) THEN 'upsert' ELSE 'tombstone' END, "
            f"CASE WHEN COALESCE((p.j->>'is_active')::boolean, true) THEN p.j END "
            f"FROM {table} t CROSS JOIN LATERAL (SELECT sync_project(to_jsonb(t), :f) AS j) p "
            # replay-safe (M57.S01.T019 finding: the m52 tenancy stamp/upgrade replay added a second upsert per record)
            f"WHERE NOT EXISTS (SELECT 1 FROM sync_change_events e WHERE e.record_id = t.id) ORDER BY t.id"),
            {"e": entity, "f": fields})
        op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {table}")
        op.execute(f"CREATE TRIGGER trg_sync_capture AFTER INSERT OR UPDATE OR DELETE ON {table} "
                   f"FOR EACH ROW EXECUTE FUNCTION sync_capture('{entity}', '{fields}')")


def downgrade() -> None:
    bind = op.get_bind()
    for table in SOURCES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {table}")
    for fn in ("sync_capture()", "sync_entity(text, jsonb)", "sync_project(jsonb, text)"):
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
    for table in ("sync_snapshots", "sync_change_events"):
        T.forget_tenant_table(bind, table)
        op.execute(f"DROP TABLE IF EXISTS {table}")
