"""Cost metering (M60 INT-R018).

- integration_cost_ledger.basis: actual (the provider's own figure) or estimated (computed by the ERP). Image-generation entries
  recorded so far were estimates.
- One ledger row per billed reference: a partial unique key on (company, connector, source, reference). Duplicates written before
  (double-counted bills) are folded into the oldest row.
- integration_usage.runs: console runs are counted apart from provider requests (calls), which were mixed in one column.
- M-Pesa usage was metered as "MPESA" while the registry names it "MPESA_DARAJA": the rows are merged under the registry name.

Downgrade drops the key and the two columns; folded duplicates and the merged usage name stay as they are.

Revision ID: 20270127_0320
Revises: 20270126_0310
"""
from alembic import op

revision = "20270127_0320"
down_revision = "20270126_0310"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE integration_cost_ledger ADD COLUMN IF NOT EXISTS basis VARCHAR(10) NOT NULL DEFAULT 'actual'")
    op.execute("ALTER TABLE integration_usage ADD COLUMN IF NOT EXISTS runs INTEGER NOT NULL DEFAULT 0")
    op.execute("UPDATE integration_cost_ledger SET basis = 'estimated' WHERE connector = 'AI_PROVIDERS' AND source = 'image'")
    op.execute("""
        DELETE FROM integration_cost_ledger d USING integration_cost_ledger k
        WHERE d.reference IS NOT NULL AND d.company_id = k.company_id AND d.connector = k.connector AND d.source = k.source
          AND d.reference = k.reference AND (d.created_at, d.id) > (k.created_at, k.id)""")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_integration_cost_ledger_reference ON integration_cost_ledger "
               "(company_id, connector, source, reference) WHERE reference IS NOT NULL")
    op.execute("""
        INSERT INTO integration_usage (id, company_id, connector, day, calls, rows, bytes, errors, runs, created_at, updated_at)
        SELECT gen_random_uuid(), company_id, 'MPESA_DARAJA', day, calls, rows, bytes, errors, runs, now(), now()
        FROM integration_usage WHERE connector = 'MPESA'
        ON CONFLICT (company_id, connector, day) DO UPDATE SET
          calls = integration_usage.calls + EXCLUDED.calls, rows = integration_usage.rows + EXCLUDED.rows,
          bytes = integration_usage.bytes + EXCLUDED.bytes, errors = integration_usage.errors + EXCLUDED.errors,
          runs = integration_usage.runs + EXCLUDED.runs""")
    op.execute("DELETE FROM integration_usage WHERE connector = 'MPESA'")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_integration_cost_ledger_reference")
    op.execute("ALTER TABLE integration_usage DROP COLUMN IF EXISTS runs")
    op.execute("ALTER TABLE integration_cost_ledger DROP COLUMN IF EXISTS basis")
