"""M60 G7b: finished-product release specifications for FormuLab and the lot QC status on stock balances.

product_release_spec (new feed entity, one record per specification line): the ERP's active FINISHED_GOODS QC template of a product
(qc_templates + qc_template_parameters + the test method): attribute, method, unit, min / max / target, critical flag. Captured by
triggers on the three source tables (a template that is deactivated or changed, a deleted line = tombstone).
stock_balance data gains qc_status = the QC status of the stock's lot (released | quarantine | rejected | pending; null without a lot);
a lot QC status change re-publishes the lot's stock rows.

Revision ID: 20270123_0281
Revises: 20270123_0280
"""
import sqlalchemy as sa
from alembic import op

revision = "20270123_0281"
down_revision = "20270123_0280"
branch_labels = None
depends_on = None

STOCK_FIELDS = ("id,stock_type,warehouse_id,location_id,product_id,material_id,lot_id,quantity_on_hand,quantity_reserved,"
                "quantity_available,is_blocked")

_FUNCS = r"""
CREATE OR REPLACE FUNCTION release_spec_data(pid uuid) RETURNS jsonb LANGUAGE sql STABLE AS $f$
  SELECT jsonb_build_object(
    'id', p.id, 'product_id', t.product_id, 'template_id', t.id, 'template_name', t.name,
    'attribute', p.parameter_name, 'parameter_type', p.parameter_type::text, 'unit', p.unit, 'target', p.target_value,
    'min', trim_scale(p.min_value)::text, 'max', trim_scale(p.max_value)::text, 'is_critical', p.is_critical,
    'method_code', m.method_code, 'method', m.name, 'method_reference', m.standard_reference, 'display_order', p.display_order)
  FROM qc_template_parameters p JOIN qc_templates t ON t.id = p.template_id LEFT JOIN qc_test_methods m ON m.id = p.test_method_id
  WHERE p.id = pid AND t.qc_type::text = 'FINISHED_GOODS' AND t.product_id IS NOT NULL AND t.is_active
$f$;
---
CREATE OR REPLACE FUNCTION release_spec_emit(pid uuid, cid uuid) RETURNS void LANGUAGE plpgsql AS $f$
DECLARE d jsonb; last_op text; last_data jsonb;
BEGIN
  d := release_spec_data(pid);
  SELECT op, data INTO last_op, last_data FROM sync_change_events
   WHERE entity = 'product_release_spec' AND record_id = pid ORDER BY id DESC LIMIT 1;
  IF d IS NULL THEN
    IF last_op = 'upsert' THEN
      INSERT INTO sync_change_events (company_id, entity, record_id, op) VALUES (cid, 'product_release_spec', pid, 'tombstone');
    END IF;
  ELSIF last_op IS DISTINCT FROM 'upsert' OR last_data IS DISTINCT FROM d THEN
    INSERT INTO sync_change_events (company_id, entity, record_id, op, data) VALUES (cid, 'product_release_spec', pid, 'upsert', d);
  END IF;
END $f$;
---
CREATE OR REPLACE FUNCTION release_spec_capture() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE r record;
BEGIN
  IF TG_TABLE_NAME = 'qc_template_parameters' THEN
    PERFORM release_spec_emit(CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END,
                              CASE WHEN TG_OP = 'DELETE' THEN OLD.company_id ELSE NEW.company_id END);
  ELSIF TG_TABLE_NAME = 'qc_templates' THEN
    FOR r IN SELECT id, company_id FROM qc_template_parameters WHERE template_id = NEW.id LOOP
      PERFORM release_spec_emit(r.id, r.company_id);
    END LOOP;
  ELSE
    FOR r IN SELECT id, company_id FROM qc_template_parameters WHERE test_method_id = NEW.id LOOP
      PERFORM release_spec_emit(r.id, r.company_id);
    END LOOP;
  END IF;
  RETURN NULL;
END $f$;
---
CREATE OR REPLACE FUNCTION sync_capture_stock() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE n jsonb; o jsonb;
BEGIN
  IF TG_OP <> 'DELETE' THEN
    n := sync_project(to_jsonb(NEW), TG_ARGV[1]) || jsonb_build_object('qc_status', (SELECT l.qc_status FROM lots l WHERE l.id = NEW.lot_id));
  END IF;
  IF TG_OP <> 'INSERT' THEN
    o := sync_project(to_jsonb(OLD), TG_ARGV[1]) || jsonb_build_object('qc_status', (SELECT l.qc_status FROM lots l WHERE l.id = OLD.lot_id));
  END IF;
  IF TG_OP = 'UPDATE' AND n = o THEN
    RETURN NULL;
  END IF;
  IF TG_OP = 'DELETE' THEN
    INSERT INTO sync_change_events (company_id, entity, record_id, op) VALUES (OLD.company_id, TG_ARGV[0], OLD.id, 'tombstone');
  ELSE
    INSERT INTO sync_change_events (company_id, entity, record_id, op, data) VALUES (NEW.company_id, TG_ARGV[0], NEW.id, 'upsert', n);
  END IF;
  RETURN NULL;
END $f$;
---
CREATE OR REPLACE FUNCTION lot_qc_to_stock_feed() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
  INSERT INTO sync_change_events (company_id, entity, record_id, op, data)
  SELECT s.company_id, 'stock_balance', s.id, 'upsert',
         sync_project(to_jsonb(s), 'FIELDS') || jsonb_build_object('qc_status', NEW.qc_status)
  FROM stocks s WHERE s.lot_id = NEW.id;
  RETURN NULL;
END $f$;
""".replace("FIELDS", STOCK_FIELDS)


