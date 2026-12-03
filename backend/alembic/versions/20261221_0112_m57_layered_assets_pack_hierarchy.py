"""M57.S01.T021 (audit E7, E13). Additive; nothing is collapsed or deleted.

E7 asset stores are layered: `documents` is the canonical binary store (storage key, checksum, scan, versions), M51 media already
hangs off documents, and a brand asset (label/artwork with its R&D -> Regulatory -> Marketing -> Print approval history) now
references its canonical document (brand_assets.document_id). Backfill: a brand asset whose file_url names a document
(/documents/<id>/...) or equals a document's storage key is linked; others stay unlinked and are listed for review.
E13 GS1 pack hierarchy: product_gs1_configs is canonical (units per inner pack x inner packs per carton, cartons per pallet, GTIN per
level). A trigger keeps products.units_per_carton equal to the canonical value whenever a config carries both factors (every writer);
`v_product_pack_hierarchy` is the one read model. Existing differing values are NOT overwritten by the migration (no silent data
change): the view flags them and the GS1 reconciliation endpoint lists them for a person to resolve (saving the config applies it).
"""
from alembic import op

revision = "20261221_0112"
down_revision = "20261220_0111"
branch_labels = None
depends_on = None

_SQL = r"""
ALTER TABLE brand_assets ADD COLUMN IF NOT EXISTS document_id uuid REFERENCES documents(id) ON DELETE SET NULL;
---
CREATE INDEX IF NOT EXISTS ix_brand_assets_document_id ON brand_assets (document_id);
---
UPDATE brand_assets b SET document_id = d.id FROM documents d
 WHERE b.document_id IS NULL AND b.file_url IS NOT NULL AND b.company_id = d.company_id
   AND (b.file_url = d.storage_key OR position('/documents/' || d.id::text in b.file_url) > 0);
---
CREATE OR REPLACE FUNCTION gs1_pack_mirror() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
  IF NEW.units_per_inner_pack IS NOT NULL AND NEW.inner_packs_per_carton IS NOT NULL THEN
    UPDATE products SET units_per_carton = NEW.units_per_inner_pack * NEW.inner_packs_per_carton, updated_at = now()
     WHERE id = NEW.product_id AND units_per_carton IS DISTINCT FROM NEW.units_per_inner_pack * NEW.inner_packs_per_carton;
  END IF;
  RETURN NULL;
END $f$;
---
DROP TRIGGER IF EXISTS trg_gs1_pack_mirror ON product_gs1_configs;
---
CREATE TRIGGER trg_gs1_pack_mirror AFTER INSERT OR UPDATE OF units_per_inner_pack, inner_packs_per_carton, product_id
  ON product_gs1_configs FOR EACH ROW EXECUTE FUNCTION gs1_pack_mirror();
---
CREATE OR REPLACE VIEW v_product_pack_hierarchy WITH (security_invoker = true) AS
SELECT p.id AS product_id, p.company_id, p.sku, p.name, g.id AS gs1_config_id, g.gtin AS unit_gtin, g.carton_gtin, g.pallet_gtin,
       g.units_per_inner_pack, g.inner_packs_per_carton, g.cartons_per_pallet,
       p.units_per_carton AS product_units_per_carton,
       COALESCE(g.units_per_inner_pack * g.inner_packs_per_carton, p.units_per_carton) AS units_per_carton,
       COALESCE(g.units_per_inner_pack * g.inner_packs_per_carton, p.units_per_carton) * g.cartons_per_pallet AS units_per_pallet,
       CASE WHEN g.id IS NULL THEN 'product' ELSE 'gs1_config' END AS source,
       (g.units_per_inner_pack IS NOT NULL AND g.inner_packs_per_carton IS NOT NULL
        AND p.units_per_carton IS DISTINCT FROM g.units_per_inner_pack * g.inner_packs_per_carton) AS mismatch
  FROM products p LEFT JOIN product_gs1_configs g ON g.product_id = p.id AND g.is_active
"""


def upgrade() -> None:
    for stmt in _SQL.split("---"):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS v_product_pack_hierarchy")
    op.execute("DROP TRIGGER IF EXISTS trg_gs1_pack_mirror ON product_gs1_configs")
    op.execute("DROP FUNCTION IF EXISTS gs1_pack_mirror()")
    op.execute("DROP INDEX IF EXISTS ix_brand_assets_document_id")
    op.execute("ALTER TABLE brand_assets DROP COLUMN IF EXISTS document_id")
