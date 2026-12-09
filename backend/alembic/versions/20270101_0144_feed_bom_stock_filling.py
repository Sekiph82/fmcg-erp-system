"""Contract 1.6.0 (PackLab PL-0508): feed entities bom, bom_line, lot, stock_balance and filling_target.

Same capture as 20261215_0106 (one sync_capture trigger per source table, baseline upsert per existing row). Published projections
only: no costs (standard/raw/packaging cost, unit/extended cost), no notes. bom_line is its own record linked by bom_id; a deleted
line is a tombstone. stock_balance is on hand per warehouse/location/lot of a product or material (stock is changed only through the
ERP movement commands); lot carries the lot code, dates and quarantine flag. filling_target is the ERP fill profile of a product
(bom_conversion_profiles: fill volume + unit, tolerance %, density, linked packaging BOM).

Revision ID: 20270101_0144
Revises: 20261231_0143
"""
import sqlalchemy as sa
from alembic import op

revision = "20270101_0144"
down_revision = "20261231_0143"
branch_labels = None
depends_on = None

# Keep in step with services/ecosystem_feed.py FEED_ENTITIES.
SOURCES = {
    "advanced_boms": ("bom", "id,bom_code,bom_name,bom_type,product_id,base_qty,base_uom,expected_process_yield_pct,version_no,"
                             "revision_no,is_default,lifecycle,effective_from,effective_to"),
    "advanced_bom_lines": ("bom_line", "id,bom_id,line_no,component_type,item_type,item_id,item_code,child_bom_id,required_qty,"
                                       "required_uom,basis_type,wastage_pct,process_loss_pct,is_optional,critical_component"),
    "lots": ("lot", "id,lot_number,batch_number,manufacture_date,expiry_date,is_quarantine,product_id,material_id,supplier_id"),
    "stocks": ("stock_balance", "id,stock_type,warehouse_id,location_id,product_id,material_id,lot_id,quantity_on_hand,"
                                "quantity_reserved,quantity_available,is_blocked"),
    "bom_conversion_profiles": ("filling_target", "id,profile_code,profile_name,version_no,effective_from,effective_to,"
                                                  "source_product_id,target_product_id,standard_fill_volume,fill_volume_uom,"
                                                  "fill_tolerance_pct,density_g_per_ml,linked_packaging_bom_id,is_active"),
}


def upgrade() -> None:
    bind = op.get_bind()
    for table, (entity, fields) in SOURCES.items():
        bind.execute(sa.text(
            f"INSERT INTO sync_change_events (company_id, entity, record_id, op, data) "
            f"SELECT t.company_id, :e, t.id, "
            f"CASE WHEN COALESCE((p.j->>'is_active')::boolean, true) THEN 'upsert' ELSE 'tombstone' END, "
            f"CASE WHEN COALESCE((p.j->>'is_active')::boolean, true) THEN p.j END "
            f"FROM {table} t CROSS JOIN LATERAL (SELECT sync_project(to_jsonb(t), :f) AS j) p "
            f"WHERE NOT EXISTS (SELECT 1 FROM sync_change_events e WHERE e.record_id = t.id) ORDER BY t.id"),
            {"e": entity, "f": fields})
        op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {table}")
        op.execute(f"CREATE TRIGGER trg_sync_capture AFTER INSERT OR UPDATE OR DELETE ON {table} "
                   f"FOR EACH ROW EXECUTE FUNCTION sync_capture('{entity}', '{fields}')")


def downgrade() -> None:
    for table, (entity, _f) in SOURCES.items():
        op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {table}")
        op.execute(f"DELETE FROM sync_change_events WHERE entity = '{entity}'")
