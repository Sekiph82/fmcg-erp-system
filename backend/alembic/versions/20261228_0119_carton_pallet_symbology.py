"""Contract 1.5.0: symbology of the carton and pallet GTINs on the GS1 product config, published in product_barcode.

Revision ID: 20261228_0119
Revises: 20261227_0118
"""
from alembic import op

revision = "20261228_0119"
down_revision = "20261227_0118"
branch_labels = None
depends_on = None

TABLE, ENTITY = "product_gs1_configs", "product_barcode"
OLD = "id,product_id,gtin,barcode_type,packaging_level,carton_gtin,pallet_gtin,is_active"
NEW = OLD + ",carton_barcode_type,pallet_barcode_type"


def _trigger(fields: str) -> None:
    op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {TABLE}")
    op.execute(f"CREATE TRIGGER trg_sync_capture AFTER INSERT OR UPDATE OR DELETE ON {TABLE} "
               f"FOR EACH ROW EXECUTE FUNCTION sync_capture('{ENTITY}', '{fields}')")


def upgrade() -> None:
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS carton_barcode_type barcodetype")
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS pallet_barcode_type barcodetype")
    _trigger(NEW)


def downgrade() -> None:
    _trigger(OLD)
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS pallet_barcode_type")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS carton_barcode_type")
