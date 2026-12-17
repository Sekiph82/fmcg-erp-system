"""Third integrator audit (M60.S05) INT-N011..N013: Brand Vault keys.

- vault_asset_versions: one active version per slot (company, kind, sku, slot) is a database rule. Rows that are active twice today
  (two approvals at the same moment) keep the most recently decided one; the others become superseded.
- vault_requests.last_event_seq: the Vault feed sequence last applied to the request, so an older echo never moves it back.
- vault_mismatches: one OPEN difference per fingerprint. A difference the manager resolved may be raised again when it comes back.
  Duplicate open rows of today are closed as resolved (decision dismiss, note says why).

Revision ID: 20270128_0350
Revises: 20270127_0340
"""
from alembic import op

revision = "20270128_0350"
down_revision = "20270127_0340"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
      UPDATE vault_asset_versions v SET erp_status = 'superseded', erp_decision_note = 'superseded: two active versions of one slot',
             updated_at = now()
      FROM (SELECT id, row_number() OVER (PARTITION BY company_id, kind, COALESCE(sku, ''), COALESCE(slot, '')
                                         ORDER BY erp_decided_at DESC NULLS LAST, revision DESC, id) AS rn
            FROM vault_asset_versions WHERE erp_status = 'active') d
      WHERE v.id = d.id AND d.rn > 1""")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_vault_asset_versions_active_slot ON vault_asset_versions "
               "(company_id, kind, COALESCE(sku, ''), COALESCE(slot, '')) WHERE erp_status = 'active'")
    op.execute("ALTER TABLE vault_requests ADD COLUMN IF NOT EXISTS last_event_seq INTEGER NOT NULL DEFAULT 0")
    op.execute("""
      UPDATE vault_mismatches m SET status = 'resolved', decision = 'merged_duplicate', decision_note = 'duplicate of an open difference',
             decided_by = 'migration 20270128_0350', decided_at = now()
      FROM (SELECT id, row_number() OVER (PARTITION BY company_id, fingerprint ORDER BY created_at, id) AS rn
            FROM vault_mismatches WHERE status = 'open') d
      WHERE m.id = d.id AND d.rn > 1""")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_vault_mismatches_open_fingerprint ON vault_mismatches (company_id, fingerprint) "
               "WHERE status = 'open'")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_vault_mismatches_open_fingerprint")
    op.execute("ALTER TABLE vault_requests DROP COLUMN IF EXISTS last_event_seq")
    op.execute("DROP INDEX IF EXISTS uq_vault_asset_versions_active_slot")