def _fresh() -> bool:
    return not op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid "
        "WHERE t.tgrelid = 'stocks'::regclass AND p.proname = 'sync_capture_stock')")).scalar()


def upgrade() -> None:      # idempotent (the tenancy round trip re-runs upgrade bodies on an upgraded database)
    fresh = _fresh()
    for stmt in _FUNCS.split("---"):
        op.execute(stmt)
    op.execute("DROP TRIGGER IF EXISTS trg_sync_capture ON stocks")
    op.execute(f"CREATE TRIGGER trg_sync_capture AFTER INSERT OR UPDATE OR DELETE ON stocks "
               f"FOR EACH ROW EXECUTE FUNCTION sync_capture_stock('stock_balance', '{STOCK_FIELDS}')")
    op.execute("DROP TRIGGER IF EXISTS trg_lot_qc_stock_feed ON lots")
    op.execute("CREATE TRIGGER trg_lot_qc_stock_feed AFTER UPDATE OF qc_status ON lots FOR EACH ROW "
               "WHEN (OLD.qc_status IS DISTINCT FROM NEW.qc_status) EXECUTE FUNCTION lot_qc_to_stock_feed()")
    op.execute("DROP TRIGGER IF EXISTS trg_release_spec ON qc_template_parameters")
    op.execute("CREATE TRIGGER trg_release_spec AFTER INSERT OR UPDATE OR DELETE ON qc_template_parameters "
               "FOR EACH ROW EXECUTE FUNCTION release_spec_capture()")
    op.execute("DROP TRIGGER IF EXISTS trg_release_spec ON qc_templates")
    op.execute("CREATE TRIGGER trg_release_spec AFTER UPDATE OF name, qc_type, product_id, is_active ON qc_templates "
               "FOR EACH ROW EXECUTE FUNCTION release_spec_capture()")
    op.execute("DROP TRIGGER IF EXISTS trg_release_spec ON qc_test_methods")
    op.execute("CREATE TRIGGER trg_release_spec AFTER UPDATE OF name, method_code, standard_reference ON qc_test_methods "
               "FOR EACH ROW EXECUTE FUNCTION release_spec_capture()")
    if fresh:      # baseline: the existing finished-product specification lines and every stock row with its lot QC status
        op.execute("SELECT release_spec_emit(p.id, p.company_id) FROM qc_template_parameters p")
        op.execute(f"INSERT INTO sync_change_events (company_id, entity, record_id, op, data) "
                   f"SELECT s.company_id, 'stock_balance', s.id, 'upsert', sync_project(to_jsonb(s), '{STOCK_FIELDS}') || "
                   f"jsonb_build_object('qc_status', (SELECT l.qc_status FROM lots l WHERE l.id = s.lot_id)) FROM stocks s ORDER BY s.id")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_release_spec ON qc_test_methods")
    op.execute("DROP TRIGGER IF EXISTS trg_release_spec ON qc_templates")
    op.execute("DROP TRIGGER IF EXISTS trg_release_spec ON qc_template_parameters")
    op.execute("DROP TRIGGER IF EXISTS trg_lot_qc_stock_feed ON lots")
    op.execute("DROP TRIGGER IF EXISTS trg_sync_capture ON stocks")
    op.execute(f"CREATE TRIGGER trg_sync_capture AFTER INSERT OR UPDATE OR DELETE ON stocks "
               f"FOR EACH ROW EXECUTE FUNCTION sync_capture('stock_balance', '{STOCK_FIELDS}')")
    for fn in ("lot_qc_to_stock_feed()", "sync_capture_stock()", "release_spec_capture()", "release_spec_emit(uuid, uuid)",
               "release_spec_data(uuid)"):
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
    op.execute("DELETE FROM sync_change_events WHERE entity = 'product_release_spec'")
