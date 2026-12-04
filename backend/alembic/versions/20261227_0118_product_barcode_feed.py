"""Contract 1.4.0: feed entity product_barcode (GS1 product config: GTIN + barcode symbology) and symbologies UPC_A / ITF14.

Revision ID: 20261227_0118
Revises: 20261226_0117
"""
import sqlalchemy as sa
from alembic import op

revision = "20261227_0118"
down_revision = "20261226_0117"
branch_labels = None
depends_on = None

TABLE, ENTITY = "product_gs1_configs", "product_barcode"
FIELDS = "id,product_id,gtin,barcode_type,packaging_level,carton_gtin,pallet_gtin,is_active"


def upgrade() -> None:
    with op.get_context().autocommit_block():   # ALTER TYPE ... ADD VALUE: outside the migration transaction
        op.execute("ALTER TYPE barcodetype ADD VALUE IF NOT EXISTS 'UPC_A'")
        op.execute("ALTER TYPE barcodetype ADD VALUE IF NOT EXISTS 'ITF14'")
    op.get_bind().execute(sa.text(
        f"INSERT INTO sync_change_events (company_id, entity, record_id, op, data) "
        f"SELECT t.company_id, :e, t.id, CASE WHEN t.is_active THEN 'upsert' ELSE 'tombstone' END, "
        f"CASE WHEN t.is_active THEN sync_project(to_jsonb(t), :f) END FROM {TABLE} t "
        f"WHERE NOT EXISTS (SELECT 1 FROM sync_change_events e WHERE e.record_id = t.id) ORDER BY t.id"), {"e": ENTITY, "f": FIELDS})
    op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {TABLE}")
    op.execute(f"CREATE TRIGGER trg_sync_capture AFTER INSERT OR UPDATE OR DELETE ON {TABLE} "
               f"FOR EACH ROW EXECUTE FUNCTION sync_capture('{ENTITY}', '{FIELDS}')")


def downgrade() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {TABLE}")   # enum values stay (Postgres cannot drop them)
